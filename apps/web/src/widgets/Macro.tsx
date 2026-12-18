import { useEffect, useMemo, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { ColorType, CrosshairMode, LineSeries, createChart, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api/http";
import type { DataStatus, Provenance } from "../api/types";
import { Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { usePoll, useSize } from "../hooks";

type Prov = Provenance & { status: DataStatus };
interface CatalogSeries { id: string; title: string; units: string; freq: string; transform: "level" | "yoy" | "diff" }
interface Catalog { groups: { name: string; series: CatalogSeries[] }[]; source: string; available: boolean; note: string }
interface Series {
  id: string; title: string; units: string; freq: string; transform: string; vintage: string | null;
  observations: { date: string; value: number | null }[]; latest: { date: string; value: number } | null; prov: Prov;
}
interface Curve {
  available: boolean; as_of?: string | null; spreads: Record<string, number | null>; states?: string[]; prov: Prov;
  tenors: { tenor: string; years: number; id: string; value: number | null; chg_1d_bp: number | null; chg_1m_bp: number | null;
    chg_1y_bp: number | null; m1: number | null; y1: number | null }[];
}
interface Calendar { available: boolean; today: string; rows: { date: string; release_id: number; name: string; past: boolean }[]; prov: Prov }

function cssVar(name: string, fallback = "#888"): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}
const FREQ: Record<string, string> = { D: "daily", M: "monthly", Q: "quarterly" };
const RANGES = { "1Y": 1, "5Y": 5, "10Y": 10, MAX: 0 } as const;
type Range = keyof typeof RANGES;
const bp = (v: number | null) => (v === null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}`);
const fmt = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "—" : v.toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: Math.min(d, 2) }));

function LineChart({ points }: { points: { date: string; value: number | null }[] }) {
  const host = useRef<HTMLDivElement>(null);
  const h = useRef<{ chart: IChartApi; line: ISeriesApi<"Line"> } | null>(null);
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const chart = createChart(el, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: cssVar("--panel") }, textColor: cssVar("--text-2"),
        fontFamily: cssVar("--mono", "monospace"), fontSize: 11, attributionLogo: true },
      grid: { vertLines: { color: "rgba(110,130,165,0.16)" }, horzLines: { color: "rgba(110,130,165,0.16)" } },
      crosshair: { mode: CrosshairMode.Normal }, rightPriceScale: { borderColor: cssVar("--line") },
      timeScale: { borderColor: cssVar("--line") },
    });
    const line = chart.addSeries(LineSeries, { color: cssVar("--cyan"), lineWidth: 2, priceLineVisible: false });
    h.current = { chart, line };
    return () => { chart.remove(); h.current = null; };
  }, []);
  useEffect(() => {
    if (!h.current) return;
    h.current.line.setData(points.filter((p) => p.value !== null).map((p) => ({ time: p.date as Time, value: p.value as number })));
    h.current.chart.timeScale().fitContent();
  }, [points]);
  return <div ref={host} className="macro-chart" data-testid="macro-chart" />;
}

export function MacroLabPanel(_props: IDockviewPanelProps) {
  const cat = usePoll(() => api<Catalog>("/api/v1/macro/catalog"), 3_600_000, []);
  const [id, setId] = useState("DGS10");
  const [transform, setTransform] = useState<"level" | "yoy" | "diff">("level");
  const [range, setRange] = useState<Range>("5Y");
  const [vintage, setVintage] = useState("");
  const spec = useMemo(() => cat.data?.groups.flatMap((g) => g.series).find((s) => s.id === id), [cat.data, id]);
  const start = useMemo(() => {
    const years = RANGES[range];
    if (!years) return undefined;
    const d = new Date();
    d.setFullYear(d.getFullYear() - years);
    return d.toISOString().slice(0, 10);
  }, [range]);
  const { data, error } = usePoll(() => api<Series>(`/api/v1/macro/series?${qs({ id, transform, start, vintage: vintage || undefined })}`),
    600_000, [id, transform, start, vintage]);
  const s = data?.id === id && data.transform === transform ? data : undefined;
  const pick = (x: CatalogSeries) => { setId(x.id); setTransform(x.transform); };

  return (
    <div className="panel" data-testid="macrolab-panel">
      <PanelHeader title={<><span className="sym">Macro Lab</span><span className="muted">{cat.data?.source === "demo" ? "simulated" : "FRED / ALFRED"}</span></>}
        right={s && <StatusTag status={s.prov.status} note={s.prov.note} compact />} />
      {cat.data && !cat.data.available && <Empty title="Macro data not configured" detail={cat.data.note} />}
      {cat.data?.available && (
        <div className="macro-body">
          <nav className="macro-list" aria-label="Series">
            {cat.data.groups.map((g) => (
              <div key={g.name}>
                <div className="section-label">{g.name}</div>
                {g.series.map((x) => (
                  <button key={x.id} type="button" className={`macro-item ${x.id === id ? "on" : ""}`} aria-pressed={x.id === id} onClick={() => pick(x)}
                    title={`${x.id} · ${FREQ[x.freq] ?? x.freq} · ${x.units}`}>{x.title}</button>
                ))}
              </div>
            ))}
          </nav>
          <div className="macro-main">
            <div className="opt-summary">
              <span><b>{spec?.title ?? id}</b> <span className="muted">{id} · {FREQ[spec?.freq ?? ""] ?? ""}</span></span>
              <span>Latest <b className="num" data-testid="macro-latest">{s?.latest ? `${fmt(s.latest.value, 3)} ${s.units}` : "—"}</b>
                <span className="muted"> {s?.latest?.date ?? ""}</span></span>
            </div>
            <div className="filters">
              <Segmented label="Transform" value={transform} onChange={setTransform}
                options={[{ value: "level", label: "Level" }, { value: "yoy", label: "YoY %" }, { value: "diff", label: "Change" }]} />
              <Segmented label="Range" value={range} onChange={setRange} options={(Object.keys(RANGES) as Range[]).map((r) => ({ value: r, label: r }))} />
              <label className="frange" title="ALFRED: show the data as it was known on this date (before later revisions)">
                <span className="muted">as known on</span>
                <input type="date" aria-label="Vintage date" value={vintage} onChange={(e) => setVintage(e.target.value)} className="date-in" />
              </label>
              {vintage && <button type="button" className="btn" onClick={() => setVintage("")}>Latest data</button>}
            </div>
            {!s && error && <Empty title="Series unavailable" detail={error} />}
            {s && s.observations.length === 0 && <Empty title="No observations" detail={s.prov.note} />}
            {s && s.observations.length > 0 && <LineChart points={s.observations} />}
            <div className="panel-foot"><span className="muted">{s?.prov.note ?? cat.data.note}</span>
              <span className="muted">{s ? `${s.observations.length} obs · ${s.units}` : ""}</span></div>
          </div>
        </div>
      )}
    </div>
  );
}

export function CalendarPanel(_props: IDockviewPanelProps) {
  const { data, error } = usePoll(() => api<Calendar>("/api/v1/macro/calendar"), 3_600_000, []);
  const byDate = useMemo(() => {
    const m = new Map<string, Calendar["rows"]>();
    for (const r of data?.rows ?? []) m.set(r.date, [...(m.get(r.date) ?? []), r]);
    return [...m.entries()];
  }, [data]);
  const wd = (d: string) => new Date(`${d}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short", timeZone: "UTC" });
  return (
    <div className="panel" data-testid="calendar-panel">
      <PanelHeader title={<><span className="sym">Economic calendar</span><span className="muted">US releases</span></>}
        right={data && <StatusTag status={data.prov.status} note={data.prov.note} compact />} />
      {!data && error && <Empty title="Calendar unavailable" detail={error} />}
      {data && !data.available && <Empty title="Calendar unavailable" detail={data.prov.note} />}
      <div className="scroll">
        {byDate.map(([d, rows]) => (
          <div key={d} className={`cal-day ${d === data?.today ? "today" : rows[0].past ? "past" : ""}`}>
            <div className="cal-date">{wd(d)}{d === data?.today ? " · today" : ""}</div>
            {rows.map((r) => <div key={`${d}-${r.release_id}`} className="cal-row">{r.name}</div>)}
          </div>
        ))}
      </div>
      <div className="panel-foot"><span className="muted">{data?.prov.note ?? ""} · times are set by the source agencies</span></div>
    </div>
  );
}

function CurveChart({ curve }: { curve: Curve }) {
  const [box, size] = useSize<HTMLDivElement>();
  const rows = curve.tenors;
  const w = Math.max(size.width, 240), h = 190, l = 40, r = 12, t = 12, b = 26;
  const vals = rows.flatMap((x) => [x.value, x.m1, x.y1]).filter((v): v is number => v !== null);
  if (!vals.length) return null;
  const lo = Math.min(...vals) - 0.1, hi = Math.max(...vals) + 0.1;
  const x = (i: number) => l + ((w - l - r) * i) / Math.max(1, rows.length - 1);
  const y = (v: number) => t + (h - t - b) * (1 - (v - lo) / (hi - lo));
  const path = (k: "value" | "m1" | "y1") => rows.map((row, i) => (row[k] === null ? null : `${x(i)},${y(row[k] as number)}`)).filter(Boolean).join(" ");
  const ticks = 4;
  return (
    <div ref={box} className="curve-chart">
      <svg width={w} height={h} role="img" aria-label="US Treasury yield curve: now, one month ago and one year ago">
        {Array.from({ length: ticks + 1 }, (_, i) => lo + ((hi - lo) * i) / ticks).map((v) => (
          <g key={v}><line x1={l} x2={w - r} y1={y(v)} y2={y(v)} className="grid" /><text x={l - 4} y={y(v) + 3} className="axis" textAnchor="end">{v.toFixed(2)}</text></g>
        ))}
        {rows.map((row, i) => <text key={row.tenor} x={x(i)} y={h - 8} className="axis" textAnchor="middle">{row.tenor}</text>)}
        <polyline points={path("y1")} className="c-y1" /><polyline points={path("m1")} className="c-m1" /><polyline points={path("value")} className="c-now" />
        {rows.map((row, i) => row.value !== null && <circle key={row.tenor} cx={x(i)} cy={y(row.value)} r={2.5} className="c-dot" />)}
      </svg>
      <div className="legend"><span className="k now">now</span><span className="k m1">1 month ago</span><span className="k y1">1 year ago</span></div>
    </div>
  );
}

export function CurvePanel(_props: IDockviewPanelProps) {
  const { data, error } = usePoll(() => api<Curve>("/api/v1/macro/curve"), 900_000, []);
  const india = usePoll(() => api<Series>(`/api/v1/macro/series?${qs({ id: "INDIRLTLT01STM", transform: "level", start: "2020-01-01" })}`), 3_600_000, []);
  return (
    <div className="panel" data-testid="curve-panel">
      <PanelHeader title={<><span className="sym">Fixed income</span><span className="muted">US Treasury curve{data?.as_of ? ` · ${data.as_of}` : ""}</span></>}
        right={data && <StatusTag status={data.prov.status} note={data.prov.note} compact />} />
      {!data && error && <Empty title="Curve unavailable" detail={error} />}
      {data && !data.available && <Empty title="Curve unavailable" detail={data.prov.note} />}
      {data?.available && (
        <div className="scroll">
          <CurveChart curve={data} />
          <div className="opt-summary">
            <span>2s10s <b className="num">{bp(data.spreads["2s10s_bp"])} bp</b></span>
            <span>3m10y <b className="num">{bp(data.spreads["3m10y_bp"])} bp</b></span>
            {(data.states ?? []).map((st) => <span key={st} className="chip">{st}</span>)}
          </div>
          <div className="table curve-table">
            <div className="tr thead"><span className="th">Tenor</span><span className="th r">Yield %</span><span className="th r">1d bp</span><span className="th r">1m bp</span><span className="th r">1y bp</span></div>
            {data.tenors.map((row) => (
              <div key={row.tenor} className="tr"><span className="td">{row.tenor} <span className="muted">{row.id}</span></span>
                <span className="td r num">{fmt(row.value, 2)}</span><span className="td r num">{bp(row.chg_1d_bp)}</span>
                <span className="td r num">{bp(row.chg_1m_bp)}</span><span className="td r num">{bp(row.chg_1y_bp)}</span></div>
            ))}
          </div>
          <div className="section-label">India 10-year government bond <span className="muted">(monthly, OECD MEI via FRED)</span></div>
          <div className="opt-summary"><span>Latest <b className="num">{india.data?.latest ? `${fmt(india.data.latest.value, 2)}%` : "—"}</b>
            <span className="muted"> {india.data?.latest?.date ?? india.data?.prov.note ?? ""}</span></span></div>
        </div>
      )}
      <div className="panel-foot"><span className="muted">{data?.prov.note ?? ""}</span></div>
    </div>
  );
}
