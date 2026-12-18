import { useEffect, useRef, useState } from "react";
import { createChart, type Bar, type ChartApi, type TimeframeId } from "./vendor/tickframe/tickframe.esm.js";
import { board, onRow, useTT, type Row } from "./data";
import { AlertRow, Chg, go, Range, Star } from "./ui";
import { crore, num, px, vol } from "./util";

const TFS: TimeframeId[] = ["1m", "5m", "15m", "30m", "1h", "1D"];
const TYPES = ["candles", "hollow", "line"] as const;
type Ind = { id: string; label: string; type: "ema" | "sma"; period: number; color: string };
const INDS: Ind[] = [
  { id: "e9", label: "EMA 9", type: "ema", period: 9, color: "#f59e0b" },
  { id: "e20", label: "EMA 20", type: "ema", period: 20, color: "#60a5fa" },
  { id: "e50", label: "EMA 50", type: "ema", period: 50, color: "#a78bfa" },
  { id: "s200", label: "SMA 200", type: "sma", period: 200, color: "#f472b6" },
];

async function fetchBars(key: string, tf: TimeframeId, count: number, before: number | null, inst?: string): Promise<Bar[]> {
  const q = new URLSearchParams({ key, tf, count: String(count) });
  if (before != null) q.set("before", String(before));
  if (inst) q.set("inst", inst);
  const res = await fetch(`/api/v1/tt/bars?${q}`);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  const j = (await res.json()) as { bars: Bar[]; status: string; note?: string };
  if (!j.bars.length && before == null && j.note) throw new Error(j.note);
  return j.bars;
}

export function ChartDrawer() {
  const key = useTT((s) => s.chartKey);
  const [full, setFull] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && (e.target as HTMLElement)?.tagName !== "INPUT") useTT.getState().setChart(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  if (!key) return null;
  const r = board.byKey.get(key);
  if (!r) return null;
  return (
    <>
      <div className="scrim" onClick={() => useTT.getState().setChart(null)} />
      <aside className={`drawer ${full ? "full" : ""}`} aria-label={`${r.sym} chart`}>
        <Head r={r} full={full} setFull={setFull} />
        <div className="dbody">
          <ChartPane key={key} r={r} />
          <Side r={r} />
        </div>
      </aside>
    </>
  );
}

function Head({ r, full, setFull }: { r: Row; full: boolean; setFull: (f: boolean) => void }) {
  useTT((s) => s.tick);
  return (
    <div className="dhead">
      {r.kind === "S" && <Star k={r.key} />}
      <span className="t">{r.sym}</span>
      <span className="muted" style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.name}</span>
      <span className="p num">{px(r.last)}</span>
      <span className="p"><Chg v={r.chg} /></span>
      {r.kind === "S" && <span className="tag">{r.bucket}</span>}
      {r.industry && r.kind === "S" && <span className="tag">{r.industry}</span>}
      {r.kind === "F" && <><span className="tag">expiry {r.exp}</span><span className="tag">lot {r.lot}</span>
        <button className="chip" onClick={() => { useTT.getState().setChart(null); go(`#/future/${encodeURIComponent(r.und!)}`); }}>Futures detail ›</button>
        <button className="chip" onClick={() => { useTT.getState().setChart(null); go(`#/options/${encodeURIComponent(r.und!)}`); }}>Option chain ›</button></>}
      {r.kind === "O" && <span className="tag">option contract · candles refresh on reload (no live ticks)</span>}
      <span style={{ flex: 1 }} />
      <button className="iconbtn" onClick={() => setFull(!full)} title="Full width">{full ? "⇥ Dock" : "⤢ Full"}</button>
      <button className="iconbtn" onClick={() => useTT.getState().setChart(null)} title="Close (Esc)">✕</button>
    </div>
  );
}

