// CIO Desk: the financial-engineering layer over the Master AI paper fund. Thesis and invalidation book, decision
// attribution with counterfactual replay, live signal decay, the overlap allocator (shadow by default), a path-stress
// hedge lab, data-lineage recall, a stop lab, and an executable SVI surface with a package pricer. Research and paper
// only: nothing on this page or behind its API can place an order.
import { useEffect, useMemo, useState } from "react";
import { LineChart, usePoll, hm, dm } from "../deriv";
import { go } from "../ui";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = any;
const API = "/api/v1/cio";
const TABS: [string, string, string][] = [
  ["thesis", "Thesis book", "Open positions: thesis, invalidation rule, market vs residual P&L, exit capacity (#46, #43)"],
  ["attribution", "Decision attribution", "Every decision replayed: what the gates saved or cost (#42)"],
  ["decay", "Signal decay", "Closed trades split into signal, execution and charges, with markouts (#23)"],
  ["allocation", "Overlap allocator", "Same-bet clusters, risk contributions, net beta; shadow verdicts on every proposal (#40)"],
  ["hedge", "Hedge lab", "Futures, puts, spreads and collars replayed on ordered stress paths (#47)"],
  ["recall", "Data recall", "Entry data fingerprints re-checked against every history refresh (#48)"],
  ["stops", "Stop lab", "Candidate stops compared on a stock's own history, after costs (#28)"],
  ["surface", "Surface & pricer", "SVI fitted inside the bid/ask, arbitrage checks, executable package prices (#3)"],
  ["roadmap", "48-idea triage", "Which of the 48 proposed ideas were built, kept as capabilities, deferred or rejected, and why"],
];

const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const inr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `₹${inrFmt.format(v)}`);
const sinr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}₹${inrFmt.format(Math.abs(v))}`);
const f = (v: number | null | undefined, d = 2) => (v == null || !isFinite(v) ? "—" : v.toFixed(d));
const sf = (v: number | null | undefined, d = 2) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);
const p1 = (v: number | null | undefined, d = 0) => (v == null || !isFinite(v) ? "—" : `${(100 * v).toFixed(d)}%`);
const sg = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "up" : v < 0 ? "dn" : "");
const when = (s: number | null | undefined) => (s ? `${dm(s * 1000)} ${hm(s * 1000)}` : "—");

async function setAllocator(mode: string): Promise<Any> {
  const r = await fetch(`/api/v1/tt/master/control`, { method: "POST", headers: { "Content-Type": "application/json", "X-Nexus-Client": "web" },
    body: JSON.stringify({ action: "settings", body: { overlap_allocator: mode } }) });
  return r.ok ? r.json() : { ok: false, error: `HTTP ${r.status}` };
}

function Stat({ label, value, sub, cls }: { label: string; value: React.ReactNode; sub?: React.ReactNode; cls?: string }) {
  return <div className="stat"><span>{label}</span><b className={cls}>{value}</b>{sub != null && <small>{sub}</small>}</div>;
}

function Loading({ what }: { what: string }) {
  return <div className="empty">Loading {what}…</div>;
}

export default function Cio({ tab }: { tab: string }) {
  const [n, setN] = useState(0);
  const { data: st } = usePoll<Any>(`${API}/state?n=${n}`, 10000);
  const t = TABS.some(([id]) => id === tab) ? tab : "thesis";
  const info = TABS.find(([id]) => id === t)!;
  return (
    <>
      <div className="h1">
        <h1>🏛 CIO Desk</h1>
        <span className="tag dn" title="Analytics over the paper fund. Nothing here can reach a broker.">RESEARCH · PAPER</span>
        <span className="sub">
          {st ? <>allocator <b className={st.mode === "enforce" ? "dn" : ""}>{st.mode}</b> · {st.decisions_stored} decisions stored ·
            last replay {when(st.cf_last)} · lineage check {when(st.recall_last)}
            {st.errors?.length ? <> · <span className="dn" title={st.errors.map((e: Any) => `${e.where}: ${e.error}`).join("\n")}>{st.errors.length} errors</span></> : ""}</> : "connecting…"}
        </span>
        <span style={{ flex: 1 }} />
        <button className="chip" onClick={() => go("#/master/fund")} title="The paper fund this desk watches">🧠 Master AI</button>
      </div>
      <div className="seg" style={{ marginBottom: 6 }}>
        {TABS.map(([id, l, tip]) => <button key={id} title={tip} className={t === id ? "on" : ""} onClick={() => go(`#/cio/${id}`)}>{l}</button>)}
      </div>
      <p className="note" style={{ marginTop: 0, marginBottom: 10 }}>{info[2]}</p>
      {t === "thesis" && <Thesis />}
      {t === "attribution" && <Attribution />}
      {t === "decay" && <Decay />}
      {t === "allocation" && <Allocation mode={st?.mode} onChange={() => setN((x) => x + 1)} />}
      {t === "hedge" && <Hedge />}
      {t === "recall" && <Recall />}
      {t === "stops" && <Stops />}
      {t === "surface" && <Surface />}
      {t === "roadmap" && <Roadmap />}
    </>
  );
}

