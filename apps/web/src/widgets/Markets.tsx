import { useEffect, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { ColorType, LineSeries, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { api, qs } from "../api/http";
import type { DataStatus, Quote } from "../api/types";
import { Delta, Empty, LinkChip, PanelHeader, Segmented, StatusTag } from "../components";
import { openChart } from "../dock";
import { useInstrument, usePoll } from "../hooks";
import { fmtPrice } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

interface Ribbon { id: string; label: string; value: number | null; change_pct: number | null; unit: string; prov: { status: DataStatus; note?: string | null } }
interface Overview {
  market: string; label: string; indices: Ribbon[]; universe_note?: string;
  breadth?: { advancers: number; decliners: number; unchanged: number; unavailable: number; members: number; ad_ratio: number | null; mean_change_pct: number | null };
  leaders?: Quote[]; laggards?: Quote[]; session?: { state: string; local_time: string };
  sectors?: { name: string; change_pct: number | null; covered: number; members: number }[];
  macro?: { id: string; label: string; value: number | null; unit: string; change: number | null; prov: { status: DataStatus; note?: string | null } }[];
  curve?: { spreads: Record<string, number | null>; as_of: string | null; status: DataStatus };
}
const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}%`);
const cls = (v: number | null | undefined) => (v == null ? "" : v >= 0 ? "up" : "down");

function cssVar(name: string, fallback = "#888"): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

export function MarketOverviewPanel(props: IDockviewPanelProps) {
  const market = ((props.params ?? {}) as { market?: string }).market ?? "IN";
  const { data, error } = usePoll(() => api<Overview>(`/api/v1/markets/overview?${qs({ market })}`), 5000, [market]);
  const b = data?.breadth;
  const cur = market === "US" ? "USD" : "INR";
  const quoteRow = (x: Quote) => (
    <div key={x.key} className="tr" role="row" onClick={() => openChart(x.key)}>
      <span className="td sym-cell"><b>{x.symbol}</b></span><span className="td r num">{fmtPrice(x.last, cur)}</span>
      <span className="td r num"><Delta pct={x.change_pct} showAbs={false} /></span><span />
    </div>
  );
  return (
    <div className="panel" data-testid={`market-${market}`}>
      <PanelHeader title={<><span className="sym">{data?.label ?? market}</span>{data?.session && <span className="muted">{data.session.state} · {data.session.local_time}</span>}</>} />
      {!data && error && <Empty title="Overview unavailable" detail={error} />}
      {data && (
        <div className="scroll">
          <div className="tiles">
            {data.indices.map((r) => (
              <div key={r.id} className="tile-q" title={r.prov.note ?? undefined}>
                <div className="muted small">{r.label}</div>
                <div className="num big">{r.value == null ? "N/A" : r.value.toLocaleString("en-US", { maximumFractionDigits: 2 })}</div>
                <div className={`num ${cls(r.change_pct)}`}>{pct(r.change_pct)} <StatusTag status={r.prov.status} note={r.prov.note} compact /></div>
              </div>
            ))}
          </div>
          {b && (
            <>
              <div className="section-label">Breadth <span className="muted">({data.universe_note})</span></div>
              <div className="auction-bar" role="img" aria-label={`${b.advancers} advancing, ${b.decliners} declining`}>
                <div className="buy" style={{ width: `${(b.advancers / Math.max(1, b.members)) * 100}%` }}>▲ {b.advancers}</div>
                <div className="flat" style={{ width: `${(b.unchanged / Math.max(1, b.members)) * 100}%` }}>{b.unchanged || ""}</div>
                <div className="sell" style={{ width: `${(b.decliners / Math.max(1, b.members)) * 100}%` }}>▼ {b.decliners}</div>
              </div>
              <div className="opt-summary"><span>A/D ratio <b className="num">{b.ad_ratio ?? "—"}</b></span>
                <span>Mean change <b className={`num ${cls(b.mean_change_pct)}`}>{pct(b.mean_change_pct)}</b></span>
                {b.unavailable ? <span className="muted">{b.unavailable} without a usable quote</span> : null}</div>
              <div className="two-col">
                <div><div className="section-label">Leaders</div><div className="table">{data.leaders?.map(quoteRow)}</div></div>
                <div><div className="section-label">Laggards</div><div className="table">{data.laggards?.map(quoteRow)}</div></div>
              </div>
            </>
          )}
          {data.sectors && (
            <><div className="section-label">Sectors</div>
              <div className="chips">{data.sectors.map((s) => <span key={s.name} className={`chip ${cls(s.change_pct)}`}>{s.name} {pct(s.change_pct)}</span>)}</div></>
          )}
          {data.macro && (
            <><div className="section-label">Rates, FX and commodities</div>
              <div className="table">{data.macro.map((m) => (
                <div key={m.id} className="tr" title={m.prov.note ?? undefined}><span className="td">{m.label}</span>
                  <span className="td r num">{m.value == null ? "N/A" : `${m.value.toLocaleString("en-US", { maximumFractionDigits: 3 })} ${m.unit}`}</span>
                  <span className="td r num">{m.change == null ? "" : `${m.change >= 0 ? "+" : "−"}${Math.abs(m.change).toFixed(2)}`}</span>
                  <span className="td r"><StatusTag status={m.prov.status} compact /></span></div>
              ))}</div>
              {data.curve && <div className="opt-summary"><span>US 2s10s <b className="num">{data.curve.spreads["2s10s_bp"] ?? "—"} bp</b></span>
                <span>3m10y <b className="num">{data.curve.spreads["3m10y_bp"] ?? "—"} bp</b></span><span className="muted">{data.curve.as_of ?? ""}</span></div>}</>
          )}
        </div>
      )}
    </div>
  );
}

interface Futures {
  symbol: string; spot: number | null; spot_status: DataStatus; contract_source: string; note: string;
  assumptions: { rate: number; dividend_yield: number; model: string };
  contracts: { expiry: string; days: number; price: number | null; fair: number | null; basis: number | null; basis_pct: number | null;
    carry_pct: number | null; mispricing_bps: number | null; lot: number | null; contract_value: number | null; status: DataStatus }[];
  calendar_spreads: { near: string; far: string; spread: number }[];
}
const UNDERLYINGS = [{ value: "dhan:IDX_I:13", label: "NIFTY" }, { value: "dhan:IDX_I:25", label: "BANKNIFTY" },
  { value: "dhan:IDX_I:27", label: "FINNIFTY" }, { value: "dhan:IDX_I:51", label: "SENSEX" }];

export function FuturesPanel(_props: IDockviewPanelProps) {
  const [u, setU] = useState("dhan:IDX_I:13");
  const { data, error } = usePoll(() => api<Futures>(`/api/v1/futures?${qs({ underlying: u })}`), 3000, [u]);
  const f = data;
  return (
    <div className="panel" data-testid="futures-panel">
      <PanelHeader title={<span className="sym">Index futures</span>} right={f && <StatusTag status={f.contracts[0]?.status ?? f.spot_status} note={f.note} compact />}>
        <Segmented label="Underlying" value={u} onChange={setU} options={UNDERLYINGS} />
      </PanelHeader>
      {!f && error && <Empty title="Futures unavailable" detail={error} />}
      {f && (
        <div className="scroll">
          <div className="opt-summary"><span>Spot <b className="num">{fmtPrice(f.spot)}</b></span>
            <span className="muted">r {(f.assumptions.rate * 100).toFixed(2)}% · q {(f.assumptions.dividend_yield * 100).toFixed(2)}% · {f.assumptions.model}</span></div>
          {f.contracts.length === 0 && <Empty title="No contracts" detail={`${f.contract_source}. ${f.note}`} />}
          <div className="table fut-table">
            <div className="tr thead"><span className="th">Expiry</span><span className="th r">Days</span><span className="th r">Price</span><span className="th r">Fair</span>
              <span className="th r">Basis</span><span className="th r">Carry % pa</span><span className="th r">vs fair bp</span><span className="th r">Lot · value</span></div>
            {f.contracts.map((c) => (
              <div key={c.expiry} className="tr" role="row"><span className="td">{c.expiry}</span><span className="td r num">{c.days.toFixed(1)}</span>
                <span className="td r num">{fmtPrice(c.price)}</span><span className="td r num muted">{fmtPrice(c.fair)}</span>
                <span className={`td r num ${cls(c.basis)}`}>{c.basis == null ? "—" : `${c.basis.toFixed(2)} (${c.basis_pct?.toFixed(2)}%)`}</span>
                <span className="td r num">{c.carry_pct?.toFixed(2) ?? "—"}</span><span className="td r num">{c.mispricing_bps?.toFixed(1) ?? "—"}</span>
                <span className="td r num">{c.lot ?? "—"} · {c.contract_value ? c.contract_value.toLocaleString("en-IN") : "—"}</span></div>
            ))}
          </div>
          {f.calendar_spreads.length > 0 && <div className="opt-summary">{f.calendar_spreads.map((s) => <span key={s.far}>{s.near} → {s.far} <b className="num">{s.spread.toFixed(2)}</b></span>)}</div>}
          <ul className="notes"><li>Contracts: {f.contract_source}.</li><li>{f.note}. Carry = ln(F/S)/T, annualised; it includes the market's dividend and financing view.</li></ul>
        </div>
      )}
    </div>
  );
}

interface Flows {
  covered: number; members: number; status: DataStatus | null; note: string | null; basis: string;
  sectors: { sector: string; members: number; d_fii: number | null; d_dii: number | null }[];
  fii_added: { key: string; symbol: string; d_fii: number | null; fii: number | null; period: string | null }[];
  fii_cut: { key: string; symbol: string; d_fii: number | null; fii: number | null; period: string | null }[];
}
const pp = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)} pp`);

