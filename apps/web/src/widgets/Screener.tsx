import { useMemo, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import { Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { focusPanel, openChart } from "../dock";
import { usePoll, useRowWindow } from "../hooks";
import { fmtPrice } from "../lib/format";

interface Row {
  key: string; symbol: string; name: string; sector: string | null; last: number | null; change_pct: number | null; volume: number | null;
  ret_20d: number | null; ret_60d: number | null; vol_20d: number | null; rsi_14: number | null; dist_52w_high_pct: number | null;
  above_sma_50: boolean | null; above_sma_200: boolean | null; status: string;
}
interface Result {
  universe: string; rows: Row[]; coverage: { members: number; complete: number; stored?: number }; as_of: string | null; note: string;
  source?: "store";
}
const UNIVERSES = [
  { value: "IN_LARGECAP_CURATED", label: "India large caps (50)" }, { value: "US_CURATED", label: "US curated (10)" },
  { value: "IN_ALL_EQ", label: "NSE all (store)" }, { value: "US_ALL", label: "US all (store)" },
];
const WINDOW_FROM = 200;      // render every row below this; window the table above it
type NumField = "change_pct" | "ret_20d" | "ret_60d" | "vol_20d" | "rsi_14" | "dist_52w_high_pct";
type Tri = "any" | "yes" | "no";
interface Filters { ranges: Partial<Record<NumField, [string, string]>>; sma50: Tri; sma200: Tri; sectors: string[] }
interface Saved { name: string; universe: string; filters: Filters }

const NUMS: { f: NumField; label: string; scale?: number }[] = [
  { f: "change_pct", label: "Day %" }, { f: "ret_20d", label: "20d %" }, { f: "ret_60d", label: "60d %" },
  { f: "vol_20d", label: "Vol 20d %", scale: 100 }, { f: "rsi_14", label: "RSI 14" }, { f: "dist_52w_high_pct", label: "From 52wH %" },
];
const EMPTY: Filters = { ranges: {}, sma50: "any", sma200: "any", sectors: [] };
const SAVE_KEY = "nexus.screens.v1";
const loadSaved = (): Saved[] => { try { return JSON.parse(localStorage.getItem(SAVE_KEY) ?? "[]"); } catch { return []; } };

export function ScreenerPanel(_props: IDockviewPanelProps) {
  const [universe, setUniverse] = useState("IN_LARGECAP_CURATED");
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [sort, setSort] = useState<{ f: keyof Row; dir: 1 | -1 }>({ f: "ret_20d", dir: -1 });
  const [saved, setSaved] = useState<Saved[]>(loadSaved);
  const [name, setName] = useState("");
  const { data, error, loading } = usePoll(() => api<Result>(`/api/v1/screener?${qs({ universe })}`), 60_000, [universe]);
  const res = data?.universe === universe ? data : undefined;
  const sectors = useMemo(() => [...new Set((res?.rows ?? []).map((r) => r.sector ?? "Other"))].sort(), [res]);

  const { rows, excluded } = useMemo(() => {
    let excludedMissing = 0;
    const out = (res?.rows ?? []).filter((r) => {
      for (const { f, scale } of NUMS) {
        const [lo, hi] = filters.ranges[f] ?? ["", ""];
        if (lo === "" && hi === "") continue;
        const v = r[f];
        if (v === null) { excludedMissing++; return false; }
        const x = v * (scale ?? 1);
        if (lo !== "" && x < Number(lo)) return false;
        if (hi !== "" && x > Number(hi)) return false;
      }
      for (const [tri, v] of [[filters.sma50, r.above_sma_50], [filters.sma200, r.above_sma_200]] as const) {
        if (tri === "any") continue;
        if (v === null) { excludedMissing++; return false; }
        if ((tri === "yes") !== v) return false;
      }
      return !filters.sectors.length || filters.sectors.includes(r.sector ?? "Other");
    });
    out.sort((a, b) => {
      const va = a[sort.f], vb = b[sort.f];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      return (typeof va === "string" ? String(va).localeCompare(String(vb)) : Number(va) - Number(vb)) * sort.dir;
    });
    return { rows: out, excluded: excludedMissing };
  }, [res, filters, sort]);

  const tableRef = useRef<HTMLDivElement>(null);
  const win = useRowWindow(tableRef, rows.length);
  const windowed = rows.length > WINDOW_FROM;
  const shown = windowed ? rows.slice(win.start, win.end) : rows;
  const cur = universe.startsWith("US") ? "USD" : "INR";

  const setRange = (f: NumField, i: 0 | 1, v: string) =>
    setFilters((s) => { const r: [string, string] = [...(s.ranges[f] ?? ["", ""])] as [string, string]; r[i] = v; return { ...s, ranges: { ...s.ranges, [f]: r } }; });
  const save = () => {
    if (!name.trim()) return;
    const next = [...saved.filter((x) => x.name !== name.trim()), { name: name.trim(), universe, filters }];
    localStorage.setItem(SAVE_KEY, JSON.stringify(next));
    setSaved(next);
    setName("");
  };
  const th = (f: keyof Row, label: string, cls = "r") => (
    <button type="button" className={`th ${cls}`} onClick={() => setSort((s) => ({ f, dir: s.f === f ? (s.dir === 1 ? -1 : 1) : -1 }))}>
      {label}{sort.f === f ? (sort.dir === 1 ? " ↑" : " ↓") : ""}
    </button>
  );
  const yn = (v: boolean | null) => (v === null ? "—" : v ? "▲ yes" : "▼ no");

  return (
    <div className="panel" data-testid="screener-panel">
      <PanelHeader right={<span className="muted">{loading && !res ? "computing…" : res ? `${rows.length} of ${res.rows.length} shown` : ""}</span>}>
        <Segmented label="Universe" value={universe} onChange={(u) => { setUniverse(u); setFilters(EMPTY); }} options={UNIVERSES} />
        <select aria-label="Saved screens" value="" onChange={(e) => { const s = saved.find((x) => x.name === e.target.value); if (s) { setUniverse(s.universe); setFilters(s.filters); } }}>
          <option value="">Saved screens…</option>
          {saved.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
        </select>
        <input className="name-in" aria-label="Screen name" placeholder="name" value={name} onChange={(e) => setName(e.target.value)} />
        <button type="button" className="btn" onClick={save} disabled={!name.trim()}>Save</button>
        <button type="button" className="btn" onClick={() => setFilters(EMPTY)}>Reset</button>
      </PanelHeader>
      <div className="filters">
        {NUMS.map(({ f, label }) => (
          <span key={f} className="frange"><span className="muted">{label}</span>
            <input aria-label={`${label} min`} placeholder="min" value={filters.ranges[f]?.[0] ?? ""} onChange={(e) => setRange(f, 0, e.target.value)} />
            <input aria-label={`${label} max`} placeholder="max" value={filters.ranges[f]?.[1] ?? ""} onChange={(e) => setRange(f, 1, e.target.value)} />
          </span>
        ))}
        <span className="frange"><span className="muted">&gt; SMA50</span>
          <Segmented label="Above SMA 50" value={filters.sma50} onChange={(v) => setFilters((s) => ({ ...s, sma50: v }))} options={[{ value: "any", label: "any" }, { value: "yes", label: "yes" }, { value: "no", label: "no" }]} /></span>
        <span className="frange"><span className="muted">&gt; SMA200</span>
          <Segmented label="Above SMA 200" value={filters.sma200} onChange={(v) => setFilters((s) => ({ ...s, sma200: v }))} options={[{ value: "any", label: "any" }, { value: "yes", label: "yes" }, { value: "no", label: "no" }]} /></span>
      </div>
      <div className="chips sectors">{sectors.map((s) => (
        <button key={s} type="button" className={`chip ${filters.sectors.includes(s) ? "on" : ""}`} aria-pressed={filters.sectors.includes(s)}
          onClick={() => setFilters((f) => ({ ...f, sectors: f.sectors.includes(s) ? f.sectors.filter((x) => x !== s) : [...f.sectors, s] }))}>{s}</button>
      ))}</div>
      {!res && error && <Empty title="Screener unavailable" detail={error} />}
      {res?.source === "store" && res.rows.length === 0 && (
        <Empty title="Nothing stored yet" detail={<>{res.note} <button type="button" className="btn" onClick={() => focusPanel("health")}>Open Data admin</button></>} />
      )}
      <div className={`table screen ${windowed ? "windowed" : ""}`} ref={tableRef} aria-rowcount={rows.length}>
        <div className="tr thead">{th("symbol", "Symbol", "")}{th("sector", "Sector", "")}{th("last", "Last")}{th("change_pct", "Day %")}{th("ret_20d", "20d %")}{th("ret_60d", "60d %")}
          {th("vol_20d", "Vol 20d")}{th("rsi_14", "RSI")}{th("dist_52w_high_pct", "From 52wH")}{th("above_sma_50", ">SMA50")}{th("above_sma_200", ">SMA200")}</div>
        {windowed && win.before > 0 && <div className="spacer" style={{ height: win.before }} aria-hidden="true" />}
        {shown.map((r) => (
          <div key={r.key} className="tr" role="row" onClick={() => openChart(r.key)} title={r.name}>
            <span className="td sym-cell"><b>{r.symbol}</b></span><span className="td muted">{r.sector ?? "—"}</span>
            <span className="td r num">{fmtPrice(r.last, cur)}</span>
            {(["change_pct", "ret_20d", "ret_60d"] as const).map((f) => (
              <span key={f} className={`td r num ${r[f] === null ? "" : (r[f] as number) >= 0 ? "up" : "down"}`}>{r[f] === null ? "—" : `${(r[f] as number) >= 0 ? "+" : "−"}${Math.abs(r[f] as number).toFixed(2)}`}</span>
            ))}
            <span className="td r num">{r.vol_20d === null ? "—" : `${(r.vol_20d * 100).toFixed(0)}%`}</span>
            <span className="td r num">{r.rsi_14 === null ? "—" : r.rsi_14.toFixed(0)}</span>
            <span className="td r num">{r.dist_52w_high_pct === null ? "—" : `${r.dist_52w_high_pct.toFixed(1)}%`}</span>
            <span className="td r num">{yn(r.above_sma_50)}</span><span className="td r num">{yn(r.above_sma_200)}</span>
          </div>
        ))}
        {windowed && win.after > 0 && <div className="spacer" style={{ height: win.after }} aria-hidden="true" />}
        {res && res.rows.length > 0 && rows.length === 0 && <Empty title="No instruments match" detail={excluded ? `${excluded} excluded for missing data.` : "Loosen a filter."} />}
      </div>
      <div className="panel-foot">
        <span className="muted">{res ? `${res.source === "store" ? `${res.coverage.stored ?? 0}/${res.coverage.members} stored · ` : ""}coverage ${res.coverage.complete}/${res.coverage.members} complete · ${excluded} excluded for missing data · ${res.note}` : ""}</span>
        {res?.rows[0] && <StatusTag status={res.rows[0].status as "LIVE"} compact />}
      </div>
    </div>
  );
}