// ------------------------------------------------------------------ thesis book
const STATUS_CLS: Record<string, string> = { INTACT: "up", WATCH: "", BROKEN: "dn", EXPIRED: "dn" };
function Thesis() {
  const { data, err } = usePoll<Any>(`${API}/thesis`, 15000);
  const [open, setOpen] = useState<string | null>(null);
  if (!data) return err ? <div className="empty">Thesis book unavailable ({err}).</div> : <Loading what="the thesis book" />;
  const b = data.book;
  return (
    <>
      <div className="stats">
        <Stat label="Intact / watch" value={`${b.counts.INTACT} / ${b.counts.WATCH}`} sub="live book" />
        <Stat label="Broken / expired" value={`${b.counts.BROKEN} / ${b.counts.EXPIRED}`} cls={b.counts.BROKEN + b.counts.EXPIRED ? "dn" : ""} sub="exit pending or horizon used" />
        <Stat label="P&L explained by NIFTY" value={sinr(b.pnl_market)} cls={sg(b.pnl_market)} sub={`${b.market_share == null ? "—" : p1(b.market_share)} of the move is market (beta x NIFTY since entry)`} />
        <Stat label="Residual P&L (the ideas)" value={sinr(b.pnl_residual)} cls={sg(b.pnl_residual)} sub="what the trades did beyond the market" />
        <Stat label="Exit cost now" value={inr(b.exit_now)} sub={`stressed ${inr(b.exit_stress)}`} />
        <Stat label="Largest stressed exit" value={b.exit_driver ? b.exit_driver.sym : "—"} sub={b.exit_driver ? `${inr(b.exit_driver.cost_stress)} · ${p1(b.exit_driver.share)} of the stressed cost` : ""} />
        <Stat label="Days to exit at 20% ADV" value={f(b.days_to_exit, 2)} sub="slowest position" />
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th title="Status weight x nearness to a stop, target or horizon x share of book risk">Attention</th><th>Status</th><th>Agent</th><th>Symbol</th><th>Book</th>
          <th className="r">Entry → mark</th><th className="r" title="Distance to the stop in R (risk per unit)">To stop</th><th className="r">To target</th><th>Horizon</th>
          <th className="r">Net P&L</th><th className="r" title="Position x beta x NIFTY move since entry">Market</th><th className="r">Residual</th><th>Invalidation rule</th>
          <th className="r" title="Charges + slippage + square-root impact now / under a correlated-selling stress">Exit now / stress</th><th>Data</th></tr></thead>
        <tbody>{data.cards.map((c: Any) => {
          const k = `${c.book}:${c.id}`;
          const sp = c.split ?? {};
          return [
            <tr key={k} onClick={() => setOpen(open === k ? null : k)} style={{ cursor: "pointer" }} title="Click for the thesis and the reasons">
              <td className="num">{f(c.attention, 3)}</td>
              <td><span className={`tag ${STATUS_CLS[c.status]}`}>{c.status}</span></td>
              <td>{c.agent}</td><td><b>{c.sym}</b> <small className="muted">{c.structure}</small></td><td>{c.book}</td>
              <td className="r num">{f(c.entry)} → {f(c.mark)}</td>
              <td className={`r ${c.to_stop_r != null && c.to_stop_r < 0.3 ? "dn" : ""}`}>{c.to_stop_r == null ? "—" : `${f(c.to_stop_r)}R`}</td>
              <td className="r">{c.to_target_r == null ? "—" : `${f(c.to_target_r)}R`}</td>
              <td><small>{c.horizon?.label}</small></td>
              <td className={`r ${sg(c.net)}`}>{sinr(c.net)} <small>{c.r == null ? "" : `${sf(c.r)}R`}</small></td>
              <td className={`r ${sg(sp.market)}`}>{sp.market == null ? <small className="muted" title={sp.why}>n/a</small> : sinr(sp.market)}</td>
              <td className={`r ${sg(sp.residual)}`}>{sp.residual == null ? "" : sinr(sp.residual)}</td>
              <td><small className={c.rule?.state === "broken" ? "dn" : c.rule?.state === "ok" ? "up" : ""}>{c.rule?.state ? `${c.rule.state}: ` : ""}{c.rule?.detail || c.rule?.text}</small></td>
              <td className="r num">{inr(c.exit?.cost_now)} / {inr(c.exit?.cost_stress)}<br /><small>{c.exit?.cost_stress_r == null ? "" : `${f(c.exit.cost_stress_r)}R stressed`}</small></td>
              <td>{c.lineage ? <span className={`tag ${c.lineage.status === "OK" ? "up" : c.lineage.status === "NONE" ? "" : "dn"}`} title={c.lineage.summary || (c.lineage.flags || []).join("; ")}>{c.lineage.status}</span> : <small className="muted" title="Opened before the desk recorded entry data">—</small>}</td>
            </tr>,
            open === k && <tr key={`${k}-d`}><td colSpan={15}>
              <div className="note"><b className="strong">Thesis.</b> {c.thesis || "—"}</div>
              {c.reasons?.length ? <div className="note"><b className="strong">Why {c.status}.</b> {c.reasons.join(" · ")}</div> : null}
              <div className="note"><b className="strong">Rule.</b> {c.rule?.text}. <b className="strong">Regime</b> at entry VIX {f(c.regime?.entry_vix)}, now {c.regime?.now ?? "—"} (VIX {f(c.regime?.now_vix)}).
                {sp.beta != null ? <> <b className="strong">Split</b>: beta {f(sp.beta)}, NIFTY {sf(100 * (sp.nifty_ret ?? 0))}% since entry ({c.nifty_entry_src}).</> : null}</div>
              <div className="note"><b className="strong">Exit legs.</b> {(c.exit?.legs ?? []).map((e: Any, i: number) => <span key={i}>{e.sym}: now {inr(e.cost_now)}, stress {inr(e.cost_stress)}{e.days != null ? `, ${f(e.days, 2)} days at 20% ADV` : ""}{e.note ? ` (${e.note})` : ""}. </span>)}</div>
            </td></tr>,
          ];
        })}</tbody></table>
        {!data.cards.length && <div className="empty">No open positions in the paper fund.</div>}</div>
      <p className="note">{data.note} {b.stress_note}.</p>
    </>
  );
}

