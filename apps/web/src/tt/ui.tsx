import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { board, useTT, usePrefs, type Alert, type IndexInfo, type Row } from "./data";
import { breadth, cls, crore, membersOf, movers, num, pct, px, sparkPath, timeHM, vol } from "./util";

export const openChart = (key: string) => useTT.getState().setChart(key);
export const go = (hash: string) => { location.hash = hash; };

export function Chg({ v, d = 2 }: { v: number | null | undefined; d?: number }) {
  return <span className={`num ${cls(v)}`}>{pct(v, d)}</span>;
}

export function Spark({ xs, w = 160, h = 30, up }: { xs?: number[]; w?: number; h?: number; up?: boolean }) {
  const path = sparkPath(xs, w, h);
  if (!path) return <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" />;
  const color = up == null ? "#60a5fa" : up ? "#22c55e" : "#f43f5e";
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
      <path d={`${path}L${w},${h}L0,${h}Z`} fill={color} opacity={0.12} />
      <path d={path} fill="none" stroke={color} strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function BreadthBar({ adv, dec, unch = 0 }: { adv: number; dec: number; unch?: number }) {
  const n = adv + dec + unch || 1;
  return (
    <div className="bb" title={`${adv} up · ${dec} down · ${unch} unchanged`}>
      <i className="a" style={{ width: `${(adv / n) * 100}%` }} />
      <i style={{ width: `${(unch / n) * 100}%` }} />
      <i className="d" style={{ width: `${(dec / n) * 100}%` }} />
    </div>
  );
}

export function Star({ k }: { k: string }) {
  const on = usePrefs((s) => s.watch.includes(k));
  return (
    <button className={`star ${on ? "on" : ""}`} title={on ? "Remove from my watchlist" : "Add to my watchlist"}
      onClick={(e) => { e.stopPropagation(); usePrefs.getState().toggleWatch(k); }}>{on ? "★" : "☆"}</button>
  );
}

/** Compact gainers or losers list. */
export function MoverList({ rows, empty = "No data yet", showVol = true }: { rows: Row[]; empty?: string; showVol?: boolean }) {
  if (!rows.length) return <div className="empty">{empty}</div>;
  return (
    <table className="ml">
      <tbody>
        {rows.map((r) => (
          <tr key={r.key} onClick={() => openChart(r.key)}>
            <td><div className="sym">{r.sym}</div><div className="nm">{r.name}</div></td>
            <td className="r num">{px(r.last)}</td>
            <td className="r"><Chg v={r.chg} /></td>
            {showVol && <td className="r num muted" title="Relative volume (time-of-day adjusted)">{r.rvol != null ? `${num(r.rvol)}×` : ""}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function IndexCard({ ix, onClick }: { ix: IndexInfo; onClick?: () => void }) {
  const r = board.indexRow.get(ix.id);
  const mem = ix.members.length ? membersOf(ix.id) : [];
  const b = mem.length ? breadth(mem) : null;
  const best = mem.length ? movers(mem, 1) : null;
  const ew = ix.source === "constituents";
  const xs = r ? board.sparks.get(r.i) : undefined;
  return (
    <button className={`icard ${ew ? "ew" : ""}`} onClick={onClick ?? (() => go(`#/index/${ix.id}`))} title={ix.long}>
      <div className="nm">{ix.long}</div>
      {ew ? (
        <div className="v">EW constituents <Chg v={r?.chg} /></div>
      ) : (
        <div style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
          <span className="v num">{px(r?.last)}</span>
          <span className="c"><Chg v={r?.chg} /></span>
        </div>
      )}
      {!ew && <Spark xs={xs} up={(r?.chg ?? 0) >= 0} />}
      {b && b.n > 0 && <BreadthBar adv={b.adv} dec={b.dec} unch={b.unch} />}
      <div className="meta">
        <span>{b ? `${b.adv}↑ ${b.dec}↓ of ${ix.members.length}` : ix.source === "none" ? "no live source" : "live value only"}</span>
        {best && best.up[0] && <span className="up">{best.up[0].sym} {pct(best.up[0].chg, 1)}</span>}
      </div>
    </button>
  );
}

export function AlertRow({ a, fresh }: { a: Alert; fresh?: boolean }) {
  return (
    <div className={`al s${a.sev} ${fresh ? "new" : ""}`} onClick={() => openChart(a.key)}>
      <div className="tm num">{timeHM(a.ts)}</div>
      <div>
        <div className="ti">
          <span className={a.dir > 0 ? "up" : a.dir < 0 ? "dn" : ""}>{a.dir > 0 ? "▲ " : a.dir < 0 ? "▼ " : "● "}</span>{a.title}
        </div>
        <div className="de">{a.detail}</div>
      </div>
      <div className="sv" title={`severity ${a.sev}`} />
    </div>
  );
}

// ------------------------------------------------------------------ virtualized stock table
export type Col = { id: string; label: string; w: string; right?: boolean; sort?: (r: Row) => number | string | null; cell: (r: Row) => ReactNode; title?: string };
const ROW_H = 32;
export const COLS: Col[] = [
  { id: "star", label: "", w: "26px", cell: (r) => <Star k={r.key} /> },
  { id: "sym", label: "Symbol", w: "minmax(130px, 1.4fr)", sort: (r) => r.sym, cell: (r) => <div className="symc"><b>{r.sym}</b><span>{r.name}</span></div> },
  { id: "last", label: "LTP", w: "92px", right: true, sort: (r) => r.last, cell: (r) => <span className="num strong">{px(r.last)}</span> },
  { id: "chg", label: "Chg %", w: "72px", right: true, sort: (r) => r.chg, cell: (r) => <Chg v={r.chg} /> },
  { id: "r5", label: "5m", w: "62px", right: true, sort: (r) => r.r5, cell: (r) => <Chg v={r.r5} />, title: "Change over the last 5 minutes" },
  { id: "r15", label: "15m", w: "62px", right: true, sort: (r) => r.r15, cell: (r) => <Chg v={r.r15} />, title: "Change over the last 15 minutes" },
  { id: "sc", label: "Mom σ", w: "60px", right: true, sort: (r) => r.sc, title: "15-min move in units of its typical size (daily ATR scaled)",
    cell: (r) => <span className={`num ${cls(r.sc)}`}>{num(r.sc)}</span> },
  { id: "rvol", label: "RVOL", w: "58px", right: true, sort: (r) => r.rvol, title: "Volume vs 20-day average, adjusted for time of day",
    cell: (r) => <span className={`num ${(r.rvol ?? 0) >= 2 ? "strong" : ""}`}>{r.rvol != null ? `${num(r.rvol)}×` : "—"}</span> },
  { id: "vol", label: "Volume", w: "76px", right: true, sort: (r) => r.vol, cell: (r) => <span className="num muted">{vol(r.vol)}</span> },
  { id: "val", label: "Value", w: "78px", right: true, sort: (r) => r.val, cell: (r) => <span className="num muted">{crore(r.val)}</span>, title: "Turnover today (volume × VWAP)" },
  { id: "vw", label: "vs VWAP", w: "70px", right: true, sort: (r) => r.vw, cell: (r) => <Chg v={r.vw} /> },
  { id: "rng", label: "Day range", w: "minmax(80px, 0.8fr)", sort: (r) => (r.hi && r.lo && r.last ? (r.last - r.lo) / (r.hi - r.lo || 1) : null),
    cell: (r) => <Range lo={r.lo} hi={r.hi} v={r.last} /> },
  { id: "w52", label: "52W", w: "64px", sort: (r) => r.w52, title: "Position in the 52-week range", cell: (r) => <Range lo={0} hi={100} v={r.w52} /> },
  { id: "bp", label: "Bid/Ask", w: "64px", sort: (r) => r.bp, title: "Bid quantity share of the order book",
    cell: (r) => r.bp == null ? <span className="muted">—</span> : <div className="bpbar"><i style={{ width: `${r.bp}%`, background: "var(--up)" }} /><i style={{ flex: 1, background: "var(--dn)" }} /></div> },
  { id: "rsi", label: "RSI", w: "48px", right: true, sort: (r) => r.rsi, title: "RSI(14) on 5-minute bars",
    cell: (r) => <span className={`num ${(r.rsi ?? 50) >= 70 ? "up" : (r.rsi ?? 50) <= 30 ? "dn" : "muted"}`}>{num(r.rsi, 0)}</span> },
  { id: "tr", label: "Trend", w: "48px", sort: (r) => r.tr, title: "5-min EMA 9 vs EMA 21",
    cell: (r) => <span className={cls(r.tr)}>{r.tr === 1 ? "▲" : r.tr === -1 ? "▼" : "·"}</span> },
  { id: "al", label: "Alerts", w: "minmax(90px, 1fr)", sort: (r) => board.alertsByKey.get(r.key)?.length ?? 0,
    cell: (r) => { const l = board.alertsByKey.get(r.key); const a = l?.[l.length - 1]; return a ? <span className={a.dir > 0 ? "up" : "dn"} title={a.detail}>{l!.length}· {board.rules[a.rule] ?? a.rule}</span> : <span className="muted">—</span>; } },
];

export function Range({ lo, hi, v }: { lo: number | null; hi: number | null; v: number | null }) {
  if (lo == null || hi == null || v == null || hi <= lo) return <span className="muted">—</span>;
  const p = Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  return <div className="rng" title={`${px(lo)} – ${px(hi)}`}><i style={{ left: `${p}%` }} /></div>;
}

export function StockTable({ rows, height = "calc(100vh - 210px)", initialSort = "chg", cols = COLS }: { rows: Row[]; height?: string; initialSort?: string; cols?: Col[] }) {
  const tick = useTT((s) => s.tick);
  const [sort, setSort] = useState<{ id: string; dir: number }>({ id: initialSort, dir: -1 });
  const [top, setTop] = useState(0);
  const [hgt, setHgt] = useState(600);
  const ref = useRef<HTMLDivElement>(null);
  const chartKey = useTT((s) => s.chartKey);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHgt(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const col = cols.find((c) => c.id === sort.id);
  const sorted = useMemo(() => {
    if (!col?.sort) return rows;
    const f = col.sort;
    return [...rows].sort((a, b) => {
      const x = f(a), y = f(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return (typeof x === "string" ? String(x).localeCompare(String(y)) : (x as number) - (y as number)) * sort.dir;
    });
  }, [rows, sort, col, tick]);
  const grid = cols.map((c) => c.w).join(" ");
  const first = Math.max(0, Math.floor(top / ROW_H) - 8);
  const last = Math.min(sorted.length, Math.ceil((top + hgt) / ROW_H) + 8);
  const now = Date.now();
  return (
    <div className="tbl" style={{ height }}>
      <div className="hd" style={{ gridTemplateColumns: grid }}>
        {cols.map((c) => (
          <div key={c.id} className={`${c.right ? "r" : ""} ${sort.id === c.id ? "s" : ""}`} title={c.title}
            onClick={() => c.sort && setSort((s) => ({ id: c.id, dir: s.id === c.id ? -s.dir : c.id === "sym" ? 1 : -1 }))}>
            {c.label}{sort.id === c.id ? (sort.dir > 0 ? " ▲" : " ▼") : ""}
          </div>
        ))}
      </div>
      <div className="scroll" ref={ref} style={{ flex: 1 }} onScroll={(e) => setTop((e.target as HTMLDivElement).scrollTop)}>
        <div style={{ height: sorted.length * ROW_H, position: "relative" }}>
          {sorted.slice(first, last).map((r, n) => {
            const flash = now - r.ft < 900 ? (r.fl > 0 ? "fl-up" : "fl-dn") : "";
            return (
              <div key={r.key} className={`tr ${chartKey === r.key ? "sel" : ""}`} style={{ top: (first + n) * ROW_H, gridTemplateColumns: grid }}
                onClick={() => openChart(r.key)}>
                {cols.map((c) => <div key={c.id} className={`${c.right ? "r" : ""} ${c.id === "last" ? flash : ""}`}>{c.cell(r)}</div>)}
              </div>
            );
          })}
        </div>
        {!sorted.length && <div className="empty">Nothing matches.</div>}
      </div>
    </div>
  );
}
