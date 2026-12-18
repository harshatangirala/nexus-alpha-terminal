import { useMemo, useState } from "react";
import { api, post } from "../api/http";
import type { DeskBoard, DeskStrategy, DeskSummary, LabOut } from "../api/types";
import { Empty, PanelHeader, Segmented } from "../components";
import { openChart } from "../dock";
import { usePoll } from "../hooks";
import { fmtClock } from "../lib/format";

export const inr = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined || !Number.isFinite(v) ? "-" : `${v < 0 ? "-" : ""}₹${Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits })}`;
const pct = (v: number | null | undefined, d = 0) => (v === null || v === undefined || !Number.isFinite(v) ? "-" : `${(100 * v).toFixed(d)}%`);
const r2 = (v: number | null | undefined) => (v === null || v === undefined || !Number.isFinite(v) ? "-" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}R`);
const tone = (v: number | null | undefined) => (v === null || v === undefined || v === 0 ? "" : v > 0 ? "up" : "down");

export function Spark({ points, width = 120, height = 28 }: { points: number[]; width?: number; height?: number }) {
  if (points.length < 2) return <svg width={width} height={height} aria-hidden="true" />;
  const lo = Math.min(...points), hi = Math.max(...points);
  const sx = (i: number) => (i / (points.length - 1)) * (width - 2) + 1;
  const sy = (v: number) => height - 2 - ((v - lo) / (hi - lo || 1)) * (height - 4);
  const d = points.map((v, i) => `${i ? "L" : "M"}${sx(i).toFixed(1)},${sy(v).toFixed(1)}`).join("");
  const up = points[points.length - 1] >= points[0];
  return (
    <svg width={width} height={height} className="spark" aria-hidden="true">
      {lo < 0 && hi > 0 && <line x1={0} x2={width} y1={sy(0)} y2={sy(0)} className="spark-zero" />}
      <path d={d} className={up ? "spark-up" : "spark-down"} />
    </svg>
  );
}

export function Verdict({ s }: { s?: DeskSummary | null }) {
  if (!s || !s.n) return <span className="verdict v-none" title="No closed trades yet">no trades</span>;
  const cls = { WORKING: "v-good", PROMISING: "v-ok", UNPROVEN: "v-ok", "WARMING UP": "v-none", "NOT WORKING": "v-bad" }[s.verdict] ?? "v-none";
  const help = s.verdict === "WORKING" ? `Mean R > 0 and t ${s.t?.toFixed(2)} clears the multiple-testing hurdle ${s.hurdle_t?.toFixed(2)}`
    : s.verdict === "WARMING UP" ? "Fewer than 20 trades: too early to judge"
      : `t ${s.t?.toFixed(2)} vs hurdle ${s.hurdle_t?.toFixed(2)} (Bonferroni over all strategies)`;
  return <span className={`verdict ${cls}`} title={help}>{s.verdict.toLowerCase()}</span>;
}

function BucketCard({ name, s }: { name: string; s?: DeskSummary }) {
  return (
    <div className="kcard">
      <div className="kcard-title">{name}</div>
      <div className="kcard-big num"><span className={tone(s?.net_pnl)}>{inr(s?.net_pnl)}</span></div>
      <div className="kcard-row muted small">{s?.n ?? 0} closed trades · win {pct(s?.win_rate)} · avg {r2(s?.avg_r)}</div>
      <div className="kcard-row"><Verdict s={s} /> <span className="muted small">max drawdown {inr(s?.max_dd)}</span></div>
    </div>
  );
}

function Limits({ board, refresh }: { board: DeskBoard; refresh: () => void }) {
  const [f, setF] = useState(board.limits);
  const [msg, setMsg] = useState<string | null>(null);
  const save = async (patch: Partial<DeskBoard["limits"]>) => {
    try {
      const out = await api<DeskBoard["limits"]>("/api/v1/strategies/limits", { method: "PUT", body: JSON.stringify(patch) });
      setF(out); setMsg("Saved."); refresh();
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <details className="owner">
      <summary>Owner controls: paper capital and risk limits (the allocator never changes these)</summary>
      <div className="owner-grid">
        <label>Engine <button type="button" className={`btn ${f.enabled ? "primary" : ""}`} onClick={() => save({ enabled: !f.enabled })}>{f.enabled ? "Running - pause" : "Paused - resume"}</button></label>
        <label>Paper capital per strategy (₹)<input type="number" value={f.capital_per_strategy} min={100000} step={100000} onChange={(e) => setF({ ...f, capital_per_strategy: Number(e.target.value) })} /></label>
        <label>Max allocator multiplier<input type="number" value={f.max_multiplier} min={0.25} max={3} step={0.25} onChange={(e) => setF({ ...f, max_multiplier: Number(e.target.value) })} /></label>
        <label>Pause a strategy at drawdown (% of its capital)<input type="number" value={f.max_drawdown_pct} min={1} max={30} step={0.5} onChange={(e) => setF({ ...f, max_drawdown_pct: Number(e.target.value) })} /></label>
        <label>Stop new entries at daily loss (% of all capital)<input type="number" value={f.daily_loss_stop_pct} min={0.25} max={10} step={0.25} onChange={(e) => setF({ ...f, daily_loss_stop_pct: Number(e.target.value) })} /></label>
        <div className="owner-actions">
          <button type="button" className="btn primary" onClick={() => save({ capital_per_strategy: f.capital_per_strategy, max_multiplier: f.max_multiplier, max_drawdown_pct: f.max_drawdown_pct, daily_loss_stop_pct: f.daily_loss_stop_pct })}>Save limits</button>
          <button type="button" className="btn" onClick={async () => { await post("/api/v1/strategies/replay", {}); setMsg("Replay started: results in about a minute."); }}>Re-run history replay</button>
          <button type="button" className="btn danger" onClick={async () => { if (confirm("Delete every paper strategy trade and allocator state?")) { await post("/api/v1/strategies/reset", {}); refresh(); } }}>Reset paper book</button>
        </div>
      </div>
      {msg && <div className="muted small">{msg}</div>}
    </details>
  );
}

function StrategyRow({ s, open, onToggle }: { s: DeskStrategy; open: boolean; onToggle: () => void }) {
  const eq = s.replay_equity.map((p) => p[1]);
  return (
    <>
      <div className={`tr ${open ? "sel" : ""}`} role="row" onClick={onToggle} title={s.thesis}>
        <span className="td"><b>{s.name}</b><span className="venue">{s.id}</span></span>
        <span className="td"><span className={`bucket b-${s.bucket}`}>{s.bucket}</span></span>
        <span className="td"><span className={`st st-${s.status.toLowerCase()}`}>{s.status.toLowerCase()}</span></span>
        <span className="td r num" title="Allocator multiplier on risk per trade (Thompson sampling)">{s.status === "ACTIVE" ? `${s.multiplier.toFixed(2)}x` : "shadow"}</span>
        <span className="td r num">{s.live.n || "-"}</span>
        <span className="td r num">{pct(s.live.win_rate)}</span>
        <span className="td r num"><span className={tone(s.live.avg_r)}>{r2(s.live.avg_r)}</span></span>
        <span className="td r num"><span className={tone(s.live.net_pnl)}>{inr(s.live.net_pnl)}</span></span>
        <span className="td"><Verdict s={s.live} /></span>
        <span className="td r num" title="History replay with the same code and Indian costs">{s.replay?.n ? `${s.replay.n} · ${r2(s.replay.avg_r)}` : "-"}</span>
        <span className="td"><Verdict s={s.replay} /></span>
        <span className="td r num"><span className={tone(s.today_pnl)}>{inr(s.today_pnl)}</span></span>
        <span className="td r num">{s.open}{s.pending ? `+${s.pending}` : ""}</span>
      </div>
      {open && (
        <div className="row-detail">
          <div><b>Why it might work:</b> {s.thesis}</div>
          <div className="muted small">Source: {s.source} · {s.kind === "rebalance" ? "monthly rebalance" : "signal-driven"} · fees: Indian {s.segment} schedule{s.allow_short ? " · shorts allowed (intraday)" : " · long only"}</div>
          {s.bucket === "swing" && <div className="small">Verdicts use R <b>above NIFTY</b> over the same days: a long-only book earns the market's drift, which is not skill.</div>}
          <div className="detail-grid">
            <div><div className="muted small">Replay equity (net, ₹)</div><Spark points={eq} width={260} height={46} /></div>
            <div className="small">Replay: {s.replay?.n ?? 0} trades, win {pct(s.replay?.win_rate)}, profit factor {s.replay?.profit_factor?.toFixed(2) ?? "-"}, max DD {inr(s.replay?.max_dd)}, t {s.replay?.t?.toFixed(2) ?? "-"} (hurdle {s.replay?.hurdle_t?.toFixed(2) ?? "-"})</div>
            <div className="small">Live paper: {s.live.n} trades, t {s.live.t?.toFixed(2) ?? "-"} · shadow: {s.shadow_n} trades, {inr(s.shadow_pnl)} · P(edge &gt; 0) {s.p_positive !== undefined && s.p_positive !== null ? s.p_positive.toFixed(2) : "-"}</div>
          </div>
        </div>
      )}
    </>
  );
}

export function StrategiesPanel() {
  const { data, error, refresh } = usePoll(() => api<DeskBoard>("/api/v1/strategies"), 3000, []);
  const [open, setOpen] = useState<string | null>(null);
  const [bucket, setBucket] = useState<"all" | "intraday" | "swing">("all");
  if (!data) return <div className="panel" data-testid="strategies-panel"><Empty title={error ? "Strategy desk unavailable" : "Loading the strategy desk…"} detail={error} /></div>;
  const rows = data.strategies.filter((s) => bucket === "all" || s.bucket === bucket);
  return (
    <div className="panel desk" data-testid="strategies-panel">
      <div className="kpis">
        <div className="kpi"><span className="kpi-label">Paper P&amp;L today</span><span className={`kpi-val num ${tone(data.today_pnl)}`}>{inr(data.today_pnl)}</span></div>
        <div className="kpi"><span className="kpi-label">Open / pending</span><span className="kpi-val num">{data.positions.filter((p) => p.status === "OPEN").length} / {data.positions.filter((p) => p.status !== "OPEN").length}</span></div>
        <div className="kpi"><span className="kpi-label">Paper capital</span><span className="kpi-val num">{inr(data.capital_total)}</span></div>
        <div className="kpi"><span className="kpi-label">Market regime</span><span className="kpi-val">{data.regime.label}</span></div>
        <div className="kpi"><span className="kpi-label">Engine</span><span className="kpi-val">{!data.limits.enabled ? "paused" : data.halted ? "halted (daily loss stop)" : data.session_open ? "scanning" : "market closed"}</span>
          <span className="muted small">{data.last_scan ? `last scan ${fmtClock(data.last_scan, "Asia/Kolkata")}` : "no scan yet"}</span></div>
        <div className="kpi"><span className="kpi-label">History replay</span><span className="kpi-val small">{data.replay_asof ? fmtClock(data.replay_asof, "Asia/Kolkata") : "running…"}</span>
          <span className="muted small">{data.replay_bars ? `${data.replay_bars.daily} daily bars · ${data.replay_bars.intraday_days} intraday days` : ""}</span></div>
      </div>
      <div className="kcards">
        <BucketCard name="Intraday bucket (live paper)" s={data.buckets.intraday} />
        <BucketCard name="Swing bucket (live paper)" s={data.buckets.swing} />
        <div className="kcard honest">
          <div className="kcard-title">How to read this</div>
          <div className="small">"Working" needs at least 20 trades and a t-statistic above the multiple-testing hurdle after Indian fees and slippage. Replay is history with the same code; live paper is the real test. {data.demo ? "DEMO: simulated prices, so results mean nothing." : ""}</div>
        </div>
      </div>
      <PanelHeader title="Strategies">
        <Segmented label="Bucket" value={bucket} onChange={setBucket} options={[{ value: "all", label: "All" }, { value: "intraday", label: "Intraday" }, { value: "swing", label: "Swing" }]} />
      </PanelHeader>
      <div className="table strat-table" role="grid">
        <div className="tr thead"><span className="th">Strategy</span><span className="th">Bucket</span><span className="th">Status</span><span className="th r">Weight</span>
          <span className="th r">Trades</span><span className="th r">Win</span><span className="th r">Avg</span><span className="th r">Net P&amp;L</span><span className="th">Live verdict</span>
          <span className="th r">Replay</span><span className="th">Replay verdict</span><span className="th r">Today</span><span className="th r">Open</span></div>
        {rows.map((s) => <StrategyRow key={s.id} s={s} open={open === s.id} onToggle={() => setOpen(open === s.id ? null : s.id)} />)}
      </div>
      <PanelHeader title={`Positions (${data.positions.length})`} />
      <div className="table pos-table">
        <div className="tr thead"><span className="th">Symbol</span><span className="th">Strategy</span><span className="th">Side</span><span className="th r">Qty</span><span className="th r">Entry</span>
          <span className="th r">Stop</span><span className="th r">Target</span><span className="th r">Last</span><span className="th r">P&amp;L</span><span className="th r">R</span><span className="th">Status</span></div>
        {data.positions.map((p) => (
          <div key={p.id} className={`tr ${p.shadow ? "shadow" : ""}`} role="row" onClick={() => openChart(p.key)} title={p.reason}>
            <span className="td sym-cell"><b>{p.symbol}</b>{p.shadow ? <span className="venue">shadow</span> : null}</span>
            <span className="td">{p.strategy}</span>
            <span className="td"><span className={p.side > 0 ? "up" : "down"}>{p.side > 0 ? "long" : "short"}</span></span>
            <span className="td r num">{p.qty || "-"}</span>
            <span className="td r num">{p.entry_px?.toFixed(2) ?? "at open"}</span>
            <span className="td r num">{p.stop?.toFixed(2) ?? "-"}</span>
            <span className="td r num">{p.target?.toFixed(2) ?? "-"}</span>
            <span className="td r num">{p.last_px?.toFixed(2) ?? "-"}</span>
            <span className="td r num"><span className={tone(p.unrealised)}>{inr(p.unrealised)}</span></span>
            <span className="td r num">{r2(p.r_now)}</span>
            <span className="td">{p.status.toLowerCase().replace("_", " ")}</span>
          </div>
        ))}
        {!data.positions.length && <Empty title="No open paper positions" detail="Intraday strategies scan every completed 5-minute bar; swing strategies decide after the close and buy at the next open." />}
      </div>
      <div className="two-col desk-bottom">
        <div>
          <PanelHeader title="Recent closed trades" />
          <div className="table">
            {data.recent.slice(0, 25).map((t) => (
              <div key={t.id} className={`tr ${t.shadow ? "shadow" : ""}`} title={t.reason}>
                <span className="td"><b>{t.symbol}</b> <span className="muted small">{t.strategy}</span></span>
                <span className="td small muted">{t.exit_reason}</span>
                <span className="td r num"><span className={tone(t.net_pnl)}>{inr(t.net_pnl)}</span></span>
                <span className="td r num">{r2(t.r_mult)}</span>
              </div>
            ))}
            {!data.recent.length && <Empty title="No closed trades yet" />}
          </div>
        </div>
        <div>
          <PanelHeader title="Engine log" />
          <div className="log">
            {data.events.slice(0, 40).map((e, i) => <div key={i} className={`log-row k-${e.kind}`}><span className="muted num">{fmtClock(e.ts, "Asia/Kolkata")}</span> {e.text}</div>)}
            {!data.events.length && <div className="muted small">Waiting for the first scan.</div>}
          </div>
        </div>
      </div>
      <Limits board={data} refresh={refresh} />
      <div className="panel-foot"><span>Paper trading only: simulated fills on live quotes with Indian fees (schedule IN-2026-12-03) and slippage. No order can reach a broker.</span></div>
    </div>
  );
}

/** Compact tile for the home desk. */
export function StrategiesMini() {
  const { data, error } = usePoll(() => api<DeskBoard>("/api/v1/strategies"), 4000, []);
  const top = useMemo(() => (data?.strategies ?? []).slice().sort((a, b) => (b.live.net_pnl ?? -1e18) - (a.live.net_pnl ?? -1e18)).slice(0, 6), [data]);
  if (!data) return <div className="panel" data-testid="strategies-mini"><Empty title={error ? "Strategy desk unavailable" : "Loading…"} detail={error} /></div>;
  return (
    <div className="panel" data-testid="strategies-mini">
      <div className="mini-kpis">
        <span>Today <b className={`num ${tone(data.today_pnl)}`}>{inr(data.today_pnl)}</b></span>
        <span>Intraday <Verdict s={data.buckets.intraday} /></span>
        <span>Swing <Verdict s={data.buckets.swing} /></span>
        <span className="muted small">{data.regime.label}</span>
      </div>
      <div className="table">
        {top.map((s) => (
          <div key={s.id} className="tr" title={s.thesis}>
            <span className="td"><b>{s.name}</b></span>
            <span className="td small muted">{s.bucket}</span>
            <span className="td r num"><span className={tone(s.live.net_pnl)}>{inr(s.live.net_pnl)}</span></span>
            <span className="td"><Verdict s={s.live.n ? s.live : s.replay} /></span>
          </div>
        ))}
      </div>
      <div className="panel-foot"><span>{data.positions.length} paper positions · open the Strategies page for details</span></div>
    </div>
  );
}

export function OpportunitiesPanel() {
  const { data, error } = usePoll(() => api<LabOut>("/api/v1/lab"), 15_000, []);
  const ops = data?.opportunities ?? [];
  return (
    <div className="panel" data-testid="opportunities-panel">
      <PanelHeader title="Set-ups close to a trigger" right={<span className="muted small">latest daily close</span>} />
      <div className="table">
        {ops.map((o, i) => (
          <div key={`${o.key}-${o.setup}-${i}`} className="tr" role="row" onClick={() => openChart(o.key)}>
            <span className="td"><b>{o.symbol}</b></span>
            <span className="td">{o.setup}</span>
            <span className="td small muted">{o.detail}</span>
            <span className="td small">{o.strategy}</span>
          </div>
        ))}
        {!ops.length && <Empty title={error ? "Unavailable" : "No set-ups yet"} detail={error ?? "Computed from daily bars after the first end-of-day run of the strategy engine."} />}
      </div>
      <div className="panel-foot"><span>A watch list, not signals: a strategy acts only when its own rule fires.</span></div>
    </div>
  );
}