// ------------------------------------------------------------------ decision attribution
const VERDICT_CLS = (v: string | undefined) => (v?.startsWith("saved") ? "up" : v?.startsWith("cost") ? "dn" : "");
function Attribution() {
  const [days, setDays] = useState(30);
  const { data, err } = usePoll<Any>(`${API}/attribution?days=${days}`, 60000);
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{[7, 30, 90].map((d) => <button key={d} className={days === d ? "on" : ""} onClick={() => setDays(d)}>{d} days</button>)}</div>
        {data && <span className="sub">{data.decisions} decisions → {data.opportunities} opportunities since {when(data.first_ts)}</span>}
      </div>
      {!data ? (err ? <div className="empty">Attribution unavailable ({err}).</div> : <Loading what="the decision record" />) : <>
        <div className="stats">
          {Object.entries(data.by_outcome ?? {}).sort((a: Any, b: Any) => b[1] - a[1]).slice(0, 8).map(([k, v]: Any) =>
            <Stat key={k} label={k} value={v} sub={`${data.decisions_by_cat?.[k] ?? v} decisions`} />)}
        </div>
        <div className="card">
          <h3>By deciding gate <small>replayed R of the ideas each gate stopped, net of charges · base entry (best / worst in brackets)</small></h3>
          <table className="mt"><thead><tr><th>Gate</th><th className="r">Final</th><th className="r">Sessions</th><th className="r">Mean R</th><th className="r">Best / worst</th>
            <th className="r" title="Clustered by day">t</th><th className="r">Win rate</th><th className="r">Running</th><th className="r" title="Option / multi-leg ideas: no price history to replay">N/A</th><th>Verdict</th></tr></thead>
            <tbody>{(data.by_gate ?? []).map((g: Any) => (
              <tr key={g.cat}><td><b>{g.cat}</b></td><td className="r">{g.n}</td><td className="r">{g.sessions}</td><td className={`r ${sg(g.mean_r)}`}>{sf(g.mean_r, 3)}</td>
                <td className="r"><small>{sf(g.mean_best)} / {sf(g.mean_worst)}</small></td><td className="r">{f(g.t)}</td><td className="r">{p1(g.win_rate)}</td>
                <td className="r">{g.running}</td><td className="r">{g.na}</td><td><span className={`tag ${VERDICT_CLS(g.verdict)}`}>{g.verdict}</span></td></tr>))}</tbody></table>
          {!data.by_gate?.length && <div className="empty">Nothing replayed yet. Decisions are replayed after the session closes (15:40 IST) once their bars exist.</div>}
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>By agent <small>ideas the fund did NOT take</small></h3>
          <table className="mt"><thead><tr><th>Agent</th><th className="r">Replayed</th><th className="r">Sessions</th><th className="r">Mean R</th><th className="r">t</th><th className="r">Win rate</th><th>Verdict</th></tr></thead>
            <tbody>{(data.by_agent ?? []).map((a: Any) => (
              <tr key={a.agent}><td>{a.agent}</td><td className="r">{a.n}</td><td className="r">{a.sessions}</td><td className={`r ${sg(a.mean_r)}`}>{sf(a.mean_r, 3)}</td><td className="r">{f(a.t)}</td>
                <td className="r">{p1(a.win_rate)}</td><td><span className={`tag ${VERDICT_CLS(a.verdict)}`}>{a.verdict}</span></td></tr>))}</tbody></table>
          <p className="note">Calibration: {data.calibration?.n ? <>replay vs the real trade on {data.calibration.n} taken ideas: mean difference {sf(data.calibration.mean_diff_r, 3)}R, mean absolute {f(data.calibration.mean_abs_r ?? data.calibration.mae_r, 3)}R{data.calibration.corr != null ? `, correlation ${f(data.calibration.corr)}` : ""}.</> : "no taken idea has both a replay and a closed trade yet."}</p>
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Recent opportunities</h3>
          <table className="mt"><thead><tr><th>Time</th><th>Agent</th><th>Symbol</th><th>Book</th><th>Outcome</th><th className="r" title="Same idea re-proposed that day">Repeats</th>
            <th className="r">Net E[R]</th><th className="r">Replayed R</th><th>Exit</th><th>Allocator</th><th>Why</th></tr></thead>
            <tbody>{(data.recent ?? []).map((o: Any, i: number) => (
              <tr key={i}><td className="num">{when(o.ts)}</td><td>{o.agent}</td><td>{o.sym} <small className="muted">{o.structure}</small></td><td>{o.book}</td>
                <td><span className={`tag ${o.outcome === "filled" ? "up" : ""}`}>{o.outcome}</span></td><td className="r">{o.repeats}</td><td className={`r ${sg(o.edge_net)}`}>{sf(o.edge_net, 3)}</td>
                <td className={`r ${sg(o.r)}`}>{o.cf_state === "final" ? sf(o.r) : <small className="muted" title={o.cf_why}>{o.cf_state ?? "pending"}</small>}</td>
                <td><small>{o.exit ?? ""}</small></td><td><small>{o.alloc ?? ""}</small></td><td><small>{o.why}</small></td></tr>))}</tbody></table>
        </div>
        <p className="note">{data.method}</p>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ signal decay
function Decay() {
  const [days, setDays] = useState(60);
  const { data, err } = usePoll<Any>(`${API}/decay?days=${days}`, 120000);
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{[30, 60, 180].map((d) => <button key={d} className={days === d ? "on" : ""} onClick={() => setDays(d)}>{d} days</button>)}</div>
        {data && <span className="sub">{data.trades} closed trades decomposed{data.skipped ? ` · ${data.skipped} without a defined risk skipped` : ""}</span>}
      </div>
      {!data ? (err ? <div className="empty">Decay view unavailable ({err}).</div> : <Loading what="closed trades" />) : <>
        <div className="stats">
          <Stat label="Signal R" value={sf(data.total?.signal_r, 3)} cls={sg(data.total?.signal_r)} sub="P&L at the decision prices" />
          <Stat label="Execution R" value={sf(data.total?.exec_r, 3)} cls={sg(data.total?.exec_r)} sub="fills vs decision prices" />
          <Stat label="Charges R" value={sf(data.total?.charges_r, 3)} cls="dn" sub="contract notes" />
          <Stat label="Net R" value={sf(data.total?.net_r, 3)} cls={sg(data.total?.net_r)} sub="mean per trade" />
        </div>
        <div className="card"><table className="mt">
          <thead><tr><th>Agent</th><th>Book</th><th className="r">Trades</th><th className="r">Sessions</th><th className="r">Signal</th><th className="r">Execution</th><th className="r">Charges</th>
            <th className="r">Net R</th><th className="r">t</th><th className="r" title="The CIO's expected net R at entry">Forecast</th><th className="r" title="Net minus forecast">Bias</th>
            <th className="r" title="Backtest lab expectancy">Lab R</th><th className="r">Live − lab</th>{(data.horizons ?? []).map((h: string) => <th key={h} className="r" title={`Markout ${h} after the entry fill, bp`}>{h}</th>)}</tr></thead>
          <tbody>{(data.agents ?? []).map((a: Any) => (
            <tr key={`${a.agent}:${a.book}`}><td>{a.agent}</td><td>{a.book}</td><td className="r">{a.n}</td><td className="r">{a.sessions}</td>
              <td className={`r ${sg(a.signal_r)}`}>{sf(a.signal_r, 3)}</td><td className={`r ${sg(a.exec_r)}`}>{sf(a.exec_r, 3)}</td><td className="r dn">{sf(a.charges_r, 3)}</td>
              <td className={`r ${sg(a.net_r)}`}><b>{sf(a.net_r, 3)}</b></td><td className="r">{f(a.t)}</td><td className="r">{sf(a.forecast_r, 3)}</td><td className={`r ${sg(a.forecast_bias)}`}>{sf(a.forecast_bias, 3)}</td>
              <td className="r">{sf(a.lab_r, 3)}</td><td className={`r ${sg(a.lab_gap)}`}>{sf(a.lab_gap, 3)}</td>
              {(data.horizons ?? []).map((h: string) => <td key={h} className={`r ${sg(a.markouts?.[h]?.bps)}`} title={`${a.markouts?.[h]?.n ?? 0} trades`}>{f(a.markouts?.[h]?.bps, 1)}</td>)}</tr>))}</tbody></table>
          {!data.agents?.length && <div className="empty">No closed trades in this window.</div>}</div>
        <p className="note">{data.method}</p>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ overlap allocator
function Allocation({ mode, onChange }: { mode?: string; onChange: () => void }) {
  const [n, setN] = useState(0);
  const { data, err } = usePoll<Any>(`${API}/allocation?n=${n}`, 30000);
  const [msg, setMsg] = useState("");
  const pick = async (m: string) => {
    if (m === "enforce" && !window.confirm("Enforce the overlap allocator? Its vetoes and trims will then change LIVE paper trades. Shadow mode only records them.")) return;
    const r = await setAllocator(m);
    setMsg(r.ok ? `Allocator set to ${m}.` : `Failed: ${r.error}`);
    onChange();
    setN((x) => x + 1);
  };
  const r = data?.risk;
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{["off", "shadow", "enforce"].map((m) => <button key={m} className={mode === m ? "on" : ""} onClick={() => pick(m)}
          title={m === "shadow" ? "Record a verdict on every proposal, change nothing (default)" : m === "enforce" ? "Vetoes and trims apply to the live paper book" : "No verdicts"}>{m}</button>)}</div>
        <span className="sub">{msg || "Shadow records the verdict with each decision so it can be scored before it is trusted."}</span>
      </div>
      {!data ? (err ? <div className="empty">Allocation unavailable ({err}).</div> : <Loading what="the book's risk" />) : <>
        <div className="stats">
          <Stat label="Book volatility" value={inr(r?.sigma)} sub="₹ a day, 1 sd (Ledoit-Wolf covariance)" />
          <Stat label="Effective bets" value={f(r?.eff_bets, 1)} sub={`${r?.rows?.length ?? 0} underlyings`} />
          <Stat label="Net beta" value={sinr(r?.beta_inr)} cls={sg(r?.beta_inr)} sub={`₹ of NIFTY exposure · ${p1((r?.beta_inr ?? 0) / (data.nav || 1))} of NAV`} />
          <Stat label="History" value={`${r?.n_days ?? 0} days`} sub={`shrinkage ${f(r?.shrink, 2)}`} />
        </div>
        <div className="card">
          <h3>Risk contributions <small>Euler: they sum to the book volatility</small></h3>
          <table className="mt"><thead><tr><th>Underlying</th><th className="r">Delta ₹</th><th className="r">Risk ₹/day</th><th className="r">Share</th><th className="r">Beta</th><th className="r">Daily vol</th></tr></thead>
            <tbody>{(r?.rows ?? []).map((x: Any) => (
              <tr key={x.und}><td>{x.label}</td><td className={`r ${sg(x.inr)}`}>{sinr(x.inr)}</td><td className="r">{inr(x.rc_inr)}</td><td className="r"><b>{p1(x.share, 1)}</b></td>
                <td className="r">{f(x.beta)}</td><td className="r">{p1(x.vol_d, 2)}</td></tr>))}</tbody></table>
          {!r?.rows?.length && <div className="empty">No directional positions with enough history.</div>}
          {data.dropped?.length ? <p className="note">Not enough aligned history: {data.dropped.join(", ")}.</p> : null}
          <Locked data={data} />
          {r?.clusters?.length ? <p className="note"><b className="strong">Same-bet clusters</b> (P&L correlation ≥ {data.limits.rho_same}): {r.clusters.map((c: Any) => `${c.members.join(" + ")} (${p1(c.share)} of risk)`).join(" · ")}</p> : null}
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Shadow scorecard <small>did the verdicts point the right way?</small></h3>
          <table className="mt"><thead><tr><th>Verdict</th><th className="r">Taken & closed</th><th className="r">Mean R</th><th className="r">t</th><th className="r">Still open</th><th className="r">Not taken, replayed</th><th className="r">Mean R</th><th className="r">t</th></tr></thead>
            <tbody>{(data.scorecard ?? []).map((s: Any) => (
              <tr key={s.action}><td><b>{s.action}</b></td><td className="r">{s.taken_n}</td><td className={`r ${sg(s.taken_mean_r)}`}>{sf(s.taken_mean_r, 3)}</td><td className="r">{f(s.taken_t)}</td>
                <td className="r">{s.open}</td><td className="r">{s.replayed_n}</td><td className={`r ${sg(s.replayed_mean_r)}`}>{sf(s.replayed_mean_r, 3)}</td><td className="r">{f(s.replayed_t)}</td></tr>))}</tbody></table>
          {!data.scorecard?.length && <div className="empty">No verdicts recorded yet: they start with the next sized proposal.</div>}
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Recent verdicts</h3>
          <table className="mt"><thead><tr><th>Time</th><th>Agent</th><th>Symbol</th><th>Book</th><th>Verdict</th><th className="r">ρ with book</th><th className="r">Δσ ₹</th><th className="r">Share after</th><th>Decision</th><th>Why</th></tr></thead>
            <tbody>{(data.recent ?? []).map((v: Any, i: number) => (
              <tr key={i}><td className="num">{when(v.ts)}</td><td>{v.agent}</td><td>{v.sym}</td><td>{v.book}</td>
                <td><span className={`tag ${v.action === "veto" ? "dn" : v.action === "add" ? "up" : ""}`}>{v.action}{v.enforced ? " · enforced" : ""}</span></td>
                <td className="r">{sf(v.rho)}</td><td className="r">{sinr(v.d_sigma)}</td><td className="r">{p1(v.share_after)}</td><td><small>{v.status}</small></td><td><small>{v.why}</small></td></tr>))}</tbody></table>
        </div>
        <p className="note">{data.note} Limits: cluster ≤ {p1(data.limits.cluster_max)} of book risk, |net beta| ≤ {p1(data.limits.beta_max)} of NAV, one idea ≤ {p1(data.limits.share_trim)} (trimmed to ~{p1(data.limits.share_target)}). Share rules need 4+ names.</p>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ hedge lab
function Hedge() {
  const { data, err } = usePoll<Any>(`${API}/hedge`, 60000);
  if (!data) return err ? <div className="empty">Hedge lab unavailable ({err}).</div> : <Loading what="the hedge lab" />;
  if (data.empty) return <><div className="empty">{data.note}</div><NoSpot data={data} /><Locked data={data} /></>;
  const scen: Any[] = data.scenarios ?? [];
  return (
    <>
      <div className="stats">
        <Stat label="Beta-weighted delta" value={sinr(data.beta_delta)} cls={sg(data.beta_delta)} sub="₹ of NIFTY-equivalent exposure" />
        <Stat label="NIFTY" value={f(data.nifty?.spot, 1)} sub={`lot ${data.nifty?.lot ?? "—"} · futures ${f(data.nifty_fut?.price, 1)}`} />
        <Stat label="India VIX" value={f(data.vix)} sub={`options expiry ${data.expiry ?? "—"}`} />
        <Stat label="Chain age" value={data.chain_age_s == null ? "—" : `${Math.round(data.chain_age_s)} s`} sub="option quotes are snapshots" />
      </div>
      <div className="card" style={{ overflowX: "auto" }}>
        <h3>Hedges on stress paths <small>net P&L of book + hedge at the end of each path, after charges and the exit spread</small></h3>
        <table className="mt"><thead><tr><th>Hedge</th><th className="r">Premium</th><th className="r">Charges</th><th className="r">Margin</th><th className="r">Theta/day</th>
          {scen.map((s) => <th key={s.id} className="r" title={s.label}>{s.label.split(":")[0]}</th>)}<th className="r" title="Worst net point along any path">Worst</th>
          <th className="r" title="What the hedge itself costs in the rally path">Rally cost</th><th className="r" title="Margin plus the deepest cash drawdown (variation margin, premium)">Cash need</th></tr></thead>
          <tbody>{(data.hedges ?? []).map((h: Any) => (
            <tr key={h.id}><td><b>{h.label}</b>{h.notes?.length ? <><br /><small className="muted">{h.notes.join("; ")}</small></> : null}</td>
              {h.unavailable ? <td colSpan={4 + scen.length + 3}><small className="muted">unavailable: a leg has no usable quote</small></td> : <>
                <td className="r">{inr(h.upfront?.premium)}</td><td className="r">{inr(h.upfront?.charges)}</td><td className="r">{inr(h.upfront?.margin)}</td><td className={`r ${sg(h.theta_day)}`}>{sinr(h.theta_day)}</td>
                {scen.map((s) => { const v = h.scen?.[s.id]; return <td key={s.id} className={`r ${sg(v?.net)}`} title={v ? `book ${sinr(v.book)} · hedge ${sinr(v.hedge)} · lowest cash ${sinr(v.cash_min)}` : ""}>{sinr(v?.net)}</td>; })}
                <td className={`r ${sg(h.worst)}`}><b>{sinr(h.worst)}</b></td><td className={`r ${sg(h.rally_cost)}`}>{sinr(h.rally_cost)}</td><td className="r">{inr(h.cash_need)}</td></>}
            </tr>))}</tbody></table>
      </div>
      {data.basis?.length ? <div className="card" style={{ marginTop: 10 }}>
        <h3>Basis risk <small>minimum-variance hedge of the stock book's own returns</small></h3>
        <table className="mt"><thead><tr><th>Index</th><th className="r">Hedge ratio</th><th className="r">Variance removed</th><th className="r">Days</th><th className="r">Residual ₹/day (1 sd)</th></tr></thead>
          <tbody>{data.basis.map((b: Any) => <tr key={b.index}><td>{b.index}</td><td className="r">{f(b.h, 3)}</td><td className="r">{p1(b.effectiveness)}</td><td className="r">{b.n}</td><td className="r">{inr(b.resid_inr_day)}</td></tr>)}</tbody></table>
      </div> : null}
      <NoSpot data={data} />
      <Locked data={data} />
      <p className="note">{(data.assumptions ?? []).join(" ")} A comparison, not advice: the fund's own hedger stays the index-futures beta band.</p>
    </>
  );
}

function Locked({ data }: { data: Any }) {
  const l: Any[] = data?.locked ?? [];
  if (!l.length) return null;
  return <p className="note"><b className="strong">Left out: locked arbitrage</b> {l.map((x) => `${x.sym} ${x.structure}`).join(" · ")}. {data.locked_note}</p>;
}

function NoSpot({ data }: { data: Any }) {
  const l: string[] = data?.no_spot ?? [];
  if (!l.length) return null;
  return <p className="note dn"><b className="strong">Left out: no live spot price yet</b> {l.join(" · ")}. The book delta and the paths above leave these positions out until their prices load (seconds after a restart).</p>;
}

// ------------------------------------------------------------------ data recall
function Recall() {
  const { data, err } = usePoll<Any>(`${API}/recall`, 30000);
  if (!data) return err ? <div className="empty">Recall view unavailable ({err}).</div> : <Loading what="entry lineage" />;
  const rows = [...(data.rows ?? [])].sort((a: Any, b: Any) => Number(b.open) - Number(a.open) || b.ts - a.ts);
  return (
    <>
      <div className="stats">
        {["OK", "CORRECTED", "ADJUSTED", "MISSING", "NONE"].map((s) => <Stat key={s} label={s} value={data.counts?.[s] ?? 0} cls={s === "OK" ? "up" : s === "NONE" ? "" : (data.counts?.[s] ? "dn" : "")}
          sub={s === "NONE" ? "no daily history at entry" : s === "OK" ? "inputs unchanged" : "re-check the thesis"} />)}
        <Stat label="History store" value={data.history?.asof?.daily ?? "—"} sub={`last check ${when(data.last_check)}`} />
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>Trade</th><th>Symbol</th><th>Agent</th><th>Book</th><th>Opened</th><th>Fingerprint</th><th>Last bar used</th><th>Status</th><th>Summary / flags</th><th>Checked</th></tr></thead>
        <tbody>{rows.map((r: Any) => (
          <tr key={`${r.book}:${r.trade_id}`}><td>#{r.trade_id}{r.open ? "" : <small className="muted"> closed</small>}</td><td>{r.sym}</td><td>{r.agent}</td><td>{r.book}</td><td className="num">{when(r.ts)}</td>
            <td className="num"><small>{r.fp ?? "—"}</small></td><td className="num">{r.last_bar ?? "—"}</td>
            <td><span className={`tag ${r.status === "OK" ? "up" : r.status === "NONE" ? "" : "dn"}`}>{r.status}</span></td>
            <td><small>{r.summary ?? ""}{r.flags?.length ? ` ${r.flags.join("; ")}` : ""}</small></td><td className="num">{when(r.checked_ts)}</td></tr>))}</tbody></table>
        {!rows.length && <div className="empty">No entries recorded yet: every new fill is fingerprinted from now on.</div>}</div>
      {data.events?.length ? <div className="card" style={{ marginTop: 10 }}><h3>Recall events</h3>
        {data.events.map((e: Any) => <div key={e.id} className="note"><b className="dn">{e.kind}</b> {when(e.ts)} · {e.sym} trade #{e.trade_id} ({e.book}): {e.text}</div>)}</div> : null}
      <p className="note">{data.method}</p>
    </>
  );
}

// ------------------------------------------------------------------ stop lab
function Stops() {
  const [sym, setSym] = useState("RELIANCE");
  const [side, setSide] = useState(1);
  const [rm, setRm] = useState(2);
  const [hold, setHold] = useState(20);
  const [budget, setBudget] = useState(10000);
  const [cond, setCond] = useState("all");
  const [res, setRes] = useState<Any>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      const q = new URLSearchParams({ sym, side: String(side), r_mult: String(rm), hold: String(hold), budget: String(budget), condition: cond });
      const r = await fetch(`${API}/stops?${q}`);
      setRes(r.ok ? await r.json() : { error: `HTTP ${r.status}` });
    } finally { setBusy(false); }
  };
  useEffect(() => { run(); /* first load */ }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <div className="card">
        <div className="row" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <label>Symbol <input value={sym} onChange={(e) => setSym(e.target.value.toUpperCase())} onKeyDown={(e) => e.key === "Enter" && run()} style={{ width: 120 }} /></label>
          <div className="seg"><button className={side > 0 ? "on" : ""} onClick={() => setSide(1)}>long</button><button className={side < 0 ? "on" : ""} onClick={() => setSide(-1)}>short</button></div>
          <label title="Target = this many times the stop distance">Target R <input type="number" step={0.5} min={0.5} max={6} value={rm} onChange={(e) => setRm(+e.target.value)} style={{ width: 60 }} /></label>
          <label title="Time exit after this many sessions">Hold <input type="number" min={2} max={120} value={hold} onChange={(e) => setHold(+e.target.value)} style={{ width: 60 }} /></label>
          <label title="Rupees at risk per trade (sets the share count, so charges are realistic)">Risk ₹ <input type="number" min={100} step={1000} value={budget} onChange={(e) => setBudget(+e.target.value)} style={{ width: 90 }} /></label>
          <div className="seg"><button className={cond === "all" ? "on" : ""} onClick={() => setCond("all")} title="Every past session">all sessions</button>
            <button className={cond === "trend" ? "on" : ""} onClick={() => setCond("trend")} title="Only sessions in today's trend state (close vs 50-day vs 200-day)">today's trend state</button></div>
          <button className="chip on" onClick={run} disabled={busy}>{busy ? "Running…" : "Run"}</button>
        </div>
      </div>
      {res?.error && <div className="empty">{res.error}</div>}
      {res && !res.error && <>
        <div className="stats" style={{ marginTop: 10 }}>
          <Stat label={res.sym} value={f(res.close)} sub={`ATR(14) ${f(res.atr)} · ${res.sessions} sessions ${res.first_day} → ${res.last_day}`} />
          <Stat label="Trend state today" value={res.state_today} />
          <Stat label="Best by the rule" value={res.best ?? "none qualifies"} sub={res.best_rule} />
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Today's levels <small>for {inr(res.budget)} at risk</small></h3>
          <table className="mt"><thead><tr><th>Stop</th><th className="r">Level</th><th className="r">Distance</th><th className="r">In ATR</th><th className="r">Shares</th><th className="r">Notional</th><th className="r">Target</th></tr></thead>
            <tbody>{res.today.map((t: Any) => <tr key={t.name}><td>{t.name}</td><td className="r">{f(t.stop)}</td><td className="r">{t.dist_pct == null ? "—" : `${f(t.dist_pct)}%`}</td>
              <td className="r">{f(t.dist_atr)}</td><td className="r">{t.qty ?? "—"}</td><td className="r">{inr(t.notional)}</td><td className="r">{f(t.target)}</td></tr>)}</tbody></table>
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Base rates <small>entries at every qualifying close, stop / {res.r_mult}R target / {res.hold}-session time exit, after slippage and charges</small></h3>
          <table className="mt"><thead><tr><th>Stop</th><th className="r">Samples</th><th className="r" title="n / hold: windows overlap">Effective n</th><th className="r">Mean R</th><th className="r">95% CI</th>
            <th className="r">Target</th><th className="r">Stop</th><th className="r">Time</th><th className="r" title="Share of stop exits that gapped through the level">Gap rate</th><th className="r">Extra R in gaps</th>
            <th className="r">5% tail R</th><th className="r">Avg bars</th><th className="r">₹ / trade</th></tr></thead>
            <tbody>{res.rows.map((r: Any) => r.n_eff == null ? <tr key={r.name}><td>{r.name}</td><td className="r">{r.n}</td><td colSpan={11}><small className="muted">{r.note}</small></td></tr> : (
              <tr key={r.name} className={r.name === res.best ? "sel" : ""}><td>{r.name === res.best ? <b>{r.name}</b> : r.name}</td><td className="r">{r.n}</td><td className="r">{f(r.n_eff, 1)}</td>
                <td className={`r ${sg(r.mean_r)}`}><b>{sf(r.mean_r, 3)}</b></td><td className="r"><small>{sf(r.ci?.[0])} … {sf(r.ci?.[1])}</small></td>
                <td className="r">{p1(r.p_target)}</td><td className="r">{p1(r.p_stop)}</td><td className="r">{p1(r.p_time)}</td><td className="r">{p1(r.gap_rate)}</td><td className="r">{f(r.gap_extra_r)}</td>
                <td className="r dn">{f(r.tail5_r)}</td><td className="r">{f(r.avg_bars, 1)}</td><td className={`r ${sg(r.inr_per_trade)}`}>{sinr(r.inr_per_trade)}</td></tr>))}</tbody></table>
        </div>
        <p className="note">{res.note} Source: {res.source}. The confirmed swing low is used only from the session it became knowable (three sessions after the low).</p>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ surface and pricer
type Leg = { right: "CE" | "PE"; strike: number; side: "buy" | "sell"; lots: number };
function Surface() {
  const [sym, setSym] = useState("NIFTY");
  const [exp, setExp] = useState<string>("");
  const [q, setQ] = useState("NIFTY");
  const { data, err } = usePoll<Any>(`${API}/surface?sym=${encodeURIComponent(q)}${exp ? `&exp=${exp}` : ""}`, 30000);
  const sl = data?.slice;
  const pts: Any[] = sl?.points ?? [];
  const strikes = useMemo(() => pts.map((p) => p.strike as number), [pts]);
  const [legs, setLegs] = useState<Leg[]>([]);
  const [priced, setPriced] = useState<Any>(null);
  useEffect(() => {
    if (!legs.length && sl?.F && strikes.length) {
      const atm = strikes.reduce((a, b) => (Math.abs(b - sl.F) < Math.abs(a - sl.F) ? b : a), strikes[0]);
      const lower = strikes.filter((k) => k < atm * 0.98).slice(-1)[0] ?? atm;
      setLegs([{ right: "PE", strike: atm, side: "buy", lots: 1 }, { right: "PE", strike: lower, side: "sell", lots: 1 }]);
    }
  }, [sl?.F, strikes.length]);   // eslint-disable-line react-hooks/exhaustive-deps
  const price = async () => {
    const enc = legs.map((l) => `${l.right}:${l.strike}:${l.side}:${l.lots}`).join(",");
    const r = await fetch(`${API}/price?sym=${encodeURIComponent(q)}&exp=${data?.exp ?? ""}&legs=${encodeURIComponent(enc)}`);
    setPriced(r.ok ? await r.json() : { error: `HTTP ${r.status}` });
  };
  const series = sl?.points ? [
    { pts: pts.filter((p) => p.iv_bid != null).map((p) => [p.strike, 100 * p.iv_bid] as [number, number]), color: "#94a3b8", label: "bid IV", fmt: (v: number) => `${v.toFixed(1)}%` },
    { pts: pts.map((p) => [p.strike, 100 * p.iv_ask] as [number, number]), color: "#cbd5e1", label: "ask IV", fmt: (v: number) => `${v.toFixed(1)}%` },
    { pts: pts.map((p) => [p.strike, 100 * p.iv_mid] as [number, number]), color: "#60a5fa", label: "mid IV", fmt: (v: number) => `${v.toFixed(1)}%` },
    { pts: pts.map((p) => [p.strike, 100 * p.iv_fit] as [number, number]), color: "#f59e0b", label: "SVI fit", fmt: (v: number) => `${v.toFixed(1)}%` },
  ] : [];
  return (
    <>
      <div className="card">
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <label>Underlying <input value={sym} onChange={(e) => setSym(e.target.value.toUpperCase())} onKeyDown={(e) => { if (e.key === "Enter") { setExp(""); setLegs([]); setQ(sym); } }} style={{ width: 120 }} /></label>
          <button className="chip" onClick={() => { setExp(""); setLegs([]); setPriced(null); setQ(sym); }}>Load</button>
          {data?.expiries?.length ? <label>Expiry <select value={data.exp} onChange={(e) => { setExp(e.target.value); setLegs([]); setPriced(null); }}>
            {data.expiries.map((e: string) => <option key={e} value={e}>{e}</option>)}</select></label> : null}
          {data && !data.error && <span className="sub">spot {f(data.spot, 1)} · lot {data.lot} · chain {data.age_s == null ? "—" : `${Math.round(data.age_s)} s old`}</span>}
        </div>
      </div>
      {!data ? (err ? <div className="empty">Surface unavailable ({err}).</div> : <Loading what="the option chain" />) : data.error ? <div className="empty">{data.error}</div> : <>
        <div className="stats" style={{ marginTop: 10 }}>
          <Stat label="Forward" value={f(sl.F, 1)} sub={sl.fsrc} />
          <Stat label="ATM IV (SVI)" value={sl.atm_iv == null ? "—" : `${(100 * sl.atm_iv).toFixed(2)}%`} sub={`${sl.points?.length ?? 0} OTM strikes with two-sided quotes`} />
          <Stat label="Inside bid/ask" value={p1(sl.inside_share)} sub={`weighted RMSE ${f(sl.rmse_vol_pts, 3)} vol pts`} />
          <Stat label="Butterfly" value={sl.butterfly_ok ? "no arbitrage" : "ARBITRAGE"} cls={sl.butterfly_ok ? "up" : "dn"} sub={sl.butterfly_ok ? "Gatheral g(k) ≥ 0" : `g(k) < 0 near k = ${(sl.butterfly_k ?? []).slice(0, 3).join(", ")}`} />
          <Stat label="Calendar" value={(data.calendar ?? []).every((c: Any) => c.ok) ? "ok" : "violation"} cls={(data.calendar ?? []).every((c: Any) => c.ok) ? "up" : "dn"} sub={`${data.calendar?.length ?? 0} expiry pairs checked`} />
        </div>
        {sl.error ? <div className="empty">{sl.error}</div> : <div className="card" style={{ marginTop: 10 }}>
          <h3>Smile {data.exp} <small>SVI a {f(sl.params?.a, 5)} · b {f(sl.params?.b, 4)} · ρ {f(sl.params?.rho, 3)} · m {f(sl.params?.m, 4)} · σ {f(sl.params?.s, 4)}</small></h3>
          <LineChart series={series} h={280} xfmt={(x) => x.toFixed(0)} />
        </div>}
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Term structure <small>cached expiries</small></h3>
          <table className="mt"><thead><tr><th>Expiry</th><th className="r">Days</th><th className="r">ATM IV</th><th className="r">Inside</th><th>Butterfly</th><th>Note</th></tr></thead>
            <tbody>{(data.term ?? []).map((t: Any) => <tr key={t.exp}><td>{t.exp}</td><td className="r">{f(t.T_days, 1)}</td><td className="r">{t.atm_iv == null ? "—" : `${(100 * t.atm_iv).toFixed(2)}%`}</td>
              <td className="r">{p1(t.inside_share)}</td><td>{t.error ? "—" : t.butterfly_ok ? "ok" : <b className="dn">arbitrage</b>}</td><td><small>{t.error ?? ""}</small></td></tr>)}</tbody></table>
          {(data.calendar ?? []).filter((c: Any) => !c.ok).map((c: Any) => <p key={`${c.near}-${c.far}`} className="note dn">Calendar: total variance falls from {c.near} to {c.far} near k = {c.bad_k.slice(0, 4).join(", ")}.</p>)}
        </div>
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Package pricer <small>buy at the ask, sell at the bid, at the displayed size; SVI value as the fair reference</small></h3>
          {legs.map((l, i) => (
            <div key={i} style={{ display: "flex", gap: 6, alignItems: "center", marginBottom: 4 }}>
              <div className="seg">{(["buy", "sell"] as const).map((s) => <button key={s} className={l.side === s ? "on" : ""} onClick={() => setLegs(legs.map((x, j) => (j === i ? { ...x, side: s } : x)))}>{s}</button>)}</div>
              <input type="number" min={1} max={500} value={l.lots} onChange={(e) => setLegs(legs.map((x, j) => (j === i ? { ...x, lots: Math.max(1, +e.target.value) } : x)))} style={{ width: 56 }} /> lots
              <select value={l.strike} onChange={(e) => setLegs(legs.map((x, j) => (j === i ? { ...x, strike: +e.target.value } : x)))}>
                {(strikes.includes(l.strike) ? strikes : [l.strike, ...strikes]).map((k) => <option key={k} value={k}>{k}</option>)}</select>
              <div className="seg">{(["CE", "PE"] as const).map((r) => <button key={r} className={l.right === r ? "on" : ""} onClick={() => setLegs(legs.map((x, j) => (j === i ? { ...x, right: r } : x)))}>{r}</button>)}</div>
              <button className="chip" onClick={() => setLegs(legs.filter((_, j) => j !== i))}>✕</button>
            </div>))}
          <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
            <button className="chip" disabled={legs.length >= 8 || !strikes.length} onClick={() => setLegs([...legs, { right: "CE", strike: strikes[Math.floor(strikes.length / 2)] ?? 0, side: "buy", lots: 1 }])}>+ leg</button>
            <button className="chip on" disabled={!legs.length} onClick={price}>Price package</button>
          </div>
          {priced?.error && <div className="empty">{priced.error}</div>}
          {priced && !priced.error && <>
            <table className="mt" style={{ marginTop: 8 }}><thead><tr><th>Leg</th><th className="r">Qty</th><th className="r">Bid</th><th className="r">Ask</th><th className="r">Mid</th><th className="r">Executable</th>
              <th className="r">SVI value</th><th className="r">Spread paid</th><th className="r">Share of spread</th><th className="r">Shown size</th><th className="r">Charges</th></tr></thead>
              <tbody>{priced.legs.map((l: Any, i: number) => <tr key={i}><td>{l.side} {l.lots} × {l.strike} {l.right}{l.error ? <small className="dn"> {l.error}</small> : null}</td><td className="r">{l.qty}</td>
                <td className="r">{f(l.bid)}</td><td className="r">{f(l.ask)}</td><td className="r">{f(l.mid)}</td><td className="r"><b>{f(l.exec)}</b></td><td className="r">{f(l.model)}</td>
                <td className="r">{inr(l.spread_inr)}</td><td className="r">{p1(l.spread_share)}</td>
                <td className={`r ${l.fits_top === false ? "dn" : ""}`} title="Displayed quantity on the side you would hit">{l.displayed ?? "—"}{l.fits_top === false ? " (too small)" : ""}</td><td className="r">{inr(l.charges)}</td></tr>)}</tbody></table>
            <div className="stats" style={{ marginTop: 8 }}>
              <Stat label={`Net at mid (${priced.sign})`} value={sinr(priced.net_mid)} />
              <Stat label="Net executable" value={sinr(priced.net_exec)} sub={`spread paid ${inr(priced.spread_cost)}`} />
              <Stat label="SVI fair value" value={sinr(priced.net_model)} sub={priced.fit_ok ? "from the fitted smile" : `no fit: ${priced.fit_error ?? ""}`} />
              <Stat label="Edge after costs" value={sinr(priced.edge_after_costs)} cls={sg(priced.edge_after_costs)} sub="fair − executable − charges" />
            </div>
            <p className="note">{priced.note}</p>
          </>}
        </div>
        <p className="note">{data.note}</p>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ 48-idea triage
const V_LABEL: Record<string, string> = { BUILT_NOW: "Built now", ALREADY_BUILT: "Already built", CAPABILITY: "Capability", DEFERRED: "Deferred", REJECTED: "Rejected" };
const V_CLS: Record<string, string> = { BUILT_NOW: "up", ALREADY_BUILT: "up", CAPABILITY: "", DEFERRED: "", REJECTED: "dn" };
function Roadmap() {
  const { data } = usePoll<Any>(`${API}/triage`, 600000);
  const [only, setOnly] = useState("all");
  if (!data) return <Loading what="the triage" />;
  const rows = (data.rows ?? []).filter((r: Any) => only === "all" || r.verdict === only);
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg"><button className={only === "all" ? "on" : ""} onClick={() => setOnly("all")}>all {data.total}</button>
          {data.verdicts.map((v: string) => <button key={v} className={only === v ? "on" : ""} onClick={() => setOnly(v)}>{V_LABEL[v]} {data.counts[v] ?? 0}</button>)}</div>
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>#</th><th>Pillar</th><th>Idea</th><th>Verdict</th><th>Where</th><th>Reason</th></tr></thead>
        <tbody>{rows.map((r: Any) => (
          <tr key={r.n}><td className="num">{r.n}</td><td><small>{r.pillar}</small></td><td><b>{r.name}</b></td><td><span className={`tag ${V_CLS[r.verdict]}`}>{V_LABEL[r.verdict]}</span></td>
            <td><small>{r.where}</small></td><td><small>{r.reason}</small></td></tr>))}</tbody></table></div>
    </>
  );
}
