import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { useShallow } from "zustand/react/shallow";
import { api, del, post, qs } from "../api/http";
import type { Instrument, Quote, Watchlist } from "../api/types";
import { Delta, Empty, LinkChip, PanelHeader, Segmented, StatusTag } from "../components";
import { openChart } from "../dock";
import { useInstrumentSearch, useQuotes, useRowWindow } from "../hooks";
import { fmtPrice, venueOf } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

type SortCol = "symbol" | "last" | "pct";
const META_BATCH = 150;                         // server caps a batch lookup at 200 keys

interface RowProps {
  k: string; q?: Quote; inst?: Instrument; sel: boolean; index: number;
  onSelect: (key: string) => void; onRemove: (key: string) => void;
}

/** One watchlist row. Memoised: a quote batch re-renders only rows whose quote object changed. */
const WatchRow = memo(function WatchRow({ k, q, inst, sel, index, onSelect, onRemove }: RowProps) {
  return (
    <div className={`tr ${sel ? "sel" : ""}`} role="row" aria-selected={sel} aria-rowindex={index + 1}
      onClick={() => onSelect(k)} data-key={k}>
      <span className="td sym-cell" title={inst?.name}>
        <b>{inst?.symbol ?? q?.symbol ?? k.split(":").pop()}</b><span className="venue">{venueOf(k)}</span>
      </span>
      <span className="td r num">{fmtPrice(q?.last, inst?.currency ?? q?.currency)}</span>
      <span className="td r num"><Delta pct={q?.change_pct} showAbs={false} /></span>
      <span className="td r">{q ? <StatusTag status={q.prov.status} note={q.prov.note} compact /> : <span className="muted">…</span>}</span>
      <button type="button" className="x" title="Remove from watchlist" aria-label={`Remove ${inst?.symbol ?? k}`}
        onClick={(e) => { e.stopPropagation(); onRemove(k); }}>×</button>
    </div>
  );
});