function ChartPane({ r }: { r: Row }) {
  const box = useRef<HTMLDivElement>(null);
  const api = useRef<ChartApi | null>(null);
  const [tf, setTf] = useState<TimeframeId>(() => (localStorage.getItem("tt.tf") as TimeframeId) || "5m");
  const [type, setType] = useState<(typeof TYPES)[number]>(() => (localStorage.getItem("tt.type") as (typeof TYPES)[number]) || "candles");
  const [on, setOn] = useState<string[]>(() => JSON.parse(localStorage.getItem("tt.inds") ?? '["e20","e50"]'));
  const [measure, setMeasure] = useState(false);
  const measureRef = useRef(false);
  measureRef.current = measure;
  const [err, setErr] = useState<string | null>(null);
  const ids = useRef<Record<string, string>>({});

  useEffect(() => {
    const el = box.current!;
    const chart = createChart(el, {
      symbol: r.sym, timeframe: tf, theme: "dark", timeZone: "local", chartType: type, volume: r.kind === "S" || r.kind === "F" || r.kind === "O",
      sourceLabel: "Dhan · live", historyChunk: 600, continuous: false, xray: "click", watermark: true, gapMarkers: false,
    });
    api.current = chart;
    const offs = [
      chart.on("requestHistory", async ({ timeframe, before, count }) => {
        try {
          const bars = await fetchBars(r.key, timeframe, count, before, r.kind === "O" ? r.inst : undefined);
          if (chart.destroyed) return;
          setErr(null);
          if (before == null) chart.setHistory(bars, { timeframe, formingLast: true });
          else chart.prependHistory(bars, { timeframe, exhausted: bars.length < count });
        } catch (e) {
          if (chart.destroyed) return;
          chart.historyFailed(before, { timeframe });
          setErr((e as Error).message.slice(0, 160));
        }
      }),
      chart.on("mode", ({ measure: m }) => setMeasure(m)),
      chart.on("timeframe", ({ timeframe }) => setTf(timeframe)),
    ];
    if (r.kind !== "O") chart.setFeedStatus({ state: "live" });
    const off = onRow(r.key, (row) => {
      if (row.last != null && !chart.destroyed) chart.pushTick({ time: row.t ?? Date.now(), price: row.last, dayVolume: row.vol ?? undefined });
    });
    for (const id of on) {
      const d = INDS.find((x) => x.id === id);
      if (d) ids.current[id] = chart.addIndicator(d.type, d.period, d.color);
    }
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT") return;
      const n = Number(e.key);
      if (n >= 1 && n <= TFS.length) pick(TFS[n - 1]);
      else if (e.key === "m" || e.key === "M") chart.setMeasureMode(!measureRef.current);
      else if (e.key === "End") chart.scrollToRealtime();
      else if (e.key === "Home") chart.fitContent();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      off();
      offs.forEach((f) => f());
      chart.destroy();
      api.current = null;
      ids.current = {};
    };
    // the chart is created once per instrument (the parent keys this component by instrument)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pick = (t: TimeframeId) => { setTf(t); localStorage.setItem("tt.tf", t); api.current?.setTimeframe(t); };
  const cycle = () => {
    const t = TYPES[(TYPES.indexOf(type) + 1) % TYPES.length];
    setType(t); localStorage.setItem("tt.type", t); api.current?.setOptions({ chartType: t });
  };
  const toggle = (id: string) => {
    const chart = api.current;
    if (!chart) return;
    const d = INDS.find((x) => x.id === id)!;
    let next: string[];
    if (ids.current[id]) { chart.removeIndicator(ids.current[id]); delete ids.current[id]; next = on.filter((x) => x !== id); }
    else { ids.current[id] = chart.addIndicator(d.type, d.period, d.color); next = [...on, id]; }
    setOn(next); localStorage.setItem("tt.inds", JSON.stringify(next));
  };
  return (
    <div style={{ display: "grid", gridTemplateRows: "auto 1fr", minHeight: 0, minWidth: 0 }}>
      <div className="toolbar" style={{ padding: "8px 10px", margin: 0, borderBottom: "1px solid var(--line)" }}>
        <div className="seg">{TFS.map((t, n) => <button key={t} className={tf === t ? "on" : ""} onClick={() => pick(t)} title={`Key ${n + 1}`}>{t}</button>)}</div>
        <button className="iconbtn" onClick={cycle} title="Candles → hollow → line">◧ {type}</button>
        <div className="seg">{INDS.map((d) => <button key={d.id} className={on.includes(d.id) ? "on" : ""} onClick={() => toggle(d.id)}>
          <span style={{ color: d.color }}>●</span> {d.label}</button>)}</div>
        <button className={`iconbtn ${measure ? "on" : ""}`} onClick={() => api.current?.setMeasureMode(!measure)} title="Measure a move: drag across candles (M)">📏 Measure</button>
        <button className="iconbtn" onClick={() => api.current?.fitContent()} title="Fit all (Home)">⤢ Fit</button>
        <button className="iconbtn" onClick={() => api.current?.scrollToRealtime()} title="Jump to live (End)">⏵ Live</button>
        <span className="note">Drag to pan · wheel to zoom · drag an axis to scale · click a candle to look inside</span>
      </div>
      <div className="chartbox">
        <div ref={box} />
        {err && <div className="empty" style={{ position: "absolute", top: 40, left: 0, right: 0 }}>History unavailable: {err}</div>}
      </div>
    </div>
  );
}

function Side({ r }: { r: Row }) {
  useTT((s) => s.tick);
  useTT((s) => s.alertTick);
  const alerts = (board.alertsByKey.get(r.key) ?? []).slice(-30).reverse();
  const ixs = r.kind === "S" ? r.idx.map((id) => board.indexById.get(id)).filter(Boolean) : [];
  return (
    <div className="dside">
      <div className="card">
        <h3>Today</h3>
        <div className="kv"><span>Open</span><b className="num">{px(r.op)}</b></div>
        <div className="kv"><span>High / Low</span><b className="num">{px(r.hi)} / {px(r.lo)}</b></div>
        <div className="kv"><span>Prev close</span><b className="num">{px(r.pc)}</b></div>
        <div className="kv"><span>Gap</span><b><Chg v={r.gap} /></b></div>
        {r.kind === "F" && <>
          <div className="kv"><span>Open interest</span><b className="num">{vol(r.oi)} <Chg v={r.oic} /></b></div>
          <div className="kv"><span>Basis (fut − spot)</span><b className="num">{num(r.bas, 2)} · <Chg v={r.basp} /></b></div>
          <div className="kv"><span>Carry (annualised)</span><b className="num">{r.cry != null ? `${num(r.cry, 1)}%` : "—"}</b></div>
          <div className="kv"><span>Buildup</span><b>{r.bu ? board.buildup[String(r.bu)] : r.bu === 0 ? "Neutral" : "—"}</b></div>
          <div className="kv"><span>Days to expiry</span><b className="num">{num(r.dte, 1)}</b></div>
          <div className="kv"><span>VWAP</span><b className="num">{px(r.atp)} <Chg v={r.vw} /></b></div>
          <div className="kv"><span>Contracts traded</span><b className="num">{r.vol != null && r.lot ? vol(r.vol / r.lot) : "—"}</b></div>
          <div className="kv"><span>Turnover</span><b className="num">{crore(r.val)}</b></div>
        </>}
        {r.kind === "S" && <>
          <div className="kv"><span>VWAP</span><b className="num">{px(r.atp)} <Chg v={r.vw} /></b></div>
          <div className="kv"><span>Volume</span><b className="num">{vol(r.vol)}</b></div>
          <div className="kv"><span>Turnover</span><b className="num">{crore(r.val)}</b></div>
          <div className="kv"><span>Relative volume</span><b className="num">{r.rvol != null ? `${num(r.rvol)}×` : "—"}</b></div>
          <div className="kv"><span>Bid share of book</span><b className="num">{r.bp != null ? `${num(r.bp, 0)}%` : "—"}</b></div>
        </>}
        <div className="kv"><span>5m / 15m</span><b><Chg v={r.r5} /> / <Chg v={r.r15} /></b></div>
        <div className="kv"><span>Momentum σ (15m)</span><b className="num">{num(r.sc)}</b></div>
        <div className="kv"><span>RSI 14 (5m) · trend</span><b className="num">{num(r.rsi, 0)} · {r.tr === 1 ? "EMA9 > EMA21" : r.tr === -1 ? "EMA9 < EMA21" : "—"}</b></div>
        <div className="kv" style={{ display: "block" }}><span>Day range</span><div style={{ marginTop: 6 }}><Range lo={r.lo} hi={r.hi} v={r.last} /></div></div>
        <div className="kv" style={{ display: "block" }}><span>52-week position {r.w52 != null ? `(${num(r.w52, 0)}%)` : ""}</span><div style={{ marginTop: 6 }}><Range lo={0} hi={100} v={r.w52} /></div></div>
      </div>
      {ixs.length > 0 && (
        <div className="card">
          <h3>Member of <small>{ixs.length} indices</small></h3>
          <div className="chips">{ixs.map((ix) => <button key={ix!.id} className="chip" onClick={() => { useTT.getState().setChart(null); go(`#/index/${ix!.id}`); }}>{ix!.name}</button>)}</div>
        </div>
      )}
      <div className="card">
        <h3>Alerts today <small>{alerts.length}</small></h3>
        {alerts.length ? <div className="alist">{alerts.map((a) => <AlertRow key={a.id} a={a} />)}</div> : <div className="empty">None yet</div>}
      </div>
      <p className="note">Prices: Dhan live feed. Charts use unadjusted Dhan candles. Alerts describe what happened; they are not advice.</p>
    </div>
  );
}