export function FlowsPanel(_props: IDockviewPanelProps) {
  const { data, error } = usePoll(() => api<Flows>("/api/v1/flows"), 600_000, []);
  const list = (rows: Flows["fii_added"]) => (
    <div className="table">{rows.map((r) => (
      <div key={r.key} className="tr" role="row" onClick={() => openChart(r.key)}><span className="td"><b>{r.symbol}</b></span>
        <span className={`td r num ${cls(r.d_fii)}`}>{pp(r.d_fii)}</span><span className="td r num muted">{r.fii?.toFixed(1) ?? "—"}%</span><span /></div>
    ))}</div>
  );
  return (
    <div className="panel" data-testid="flows-panel">
      <PanelHeader title={<span className="sym">Institutional holdings</span>} right={data?.status && <StatusTag status={data.status} note={data.note} compact />} />
      {!data && error && <Empty title="Holding data unavailable" detail={error} />}
      {data && (
        <div className="scroll">
          <div className="notice">{data.basis}</div>
          <div className="table fl-sectors">
            <div className="tr thead"><span className="th">Sector</span><span className="th r">FII Δ</span><span className="th r">DII Δ</span><span className="th r">n</span></div>
            {data.sectors.map((s) => (
              <div key={s.sector} className="tr"><span className="td">{s.sector}</span><span className={`td r num ${cls(s.d_fii)}`}>{pp(s.d_fii)}</span>
                <span className={`td r num ${cls(s.d_dii)}`}>{pp(s.d_dii)}</span><span className="td r num muted">{s.members}</span></div>
            ))}
          </div>
          <div className="two-col">
            <div><div className="section-label">FII raised stake</div>{list(data.fii_added)}</div>
            <div><div className="section-label">FII cut stake</div>{list(data.fii_cut)}</div>
          </div>
        </div>
      )}
      <div className="panel-foot"><span className="muted">{data ? `${data.covered}/${data.members} covered (curated large caps)` : ""}</span></div>
    </div>
  );
}