export function WatchlistPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const selected = useTerminal((s) => s.selected[group]);
    const toast = useTerminal((s) => s.toast);
  const [wl, setWl] = useState<Watchlist | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState("");
  const [pick, setPick] = useState(0);
  const [sort, setSort] = useState<{ col: SortCol; dir: 1 | -1 } | null>(null);
  const [mkt, setMkt] = useState<"ALL" | "IN" | "US">("ALL");
  const tableRef = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    api<Watchlist[]>("/api/v1/watchlists").then(
      (l) => { setWl(l[0] ?? null); setError(null); },
      (e: Error) => setError(e.message),
    );
  }, []);
  useEffect(load, [load]);

  const keys = useMemo(() => wl?.keys ?? [], [wl]);
  const quotes = useQuotes(keys);
  const insts = useTerminal(useShallow((s) => keys.map((k) => s.instruments[k])));
  useEffect(() => {
    const missing = keys.filter((_, i) => !insts[i]);
    if (!missing.length) return;
    const batches: string[][] = [];
    for (let i = 0; i < missing.length; i += META_BATCH) batches.push(missing.slice(i, i + META_BATCH));
    Promise.all(batches.map((b) => api<Instrument[]>(`/api/v1/instruments?${qs({ keys: b.join(",") })}`).catch(() => [] as Instrument[])))
      .then((lists) => useTerminal.getState().remember(lists.flat()));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keys]);

  const sorted = useMemo(() => {
    const r = keys.map((k, i) => ({ key: k, q: quotes[i], inst: insts[i] }));
    if (!sort) return r;
    const val = (x: (typeof r)[number]) =>
      sort.col === "symbol" ? (x.inst?.symbol ?? x.q?.symbol ?? x.key) : sort.col === "last" ? x.q?.last ?? -Infinity : x.q?.change_pct ?? -Infinity;
    return [...r].sort((a, b) => {
      const va = val(a), vb = val(b);
      return (typeof va === "string" ? va.localeCompare(String(vb)) : (va as number) - (vb as number)) * sort.dir;
    });
  }, [keys, quotes, insts, sort]);
  type Row = (typeof sorted)[number];
  const { rows, items } = useMemo(() => {
    const us = (r: Row) => r.key.includes(":INX_EQ:");
    const india = mkt === "US" ? [] : sorted.filter((r) => !us(r));
    const usa = mkt === "IN" ? [] : sorted.filter(us);
    const out: ({ head: "in" | "us"; n: number } | { row: Row; index: number })[] = [];
    let i = 0;
    for (const [head, list] of [["in", india], ["us", usa]] as const) {
      if (list.length) out.push({ head, n: list.length });
      for (const row of list) out.push({ row, index: i++ });
    }
    return { rows: [...india, ...usa], items: out };
  }, [sorted, mkt]);
  const win = useRowWindow(tableRef, items.length);

  const { results } = useInstrumentSearch(adding, 8);
  const add = (inst: Instrument) => {
    if (!wl) return;
    post(`/api/v1/watchlists/${wl.id}/items`, { instrument_key: inst.key }).then(
      () => { setAdding(""); load(); },
      (e: Error) => toast({ kind: "error", title: "Could not add to watchlist", body: e.message }),
    );
  };
  const remove = useCallback((key: string) => {
    if (!wl) return;
    del(`/api/v1/watchlists/${wl.id}/items/${encodeURIComponent(key)}`).then(load, () => undefined);
  }, [wl, load]);
  const onSelect = useCallback((key: string) => openChart(key, group), [group]);

  /** Keep row i fully visible below the sticky header (rows outside the window are not in the DOM). */
  const reveal = (i: number) => {
    const el = tableRef.current;
    if (!el) return;
    const head = (el.firstElementChild as HTMLElement | null)?.offsetHeight ?? win.row;
    const at = items.findIndex((x) => "row" in x && x.index === i);
    const top = at * win.row, bottom = head + (at + 1) * win.row;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (bottom > el.scrollTop + el.clientHeight) el.scrollTop = bottom - el.clientHeight;
  };
  const onKey = (e: React.KeyboardEvent) => {
    const i = rows.findIndex((r) => r.key === selected);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = Math.min(rows.length - 1, Math.max(0, i + (e.key === "ArrowDown" ? 1 : -1)));
      if (rows[n]) { openChart(rows[n].key, group); reveal(n); }
    } else if (e.key === "Delete" && i >= 0) remove(rows[i].key);
  };
  const header = (col: SortCol, label: string, cls = "") => (
    <button type="button" className={`th ${cls}`} onClick={() => setSort((s) => (s?.col === col ? (s.dir === 1 ? { col, dir: -1 } : null) : { col, dir: 1 }))}>
      {label}{sort?.col === col ? (sort.dir === 1 ? " ↑" : " ↓") : ""}
    </button>
  );

  return (
    <div className="panel" data-testid="watchlist-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={() => props.api.updateParameters({ ...params, group: group === "A" ? "B" : "A" })} />{wl?.name ?? "Watchlist"}</>}
        right={<span className="muted">{keys.length} symbols</span>} />
      <div className="add-row">
        <input aria-label="Add instrument to watchlist" placeholder="Add symbol (e.g. TCS NSE, AAPL US)" value={adding}
          onChange={(e) => { setAdding(e.target.value); setPick(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") setPick((p) => Math.min(results.length - 1, p + 1));
            else if (e.key === "ArrowUp") setPick((p) => Math.max(0, p - 1));
            else if (e.key === "Enter" && results[pick]) add(results[pick]);
            else if (e.key === "Escape") setAdding("");
          }} />
        {adding && results.length > 0 && (
          <ul className="dropdown" role="listbox">
            {results.map((r, i) => (
              <li key={r.key} role="option" aria-selected={i === pick} className={i === pick ? "on" : ""} onMouseDown={() => add(r)}>
                <b>{r.symbol}</b> <span className="venue">{venueOf(r.key)}</span> <span className="muted">{r.name}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="wl-tabs"><Segmented label="Watchlist market" value={mkt} onChange={setMkt}
        options={[{ value: "ALL", label: "All" }, { value: "IN", label: "India" }, { value: "US", label: "USA" }]} /></div>
      {error && <Empty title="Watchlist unavailable" detail={error} />}
      <div className="table wl" ref={tableRef} tabIndex={0} onKeyDown={onKey} role="grid" aria-label="Watchlist" aria-rowcount={rows.length}>
        <div className="tr thead">{header("symbol", "Symbol")}{header("last", "Last", "r")}{header("pct", "Chg %", "r")}<span className="th r">Status</span><span /></div>
        {win.before > 0 && <div className="spacer" style={{ height: win.before }} aria-hidden="true" />}
        {items.slice(win.start, win.end).map((x) => "head" in x ? (
          <div key={x.head} className={`wl-group ${x.head}`}>{x.head === "in" ? "India · NSE / BSE" : "United States"}<span className="muted">{x.n}</span></div>
        ) : (
          <WatchRow key={x.row.key} k={x.row.key} q={x.row.q} inst={x.row.inst} sel={x.row.key === selected} index={x.index} onSelect={onSelect} onRemove={remove} />
        ))}
        {win.after > 0 && <div className="spacer" style={{ height: win.after }} aria-hidden="true" />}
      </div>
    </div>
  );
}