interface Recorder { enabled: boolean; retention_days: number; n: number; keys: number; first: string | null; last: string | null }

export function ReplayPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const inst = useInstrument(key);
  const [tick, setTick] = useState(0);
  const rec = usePoll(() => api<Recorder>("/api/v1/recorder"), 10_000, [tick]);
  const { data } = usePoll(() => api<{ key: string; ticks: { ts: string; last: number }[] }>(`/api/v1/recorder/ticks?${qs({ key, hours: 24 })}`), 15_000, [key, tick]);
  const ticks = data?.key === key ? data.ticks : [];
  const [pos, setPos] = useState<number | null>(null);
  const [speed, setSpeed] = useState<"10" | "60" | "300">("60");
  const host = useRef<HTMLDivElement>(null);
  const h = useRef<{ chart: IChartApi; line: ISeriesApi<"Line"> } | null>(null);
  useEffect(() => {
    if (!host.current) return;
    const chart = createChart(host.current, { autoSize: true, layout: { background: { type: ColorType.Solid, color: cssVar("--panel") }, textColor: cssVar("--text-2"), attributionLogo: true },
      grid: { vertLines: { color: "rgba(110,130,165,0.16)" }, horzLines: { color: "rgba(110,130,165,0.16)" } }, timeScale: { timeVisible: true, secondsVisible: true } });
    h.current = { chart, line: chart.addSeries(LineSeries, { color: cssVar("--cyan"), lineWidth: 2 }) };
    return () => { chart.remove(); h.current = null; };
  }, []);
  const shown = pos === null ? ticks : ticks.slice(0, pos);
  useEffect(() => {
    const pts = shown.map((t) => ({ time: Math.floor(Date.parse(t.ts) / 1000) as UTCTimestamp, value: t.last }));
    const dedup = pts.filter((p, i) => i === 0 || p.time > pts[i - 1].time);
    h.current?.line.setData(dedup);
  }, [shown.length, key]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {          // playback: recorded seconds advance `speed` times faster than real time
    if (pos === null || pos >= ticks.length) return;
    const dt = pos > 0 ? (Date.parse(ticks[pos].ts) - Date.parse(ticks[pos - 1].ts)) / Number(speed) : 0;
    const t = window.setTimeout(() => setPos((p) => (p === null ? null : p + 1)), Math.min(1000, Math.max(16, dt)));
    return () => window.clearTimeout(t);
  }, [pos, ticks, speed]);
  const toggle = (enabled: boolean) => api("/api/v1/recorder", { method: "PUT", body: JSON.stringify({ enabled }) }).then(() => setTick((x) => x + 1), () => undefined);
  return (
    <div className="panel" data-testid="replay-panel">
      <PanelHeader title={<><LinkChip group={group} onToggle={() => props.api.updateParameters({ ...params, group: group === "A" ? "B" : "A" })} />
        <span className="sym">{inst?.symbol ?? key.split(":").pop()}</span><span className="muted">recorded ticks · replay</span></>}>
        <button type="button" className="btn" onClick={() => toggle(!rec.data?.enabled)} aria-pressed={!!rec.data?.enabled}>
          {rec.data?.enabled ? "Recording watchlist ●" : "Start recording watchlist"}</button>
      </PanelHeader>
      <div className="filters">
        <button type="button" className="btn" disabled={ticks.length < 2} onClick={() => setPos(pos === null || pos >= ticks.length ? 1 : null)}>
          {pos === null || pos >= ticks.length ? "▶ Replay" : "■ Show all"}</button>
        <Segmented label="Replay speed" value={speed} onChange={setSpeed} options={[{ value: "10", label: "10×" }, { value: "60", label: "60×" }, { value: "300", label: "300×" }]} />
        <span className="muted">{ticks.length} ticks in 24 h{pos !== null ? ` · ${Math.min(pos, ticks.length)}/${ticks.length}` : ""}</span>
      </div>
      {ticks.length === 0 && <Empty title="Nothing recorded for this instrument" detail="Recording is off by default. It stores watchlist ticks locally (check your data licence first)." />}
      <div ref={host} className="macro-chart" style={{ display: ticks.length ? "block" : "none" }} />
      <div className="panel-foot"><span className="muted">{rec.data ? `${rec.data.n.toLocaleString()} ticks stored · ${rec.data.keys} instruments · retention ${rec.data.retention_days} d` : ""}</span></div>
    </div>
  );
}
