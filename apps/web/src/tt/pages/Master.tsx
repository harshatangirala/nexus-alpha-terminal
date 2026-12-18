// Master AI: the paper-only multi-agent fund (Rs 50 lakh). Agents propose, the CIO sizes with quarter-Kelly on a
// calibrated probability, the risk manager can veto, fills are simulated against live quotes and charged like a Dhan
// contract note. Everything here is PAPER: no order can reach a broker from this page or its API.
import { Fragment, useEffect, useMemo, useState } from "react";
import { LineChart, usePoll, hm, dm } from "../deriv";
import { go } from "../ui";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = any;
const API = "/api/v1/tt/master";
const TABS: [string, string][] = [
  ["fund", "Fund"], ["agents", "Agents"], ["governor", "Governor"], ["evidence", "Evidence"], ["positions", "Positions"], ["shadow", "Shadow book"],
  ["blotter", "Blotter"], ["execution", "Execution"], ["decisions", "Decisions"], ["risk", "Risk & hedging"], ["lab", "Backtest lab"],
  ["factory", "Factory"], ["rl", "RL"], ["models", "Models & Colab"], ["research", "Research"], ["methods", "Methods"], ["controls", "Controls"],
];
const LICS = ["LIVE", "PROBATION", "SHADOW", "BENCHED"] as const;
const LIC_TIP: Record<string, string> = {
  LIVE: "Full licence: quarter-Kelly size from its own track record",
  PROBATION: "Small size (0.1% of NAV at risk), at most one trade a day, until 25 trades prove it",
  SHADOW: "No capital: trades a separate shadow book with the same fills and charges, to build a record",
  BENCHED: "Switched off by the owner",
};
function LicTag({ lic }: { lic: string | undefined }) {
  const l = lic ?? "SHADOW";
  return <span className={`tag ${l === "LIVE" ? "up" : l === "BENCHED" ? "dn" : ""}`} title={LIC_TIP[l]} style={l === "SHADOW" ? { opacity: 0.7 } : undefined}>{l}</span>;
}
const hhmm = (m: number) => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;

const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const inr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `₹${inrFmt.format(v)}`);
const sinr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}₹${inrFmt.format(Math.abs(v))}`);
const lakh = (v: number | null | undefined) => (v == null ? "—" : `₹${(v / 1e5).toFixed(2)} L`);
const p1 = (v: number | null | undefined, d = 1) => (v == null || !isFinite(v) ? "—" : `${(100 * v).toFixed(d)}%`);
const f = (v: number | null | undefined, d = 2) => (v == null || !isFinite(v) ? "—" : v.toFixed(d));
const sg = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "up" : v < 0 ? "dn" : "");
const when = (s: number | null | undefined) => (s ? `${dm(s * 1000)} ${hm(s * 1000)}` : "—");

async function control(action: string, body: Any = {}): Promise<Any> {
  const r = await fetch(`${API}/control`, { method: "POST", headers: { "Content-Type": "application/json", "X-Nexus-Client": "web" },   // CSRF guard on every write
    body: JSON.stringify({ action, body }) });
  if (r.ok) { const j = await r.json(); window.dispatchEvent(new Event("master-refresh")); return j; }
  const d = await r.json().catch(() => null);
  return { ok: false, error: d?.detail ? String(d.detail) : `HTTP ${r.status}` };
}

/** usePoll for a Master endpoint that also refetches at once after any owner control (no 3-15 s lag). */
function useM<T = Any>(path: string, ms: number) {
  const [n, setN] = useState(0);
  useEffect(() => {
    const f = () => setN((x) => x + 1);
    window.addEventListener("master-refresh", f);
    return () => window.removeEventListener("master-refresh", f);
  }, []);
  return usePoll<T>(`${API}/${path}${path.includes("?") ? "&" : "?"}n=${n}`, ms);
}

export function popOutMaster() {
  window.open(`${location.pathname}#/master/fund`, "tt-master-ai", "popup,width=1600,height=980");
}

export function Master({ tab }: { tab: string }) {
  const { data: st } = useM(`state`, 3000);
  const t = TABS.some(([id]) => id === tab) ? tab : "fund";
  const p = st?.pnl;
  return (
    <>
      <div className="h1">
        <h1>🧠 Master AI</h1>
        <span className="tag dn" title="Simulated fills on live data. Nothing reaches a broker.">PAPER FUND</span>
        <span className="sub">
          {st ? <>
            {st.agents_n} agents · {st.open_trades} open trades · {st.session ? "market open" : "market closed"} ·{" "}
            <b className={st.trading.allowed ? "up" : "dn"}>{st.trading.allowed ? "trading" : `halted: ${st.trading.why}`}</b>
            {st.governor ? <> · <span title="Governor: trades used today of the daily budget, and the current mode">budget {st.governor.trades}/{st.governor.max_trades} · {st.governor.mode}</span></> : ""}
            {st.last_scan?.ts ? ` · last scan ${hm(st.last_scan.ts * 1000)} (${st.last_scan.proposals} proposals)` : ""}
          </> : "connecting…"}
        </span>
        <span style={{ flex: 1 }} />
        {p && <span className="num" style={{ fontSize: 15 }}>NAV <b className="strong">{inr(p.nav)}</b> <span className={sg(p.day_net)}>{sinr(p.day_net)} today</span></span>}
        <button className="chip" onClick={popOutMaster} title="Open the Master AI in its own window">⧉ New window</button>
      </div>
      <div className="seg" style={{ marginBottom: 12 }}>
        {TABS.map(([id, l]) => <button key={id} className={t === id ? "on" : ""} onClick={() => go(`#/master/${id}`)}>{l}</button>)}
      </div>
      {t === "fund" && <Fund st={st} />}
      {t === "agents" && <Agents />}
      {t === "governor" && <Governor />}
      {t === "evidence" && <Evidence />}
      {t === "positions" && <Positions />}
      {t === "shadow" && <Shadow />}
      {t === "blotter" && <Blotter />}
      {t === "execution" && <Execution />}
      {t === "decisions" && <Decisions />}
      {t === "risk" && <Risk />}
      {t === "lab" && <Lab />}
      {t === "factory" && <Factory />}
      {t === "rl" && <RL />}
      {t === "models" && <Models />}
      {t === "research" && <Research />}
      {t === "methods" && <Methods />}
      {t === "controls" && <Controls st={st} />}
    </>
  );
}

function Stat({ label, value, sub, cls }: { label: string; value: React.ReactNode; sub?: React.ReactNode; cls?: string }) {
  return <div className="stat"><span>{label}</span><b className={cls}>{value}</b>{sub != null && <small>{sub}</small>}</div>;
}

// ------------------------------------------------------------------ fund
function Fund({ st }: { st: Any }) {
  const { data: eq } = useM(`equity?days=365`, 30000);
  const { data: ag } = useM(`agents`, 15000);
  const { data: ev } = useM(`events`, 5000);
  if (!st) return <div className="empty">Loading the fund…</div>;
  const p = st.pnl, m = st.margin, ex = st.exposure, g = st.greeks, gv = st.governor;
  const pts: [number, number][] = (eq?.points ?? []).map((x: Any) => [x[0], x[1]]);
  const spts: [number, number][] = (eq?.shadow ?? []).map((x: Any) => [x[0], x[1]]);
  const board = [...(ag?.agents ?? [])].sort((a: Any, b: Any) => (b.live.net + b.live.open_net) - (a.live.net + a.live.open_net));
  return (
    <>
      <div className="stats">
        <Stat label="NAV" value={inr(p.nav)} sub={`corpus ${lakh(p.corpus)}`} />
        <Stat label="Net P&L (after charges)" value={sinr(p.net)} cls={sg(p.net)} sub={`${p.ret_pct >= 0 ? "+" : ""}${p.ret_pct.toFixed(2)}% since start`} />
        <Stat label="Gross P&L" value={sinr(p.gross)} cls={sg(p.gross)} sub={`charges ${inr(p.charges)}`} />
        <Stat label="Today net" value={sinr(p.day_net)} cls={sg(p.day_net)} sub={`gross ${sinr(p.day_gross)} · charges ${inr(p.day_charges)}`} />
        <Stat label="Unrealised" value={sinr(p.unrealized)} cls={sg(p.unrealized)} sub={`${st.open_trades} open trades`} />
        <Stat label="Drawdown" value={`${p.dd_pct.toFixed(2)}%`} cls={p.dd_pct > 5 ? "dn" : ""} sub={`high-water ${inr(p.hwm)}`} />
        <Stat label="Margin used" value={inr(m.used)} sub={`free ${inr(m.free)} · ${m.use_pct.toFixed(1)}% of NAV in use`} />
        <Stat label="Gross exposure" value={`${(ex.gross / p.nav).toFixed(2)}x`} sub={`eq ${lakh(ex.equity)} · fut ${lakh(ex.futures)} · opt Δ ${lakh(ex.options_delta)}`} />
        <Stat label="Delta" value={sinr(g.delta_inr)} sub="₹ per 1% move" cls={sg(g.delta_inr)} />
        <Stat label="Vega / Theta" value={`${sinr(g.vega_inr)} / ${sinr(g.theta_inr)}`} sub="₹ per vol pt / per day" />
        <Stat label="VaR 99% (1 day)" value={st.var ? inr(st.var.var99) : "—"} sub={st.var ? `ES ${inr(st.var.es99)} · hist. simulation` : "no positions or history yet"} />
        <Stat label="Regime" value={st.regime?.label ?? "—"} sub={`India VIX ${f(st.regime?.vix, 2)}`} />
        {gv && <Stat label="Trade budget today" value={`${gv.trades} / ${gv.max_trades}`} cls={gv.mode !== "normal" ? "dn" : ""}
          sub={<span style={{ cursor: "pointer" }} onClick={() => go("#/master/governor")}>{gv.mode} · intraday {gv.intraday}/{gv.max_intraday} · next hurdle {f(gv.hurdle_next_live)}R</span>} />}
        {gv && <Stat label="Turnover today" value={lakh(gv.turnover)} sub={`cap ${lakh(gv.max_turnover)} · ${st.working} resting orders`} />}
        {st.shadow && <Stat label="Shadow book" value={sinr(st.shadow.net)} cls={sg(st.shadow.net)}
          sub={<span style={{ cursor: "pointer" }} onClick={() => go("#/master/shadow")}>{st.shadow.open} open · no capital, same fills and charges</span>} />}
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 2fr) minmax(0, 1fr)" }}>
        <div className="card">
          <h3>Equity curve <small>NAV after all charges · paper</small></h3>
          {pts.length > 1 ? <LineChart h={240} xfmt={(x) => dm(x)} series={[
            { pts, color: "#60a5fa", label: "NAV", area: true, fmt: (v) => inr(v) },
            { pts: [[pts[0][0], eq.corpus], [pts[pts.length - 1][0], eq.corpus]], color: "#7d889a", label: "Corpus", fmt: (v) => inr(v) },
            ...(spts.length > 1 ? [{ pts: spts, color: "#a78bfa", label: "Shadow book (no capital)", fmt: (v: number) => inr(v) }] : []),
          ]} /> : <div className="empty">The curve starts with the first session the fund runs.</div>}
        </div>
        <div className="card">
          <h3>Agent leaderboard <small>live paper, net of charges</small></h3>
          <table className="mt"><thead><tr><th>Agent</th><th className="r">Trades</th><th className="r">Net</th><th className="r">P(win)</th></tr></thead>
            <tbody>{board.slice(0, 12).map((a: Any) => (
              <tr key={a.id} onClick={() => go("#/master/agents")}><td><b>{a.id}</b> <small className="muted">{a.status !== "ACTIVE" ? a.status : ""}</small></td>
                <td className="r">{a.live.n}{a.live.open ? ` +${a.live.open}` : ""}</td>
                <td className={`r ${sg(a.live.net + a.live.open_net)}`}>{sinr(a.live.net + a.live.open_net)}</td>
                <td className="r">{p1(a.post?.p_post, 0)}</td></tr>))}</tbody></table>
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Live log <small>entries, exits, hedges, halts and memos</small></h3>
        <EventList events={ev?.events ?? []} />
      </div>
      <p className="note" style={{ marginTop: 10 }}>
        Paper fund on live NSE data. Since 2026-12-16 (v2) every trade passes a governor: an agent needs a licence (strategies the backtest
        rated NOT WORKING trade only the no-capital shadow book), expected profit after costs must beat a hurdle that rises with each trade
        taken that day, round-trip costs may not exceed 15% of the risk, and the fund takes at most {gv?.max_trades ?? 8} trades a day.
        Single-stock and futures entries rest as limit orders one tick inside the last price and fill only if the market trades through them;
        profit targets rest as limits. Every fill pays Dhan's brokerage, STT, exchange, SEBI, stamp duty and GST. No edge is proven: earlier
        research here found no robust edge after costs, backtests are survivorship-biased and often measure market beta. The paper P&L is the test.
      </p>
    </>
  );
}

function EventList({ events }: { events: Any[] }) {
  if (!events.length) return <div className="empty">No activity yet. Agents scan during market hours (09:15–15:30 IST).</div>;
  return (
    <div style={{ maxHeight: 320, overflowY: "auto" }}>
      {[...events].reverse().slice(0, 150).map((e) => (
        <div key={e.id} className="kv" style={{ alignItems: "flex-start", gap: 10 }}>
          <span className="num" style={{ minWidth: 86 }}>{when(e.ts)}</span>
          <span className={`tag ${e.kind === "exit" ? (e.net > 0 ? "up" : "dn") : e.kind === "halt" ? "dn" : ""}`} style={{ minWidth: 44, textAlign: "center" }}>{e.kind}</span>
          <span style={{ flex: 1, color: "var(--text)" }}>{e.text}</span>
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ agents
function Agents() {
  const { data } = useM(`agents`, 10000);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  if (!data) return <div className="empty">Loading agents…</div>;
  const toggle = async (a: Any) => { setBusy(a.id); await control("agent", { id: a.id, enabled: a.status !== "ACTIVE" }); setBusy(""); };
  return (
    <>
      <div className="card">
        <table className="mt">
          <thead><tr>
            <th>Agent</th><th>Style</th><th>Status</th><th title="Governor licence: LIVE, PROBATION, SHADOW (no capital) or BENCHED">Licence</th>
            <th className="r" title="Shadow book: trades with no capital, same fills and charges">Shadow</th><th className="r">Live trades</th><th className="r">Win</th><th className="r">Net (live)</th>
            <th className="r">Avg R</th><th className="r">P(win) post.</th><th className="r">Skill mult.</th>
            <th className="r">Lab trades</th><th className="r">Lab win</th><th className="r">Lab avg R</th><th className="r">Lab t</th><th>Lab verdict</th><th />
          </tr></thead>
          <tbody>{data.agents.map((a: Any) => (
            <AgentRow key={a.id} a={a} open={open === a.id} onOpen={() => setOpen(open === a.id ? null : a.id)} onToggle={() => toggle(a)} busy={busy === a.id} />
          ))}</tbody>
        </table>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>HEDGER <small>beta and delta hedges with index futures · {data.hedger.n} closed, net {sinr(data.hedger.net)}</small></h3>
        {data.hedger.open.length ? data.hedger.open.map((t: Any) => <TradeCard key={t.id} t={t} />) : <div className="muted">No hedge open.</div>}
      </div>
    </>
  );
}

function AgentRow({ a, open, onOpen, onToggle, busy }: { a: Any; open: boolean; onOpen: () => void; onToggle: () => void; busy: boolean }) {
  const L = a.lab ?? {};
  const live = a.live;
  return (
    <>
      <tr onClick={onOpen} style={{ cursor: "pointer" }}>
        <td><b className="strong">{a.id}</b><br /><small className="muted">{a.name}</small></td>
        <td><small>{a.family} · {a.style}</small></td>
        <td><span className={`tag ${a.status === "ACTIVE" ? "up" : "dn"}`}>{a.status}</span></td>
        <td title={a.licence?.why}><LicTag lic={a.licence?.lic} /></td>
        <td className="r">{a.shadow?.n ? <>{a.shadow.n} · <span className={sg(a.shadow.avg_r)}>{f(a.shadow.avg_r)}R</span></> : a.shadow?.open ? <small className="muted">{a.shadow.open} open</small> : "—"}</td>
        <td className="r">{live.n}{live.open ? <small className="muted"> +{live.open} open</small> : ""}</td>
        <td className="r">{live.n ? p1(live.wins / live.n, 0) : "—"}</td>
        <td className={`r ${sg(live.net)}`}>{sinr(live.net)}</td>
        <td className="r">{f(live.avg_r)}</td>
        <td className="r">{p1(a.post?.p_post)}</td>
        <td className="r">{f(a.mult)}</td>
        <td className="r">{L.n ?? "—"}</td>
        <td className="r">{p1(L.win_rate, 0)}</td>
        <td className="r">{f(L.avg_r)}</td>
        <td className="r">{f(L.t)}</td>
        <td><small className={L.verdict === "WORKING" ? "up" : L.verdict === "NOT WORKING" ? "dn" : "muted"}>{L.verdict ?? "—"}</small></td>
        <td><button className="chip" disabled={busy} onClick={(e) => { e.stopPropagation(); onToggle(); }}>{a.status === "ACTIVE" ? "Turn off" : "Turn on"}</button></td>
      </tr>
      {open && (
        <tr><td colSpan={17} style={{ background: "var(--panel2)" }}>
          <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", padding: 6 }}>
            <div>
              <div className="note"><b className="strong">Licence.</b> <LicTag lic={a.licence?.lic} /> since {when(a.licence?.since)}: {a.licence?.why || "—"}</div>
              <div className="note"><b className="strong">Thesis.</b> {a.thesis}</div>
              <div className="note"><b className="strong">Instruments.</b> {a.instruments}</div>
              <div className="note"><b className="strong">Sources.</b> {a.source}</div>
              <div className="note"><b className="strong">Hull methods.</b> {a.hull}</div>
              <div className="note"><b className="strong">Schedule.</b> {a.schedule}{a.times?.length ? ` at ${a.times.map((m: number) => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`).join(", ")}` : ""}; at most {a.max_open} open</div>
              <div className="note"><b className="strong">Posterior.</b> Beta({f(a.post?.alpha, 1)}, {f(a.post?.beta, 1)}); backtest weight {f(a.post?.lab_weight, 3)}; mean R {f(a.post?.mean_r, 3)}; P(edge &gt; 0) {p1(a.post?.p_edge, 0)}; payoff from data {f(a.post?.b_emp)}</div>
              {L.note && <div className="note"><b className="strong">Lab note.</b> {L.note}{L.measure ? ` (${L.measure})` : ""}</div>}
              {L.n > 0 && <div className="note">Lab: {L.n} trades, profit factor {f(L.profit_factor)}, max drawdown {f(L.max_dd_pct, 1)}% of 10 L, hurdle t {f(L.hurdle_t)}{L.avg_raw_r != null ? `, raw avg R ${f(L.avg_raw_r)}` : ""}</div>}
            </div>
            <div>{a.lab_equity?.length > 1 ? <LineChart h={160} xfmt={(x) => dm(x * 1000)} series={[{ pts: a.lab_equity, color: "#a78bfa", label: "Backtest cumulative net (₹, 10 L book)", area: true, fmt: (v) => inr(v) }]} /> : <div className="empty">No backtest curve.</div>}</div>
          </div>
        </td></tr>
      )}
    </>
  );
}

// ------------------------------------------------------------------ positions
function Positions() {
  const { data } = useM(`positions`, 3000);
  if (!data) return <div className="empty">Loading positions…</div>;
  if (!data.trades.length) return <div className="empty">No open trades.</div>;
  const tot = data.trades.reduce((s: number, t: Any) => s + t.net, 0);
  return (
    <>
      <div className="note" style={{ marginBottom: 8 }}>{data.trades.length} open trades · unrealised net {sinr(tot)} (charges paid so far included)</div>
      {data.trades.map((t: Any) => <TradeCard key={t.id} t={t} closable />)}
    </>
  );
}

function TradeCard({ t, closable }: { t: Any; closable?: boolean }) {
  const [busy, setBusy] = useState(false);
  const plan = t.plan || {};
  const planTxt = [plan.stop != null && `stop ${f(plan.stop)}`, plan.target != null && `target ${f(plan.target)}`,
    plan.time_exit && `time exit ${hm(plan.time_exit * 1000)}`, plan.eod && "square-off 15:15", plan.credit != null && `credit ${f(plan.credit)}`,
    plan.take_frac && `take ${p1(plan.take_frac, 0)} of credit`, plan.stop_mult && `stop ${plan.stop_mult}x credit`, plan.debit != null && `debit ${f(plan.debit)}`,
    plan.z_now != null && `z now ${f(plan.z_now)}`, plan.max_sessions && `max ${plan.max_sessions} sessions`, plan.hedge && `hedge: ${plan.hedge}`,
    plan.lock_pts != null && `${plan.kind} locks ${f(plan.lock_pts)} pts (${inr(plan.net_lot)} a lot after charges)`,
    plan.m_in != null && `spread ${f(plan.m_in)} pts off fair carry at entry${plan.m_now != null ? `, now ${f(plan.m_now)}` : ""}`,
    plan.stop_r != null && `basket stop ${plan.stop_r}R`].filter(Boolean).join(" · ");
  return (
    <div className="card" style={{ marginBottom: 8 }}>
      <h3>
        <span>#{t.id} <b>{t.agent}</b> · {t.sym} · {t.structure} {t.side > 0 ? <span className="tag up">LONG</span> : <span className="tag dn">SHORT</span>}
          {t.book === "shadow" ? <span className="tag" style={{ opacity: 0.7 }} title="Shadow book: no capital, same fills and charges"> SHADOW</span>
            : t.p?.lic ? <> <LicTag lic={t.p.lic} /></> : t.explore && <span className="tag" title="Unproven agent trading a small exploration size"> EXPLORE</span>}</span>
        <small>
          opened {when(t.opened)} · P(win) {p1(t.p_win, 0)} · risk {inr(t.risk_inr)} · margin {inr(t.margin)} ·{" "}
          gross <span className={sg(t.gross)}>{sinr(t.gross)}</span> · charges {inr(t.charges)} · net <b className={sg(t.net)}>{sinr(t.net)}</b>
          {t.r != null && ` (${f(t.r)}R)`}
          {closable && <button className="chip" style={{ marginLeft: 8 }} disabled={busy} onClick={async () => { if (confirm(`Close ${t.book === "shadow" ? "shadow" : "paper"} trade #${t.id} at market?`)) { setBusy(true); await control("close_trade", { id: t.id, book: t.book ?? "live" }); setBusy(false); } }}>Close</button>}
        </small>
      </h3>
      <table className="mt">
        <thead><tr><th>Instrument</th><th>Product</th><th className="r">Qty</th><th className="r">Avg</th><th className="r">Mark</th><th>Mark source</th><th className="r">IV</th><th className="r">Unrealised</th><th className="r">Realised</th><th className="r">Charges</th></tr></thead>
        <tbody>{t.legs.map((l: Any) => (
          <tr key={l.key}><td>{l.sym}</td><td>{l.product}</td><td className={`r ${sg(l.qty)}`}>{l.qty}</td><td className="r">{f(l.avg)}</td><td className="r">{f(l.mark)}</td>
            <td><small className={l.src === "model" || (l.age ?? 0) > 120 ? "dn" : "muted"}>{l.src}{l.age != null ? ` · ${Math.round(l.age)}s` : ""}</small></td>
            <td className="r">{l.iv ? p1(l.iv) : "—"}</td><td className={`r ${sg(l.unreal)}`}>{sinr(l.unreal)}</td><td className={`r ${sg(l.realized)}`}>{sinr(l.realized)}</td><td className="r">{inr(l.charges)}</td></tr>))}</tbody>
      </table>
      <div className="note" style={{ marginTop: 6 }}>{t.thesis}{planTxt ? <><br /><b>Exit plan:</b> {planTxt}</> : null}
        {t.p && t.p.p != null && <><br /><b>Probability:</b> agent model {p1(t.p.p_raw)} · track record {p1(t.p.p_post)} · meta-label {p1(t.p.p_meta)} → {p1(t.p.p)}; payoff {f(t.p.b_used)}R; expected {f(t.p.edge_r)}R; skill mult {f(t.p.mult)}</>}
        {t.p && t.p.cost_r != null && <><br /><b>Governor:</b> round-trip cost {f(t.p.cost_r, 3)}R · expected after costs {f(t.p.edge_net, 3)}R vs hurdle {f(t.p.hurdle, 3)}R · mode {t.p.mode ?? "—"}{t.p.rl ? ` · RL gate draw ${f(t.p.rl.draw, 3)}R` : ""}</>}</div>
    </div>
  );
}

// ------------------------------------------------------------------ blotter
function Blotter() {
  const { data } = useM(`blotter?limit=400`, 6000);
  const [view, setView] = useState<"trades" | "fills">("trades");
  const [sel, setSel] = useState<number | null>(null);
  if (!data) return <div className="empty">Loading the blotter…</div>;
  const closed = data.closed as Any[];
  const sum = (k: string) => closed.reduce((s, r) => s + (r[k] || 0), 0);
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{(["trades", "fills"] as const).map((v) => <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{v === "trades" ? `Closed trades (${closed.length})` : `Fills (${data.fills.length})`}</button>)}</div>
        <span className="sub">closed: gross {sinr(sum("gross"))} · charges {inr(sum("charges"))} · net <b className={sg(sum("net"))}>{sinr(sum("net"))}</b></span>
      </div>
      {view === "trades" ? (
        <div className="card"><table className="mt">
          <thead><tr><th>Closed</th><th>Agent</th><th>Symbol</th><th>Structure</th><th>Side</th><th className="r">P(win)</th><th className="r">Risk</th><th className="r">Gross</th><th className="r">Charges</th><th className="r">Net</th><th className="r">R</th><th>Exit</th></tr></thead>
          <tbody>{closed.map((r) => (
            <tr key={r.id} title={r.thesis}><td className="num">{when(r.closed)}</td><td>{r.agent}{r.explore ? <small className="muted"> (explore)</small> : ""}</td><td>{r.sym}</td><td>{r.structure}</td>
              <td>{r.side > 0 ? "long" : "short"}</td><td className="r">{p1(r.p_win, 0)}</td><td className="r">{inr(r.risk_inr)}</td>
              <td className={`r ${sg(r.gross)}`}>{sinr(r.gross)}</td><td className="r">{inr(r.charges)}</td><td className={`r ${sg(r.net)}`}><b>{sinr(r.net)}</b></td>
              <td className="r">{f(r.r)}</td><td><small>{r.exit_reason}</small></td></tr>))}</tbody></table>
          {!closed.length && <div className="empty">No closed trades yet.</div>}</div>
      ) : (
        <div className="card"><table className="mt">
          <thead><tr><th>Time</th><th>Trade</th><th>Agent</th><th>Instrument</th><th>Product</th><th>Side</th><th className="r">Qty</th><th className="r">Price</th><th className="r">Ref</th><th className="r">Slippage</th><th className="r">Charges</th><th>Note</th></tr></thead>
          <tbody>{data.fills.map((x: Any) => (
            <Fragment key={x.id}>
              <tr onClick={() => setSel(sel === x.id ? null : x.id)} style={{ cursor: "pointer" }}>
                <td className="num">{when(x.ts)}</td><td>#{x.trade_id}</td><td>{x.agent}</td><td>{x.sym}</td><td>{x.product}</td>
                <td className={x.side === "buy" ? "up" : "dn"}>{x.side.toUpperCase()}</td><td className="r">{x.qty}</td><td className="r">{f(x.price)}</td><td className="r">{f(x.ref)}</td>
                <td className="r">{inr(Math.abs(x.price - x.ref) * x.qty)}</td><td className="r">{inr(x.charges)}</td><td><small className="muted">{x.note}</small></td>
              </tr>
              {sel === x.id && <tr><td colSpan={12} style={{ background: "var(--panel2)" }}><ContractNote c={x.chg} /></td></tr>}
            </Fragment>))}</tbody></table>
          {!data.fills.length && <div className="empty">No fills yet.</div>}</div>
      )}
    </>
  );
}

function ContractNote({ c }: { c: Any }) {
  const rows: [string, string][] = [["Turnover", "turnover"], ["Brokerage", "brokerage"], ["STT", "stt"], ["Exchange txn", "exchange"], ["SEBI fee", "sebi"],
    ["Stamp duty", "stamp"], ["IPFT", "ipft"], ["DP charge", "dp"], ["GST 18%", "gst"], ["Total charges", "total"]];
  return <div style={{ display: "flex", gap: 16, flexWrap: "wrap", padding: 4 }}>{rows.map(([l, k]) => <span key={k} className="note">{l} <b className="strong">₹{f(c?.[k] ?? 0)}</b></span>)}</div>;
}

// ------------------------------------------------------------------ decisions
function Decisions() {
  const { data } = useM(`decisions`, 4000);
  const [only, setOnly] = useState<"all" | "filled" | "working" | "missed" | "rejected">("all");
  const [book, setBook] = useState<"both" | "live" | "shadow">("both");
  const rows = (data?.decisions ?? []).filter((d: Any) => (only === "all" || d.status === only) && (book === "both" || (d.book ?? "live") === book));
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{(["all", "filled", "working", "missed", "rejected"] as const).map((v) => <button key={v} className={only === v ? "on" : ""} onClick={() => setOnly(v)}>{v}</button>)}</div>
        <div className="seg">{(["both", "live", "shadow"] as const).map((v) => <button key={v} className={book === v ? "on" : ""} onClick={() => setBook(v)}>{v === "both" ? "both books" : v}</button>)}</div>
        <span className="sub">Every proposal: probability, Kelly size, the governor's cost and hurdle check, and why it was taken or refused (since the gateway started).</span>
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>Time</th><th>Agent</th><th>Licence</th><th>Symbol</th><th>Dir</th><th className="r">P used</th><th className="r">Payoff</th><th className="r">E[R]</th>
          <th className="r" title="Round-trip charges and slippage as a share of the risk (1R)">Cost R</th><th className="r" title="Expected R after costs">Net E[R]</th><th className="r" title="After-cost hurdle at that moment (rises with each trade taken today)">Hurdle</th>
          <th className="r">Kelly</th><th className="r">Units</th><th className="r">Risk</th><th>Status</th><th>Why</th></tr></thead>
        <tbody>{rows.map((d: Any, i: number) => (
          <tr key={i} title={d.thesis}><td className="num">{hm(d.ts * 1000)}</td><td>{d.agent}</td><td>{d.lic ? <LicTag lic={d.lic} /> : "—"}</td><td>{d.sym}</td><td>{d.dir > 0 ? "long" : "short"}</td>
            <td className="r"><b>{p1(d.p, 1)}</b></td><td className="r">{f(d.b_used)}</td><td className={`r ${sg(d.edge_r)}`}>{f(d.edge_r)}</td>
            <td className={`r ${d.cost_r != null && d.cost_r > 0.15 ? "dn" : ""}`}>{f(d.cost_r, 3)}</td><td className={`r ${sg(d.edge_net)}`}>{f(d.edge_net, 3)}</td><td className="r">{f(d.hurdle, 3)}</td>
            <td className="r">{f(d.kelly, 3)}</td><td className="r">{d.n ?? "—"}</td><td className="r">{inr(d.risk_inr)}</td>
            <td><span className={`tag ${d.status === "filled" ? "up" : d.status === "working" ? "" : "dn"}`}>{d.status}{d.book === "shadow" ? " · shadow" : ""}</span></td>
            <td><small>{d.why}{d.capped ? " (size capped by concentration)" : ""}</small></td></tr>))}</tbody></table>
        {!rows.length && <div className="empty">No proposals yet. Intraday agents scan after every 5-minute bar, options agents at 10:05 / 11:35 / 13:35, swing agents at 15:20 IST.</div>}</div>
    </>
  );
}

// ------------------------------------------------------------------ governor (v2)
const GOV_FIELDS: [string, string, number][] = [
  ["max_trades_day", "Trades a day, whole fund", 1],
  ["max_intraday_day", "Intraday trades a day", 1],
  ["max_agent_live", "Trades a day per LIVE agent", 1],
  ["max_agent_probation", "Trades a day per PROBATION agent", 1],
  ["max_agent_shadow", "Shadow trades a day per agent", 1],
  ["max_turnover_x", "Turnover cap (× NAV a day)", 0.1],
  ["max_cost_r", "Max round-trip cost (share of 1R)", 0.01],
  ["hurdle_live", "After-cost hurdle, LIVE (R)", 0.01],
  ["hurdle_probation", "After-cost hurdle, PROBATION (R)", 0.01],
  ["hurdle_step", "Hurdle rise per trade already taken today (R)", 0.01],
  ["agent_day_stop_r", "An agent stops for the day at (R)", 0.25],
  ["soft_stop", "Defensive mode at a day loss of (share of NAV)", 0.0005],
  ["hard_stop", "Arbitrage only at a day loss of (share of NAV)", 0.0005],
  ["open_quiet_min", "No intraday entries in the first (minutes)", 1],
  ["last_intraday_entry", "Last intraday entry (minute of the day, IST)", 5],
];

function Governor() {
  const { data } = useM(`governor`, 8000);
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  if (!data) return <div className="empty">Loading the governor…</div>;
  const s = data.summary, u = data.used ?? {}, dt = data.decisions_today ?? {}, R = data.rules ?? {};
  const rejects = (Object.entries(u.rejects ?? {}) as [string, number][]).sort((a, b) => b[1] - a[1]);
  const setLic = async (id: string, lic: string) => {
    if (lic === "LIVE" && !confirm(`Give ${id} a full LIVE licence now? It will size with quarter-Kelly before its record proves it.`)) return;
    setBusy(id); const r = await control("licence", { id, licence: lic }); setBusy(""); setMsg(r.ok ? `${id}: licence set to ${lic}` : r.error);
  };
  const save = async () => {
    const settings = Object.fromEntries(Object.entries(edit).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]));
    if (!Object.keys(settings).length) return;
    const r = await control("governor", { settings });
    setMsg(r.ok ? "Governor settings saved." : r.error);
    if (r.ok) setEdit({});
  };
  const order: Record<string, number> = { LIVE: 0, PROBATION: 1, SHADOW: 2, BENCHED: 3 };
  const rows = [...data.agents].sort((a: Any, b: Any) => (order[a.lic] - order[b.lic]) || a.id.localeCompare(b.id));
  return (
    <>
      <div className="stats">
        <Stat label="Mode" value={s.mode} cls={s.mode === "normal" ? "up" : "dn"} sub={`day P&L ${s.day_pnl_pct >= 0 ? "+" : ""}${f(s.day_pnl_pct, 2)}% · defensive at −${p1(data.cfg.soft_stop, 2)}, arbitrage only at −${p1(data.cfg.hard_stop, 2)}`} />
        <Stat label="Trades today" value={`${s.trades} / ${s.max_trades}`} sub={`intraday ${s.intraday} / ${s.max_intraday} · a basket counts once`} />
        <Stat label="Turnover today" value={lakh(s.turnover)} sub={`cap ${lakh(s.max_turnover)} (arbitrage exempt, hedged legs half)`} />
        <Stat label="Next LIVE hurdle" value={`${f(s.hurdle_next_live, 3)}R`} sub="expected R after costs needed for the next trade" />
        <Stat label="Proposals today" value={dt.total ?? 0} sub={`${dt.filled ?? 0} filled · ${dt.working ?? 0} resting · ${dt.missed ?? 0} missed · ${dt.rejected ?? 0} refused`} />
        <Stat label="Licences" value={LICS.map((l) => s.licences?.[l] ?? 0).join(" / ")} sub="live / probation / shadow / benched" />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 1fr)" }}>
        <div className="card">
          <h3>Licences <small>earned from the record under the current licence · newest trades weigh most</small></h3>
          <table className="mt">
            <thead><tr><th>Agent</th><th>Licence</th><th className="r" title="Trades under this licence (shadow trades while in SHADOW) vs the number needed for a review">Record</th>
              <th className="r">Sum R</th><th className="r">Mean R</th><th className="r" title="Posterior probability that the mean net R is above zero">P(edge&gt;0)</th>
              <th className="r">Today</th><th>Lab</th><th>Why</th><th>Set</th></tr></thead>
            <tbody>{rows.map((a: Any) => (
              <tr key={a.id}>
                <td><b className="strong">{a.id}</b><br /><small className="muted">{a.style}</small></td>
                <td><LicTag lic={a.lic} /><br /><small className="muted">{a.since ? when(a.since) : ""}</small></td>
                <td className="r">{a.n}{a.need ? <> / {a.need}<div style={{ height: 4, background: "var(--line2)", borderRadius: 2, marginTop: 3 }}>
                  <div style={{ height: 4, width: `${Math.min(100, (100 * a.n) / a.need)}%`, background: "var(--accent, #60a5fa)", borderRadius: 2 }} /></div></> : ""}</td>
                <td className={`r ${sg(a.sum_r)}`}>{a.n ? f(a.sum_r) : "—"}</td><td className={`r ${sg(a.mean_r)}`}>{f(a.mean_r, 3)}</td><td className="r">{p1(a.p_edge, 0)}</td>
                <td className="r">{a.today}{a.today_shadow ? <small className="muted"> +{a.today_shadow} sh</small> : ""}</td>
                <td><small className={a.lab_verdict === "WORKING" ? "up" : a.lab_verdict === "NOT WORKING" ? "dn" : "muted"}>{a.lab_verdict ?? "—"}{a.lab_avg_r != null ? ` ${f(a.lab_avg_r)}R` : ""}</small></td>
                <td style={{ maxWidth: 360 }}><small>{a.why}</small></td>
                <td><select value={a.lic} disabled={busy === a.id} onChange={(e) => setLic(a.id, e.target.value)}
                  style={{ background: "var(--panel2)", color: "var(--text)", border: "1px solid var(--line2)", borderRadius: 6, padding: "2px 4px" }}>
                  {LICS.map((l) => <option key={l} value={l}>{l}</option>)}</select></td>
              </tr>))}</tbody>
          </table>
          <div className="note" style={{ marginTop: 6 }}>
            Promotion (since the 2026-12-17 review): SHADOW → PROBATION after {R.shadow_n} shadow trades ({R.shadow_n_strong} if the backtest t was −3 or worse) when the
            summed R clears an always-valid bar at family level {f(R.alpha_probation)} split across {R.family} agents, on trades AND on session sums (trades on one day are
            one bet), with mean ≥ {f(R.promote_mean)}R; PROBATION → LIVE after {R.live_n} trades on the same bar at level {f(R.alpha_live)}. The bar is valid however
            often it is checked, so reviewing after every close cannot promote luck. Retirement: a PROBATION or LIVE agent whose session sums fall below the losing-side
            bar goes back to SHADOW; also PROBATION → SHADOW when P(edge&gt;0) &lt; {p1(R.demote_p, 0)} after {R.demote_n} trades or at {f(R.loss_r, 0)}R, and LIVE → SHADOW
            on a {f(R.dd_r, 0)}R drawdown or recent P(edge&gt;0) &lt; {p1(R.live_kill_p, 0)}. Probation trades risk {p1(R.probation_risk, 2)} of NAV. The Evidence tab shows each bar.
          </div>
        </div>
        <div>
          <div className="card">
            <h3>Refused today <small>by the governor</small></h3>
            {rejects.length ? <table className="mt"><tbody>{rejects.map(([k, n]) => <tr key={k}><td>{k}</td><td className="r">{n}</td></tr>)}</tbody></table>
              : <div className="muted">Nothing refused yet today.</div>}
            {(u.stopped ?? []).length > 0 && <div className="note" style={{ marginTop: 6 }}>Cooling off after a stop: {(u.stopped as string[]).join(", ")}</div>}
          </div>
          <div className="card" style={{ marginTop: 10 }}>
            <h3>Settings <small>bounded; blank = keep</small></h3>
            {GOV_FIELDS.map(([k, label, step]) => {
              const b = data.bounds?.[k] ?? [];
              return (
                <div key={k} className="kv" title={`default ${data.defaults?.[k]} · allowed ${b[0]} to ${b[1]}`}>
                  <span><small>{label}</small></span>
                  <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <small className="muted">{k === "last_intraday_entry" ? hhmm(data.cfg[k]) : data.cfg[k]}</small>
                    <input type="number" step={step} min={b[0]} max={b[1]} value={edit[k] ?? ""} placeholder="new" onChange={(e) => setEdit({ ...edit, [k]: e.target.value })}
                      style={{ width: 74, padding: "2px 6px", background: "var(--panel2)", border: "1px solid var(--line2)", borderRadius: 6, color: "var(--text)" }} />
                  </span>
                </div>);
            })}
            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
              <button className="chip on" disabled={!Object.values(edit).some((v) => v.trim() !== "")} onClick={save}>Save settings</button>
              <button className="chip" onClick={() => setEdit({})}>Clear</button>
            </div>
          </div>
          {msg && <div className="note" style={{ marginTop: 6 }}>{msg}</div>}
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ execution (v2)
function Execution() {
  const { data } = useM(`execution?days=30`, 8000);
  const [view, setView] = useState<"all" | "today" | "shadow">("all");
  if (!data) return <div className="empty">Loading execution…</div>;
  const S = data[view] ?? {};
  const kinds = Object.entries(S.kinds ?? {}) as [string, Any][];
  const days = (data.days ?? []) as Any[];
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{(["all", "today", "shadow"] as const).map((v) => <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{v === "all" ? "Live, 30 days" : v === "today" ? "Live, today" : "Shadow, 30 days"}</button>)}</div>
        <span className="sub">Implementation shortfall = fill vs the price when the decision was made, in basis points (positive = cost, negative = price improvement).</span>
      </div>
      <div className="stats">
        <Stat label="Fills" value={S.fills ?? 0} sub={`${S.orders ?? 0} orders recorded`} />
        <Stat label="Maker share" value={p1(S.maker_share, 0)} sub="fills that rested (passive entry or limit target)" />
        <Stat label="Passive entries" value={`${S.passive_filled ?? 0} / ${S.passive_tried ?? 0}`} sub={`filled at the limit · ${S.escalated ?? 0} crossed the spread after the wait`} />
        <Stat label="Missed" value={S.missed ?? 0} cls={S.missed ? "dn" : ""} sub={S.missed_move_bps != null ? `price ran ${f(S.missed_move_bps, 1)} bp on average (not chased)` : "price ran away before a fill"} />
        <Stat label="Charges / gross (closed)" value={data.charges_share_of_gross != null ? p1(data.charges_share_of_gross, 0) : "—"} sub={`gross ${sinr(data.closed_gross)} · charges ${inr(data.closed_charges)}`} />
        <Stat label="Resting now" value={(data.working ?? []).length} sub={`entries wait ${data.rules?.passive_s?.intraday}s intraday, ${data.rules?.passive_s?.swing}s swing`} />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(420px, 1fr))" }}>
        <div className="card">
          <h3>Shortfall by order type</h3>
          {kinds.length ? <table className="mt"><thead><tr><th>Type</th><th className="r">Fills</th><th className="r">Avg IS (bp)</th><th className="r">IS (₹)</th><th className="r">Notional</th></tr></thead>
            <tbody>{kinds.map(([k, v]) => <tr key={k}><td>{k}</td><td className="r">{v.n}</td><td className={`r ${sg(-(v.avg_is_bps ?? 0))}`}>{f(v.avg_is_bps, 1)}</td><td className={`r ${sg(-v.is_inr)}`}>{sinr(v.is_inr)}</td><td className="r">{lakh(v.notional)}</td></tr>)}</tbody></table>
            : <div className="empty">No fills in this window yet.</div>}
        </div>
        <div className="card">
          <h3>Turnover and charges by day <small>live book</small></h3>
          {days.length ? <table className="mt"><thead><tr><th>Day</th><th className="r">Fills</th><th className="r">Notional</th><th className="r">Charges</th><th className="r">Shadow fills</th></tr></thead>
            <tbody>{[...days].reverse().map((d) => <tr key={d.day}><td>{d.day}</td><td className="r">{d.fills}</td><td className="r">{lakh(d.notional)}</td><td className="r">{inr(d.charges)}</td><td className="r">{d.shadow_fills}</td></tr>)}</tbody></table>
            : <div className="empty">No fills yet.</div>}
        </div>
        <div className="card">
          <h3>Resting orders</h3>
          {(data.working ?? []).length ? <table className="mt"><thead><tr><th>#</th><th>Agent</th><th>Symbol</th><th>Book</th><th>Side</th><th className="r">Qty</th><th className="r">Limit</th><th className="r">Decision</th><th className="r">Age</th><th className="r">Expires</th></tr></thead>
            <tbody>{data.working.map((w: Any) => <tr key={w.id}><td>{w.id}</td><td>{w.agent}</td><td>{w.sym}</td><td>{w.book}</td><td className={w.side === "buy" ? "up" : "dn"}>{w.side}</td><td className="r">{w.qty}</td><td className="r">{f(w.limit)}</td><td className="r">{f(w.decision)}</td><td className="r">{Math.round(w.age_s)}s</td><td className="r">{Math.round(w.expires_in_s)}s</td></tr>)}</tbody></table>
            : <div className="muted">No resting orders.</div>}
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Order log <small>newest first · both books</small></h3>
        <table className="mt"><thead><tr><th>Time</th><th>Agent</th><th>Symbol</th><th>Book</th><th>Type</th><th>Side</th><th className="r">Qty</th><th className="r">Decision</th><th className="r">Limit</th><th className="r">Fill</th><th className="r">IS (bp)</th><th>Status</th><th>Note</th></tr></thead>
          <tbody>{(data.orders ?? []).slice(0, 200).map((o: Any) => (
            <tr key={o.id}><td className="num">{when(o.ts)}</td><td>{o.agent}</td><td>{o.sym}</td><td><small>{o.book}</small></td><td><small>{o.kind}</small></td><td className={o.side === "buy" ? "up" : "dn"}>{o.side}</td>
              <td className="r">{o.qty}</td><td className="r">{f(o.decision_px)}</td><td className="r">{f(o.limit_px)}</td><td className="r">{f(o.fill_px)}</td><td className={`r ${sg(-(o.is_bps ?? 0))}`}>{f(o.is_bps, 1)}</td>
              <td><span className={`tag ${o.status === "filled" ? "up" : o.status === "working" ? "" : "dn"}`}>{o.status}</span></td><td><small className="muted">{o.note}</small></td></tr>))}</tbody></table>
        {!(data.orders ?? []).length && <div className="empty">Orders are recorded from v2 (2026-12-16) on.</div>}
      </div>
      <p className="note" style={{ marginTop: 10 }}>
        How entries work: a single-leg stock or futures entry rests as a limit one tick ({data.rules?.tick}) better than the last price and fills only if the
        market later trades through the limit (a touch is not a fill: no queue priority is assumed). If nothing fills within the wait it crosses the
        spread only if the price is still within {data.rules?.chase_r}R of the decision; otherwise it is recorded as missed. Size is capped at
        {" "}{p1(data.rules?.pct_bar_vol, 0)} of a 5-minute bar's volume intraday and {p1(data.rules?.pct_adv, 0)} of 20-day value traded for swings.
        Multi-leg structures (spreads, condors, parity, baskets) cross at once to avoid legging risk. There is no bid/ask for stocks or futures in this
        feed, so passive fills are judged on last-traded prices and 1-minute bars.
      </p>
    </>
  );
}

// ------------------------------------------------------------------ RL (v2)
function RL() {
  const { data } = useM(`rl`, 20000);
  if (!data) return <div className="empty">Loading the RL models…</div>;
  const gates = Object.entries(data.gates ?? {}) as [string, Any][];
  const pols = Object.entries(data.exit_policies ?? {}) as [string, Any][];
  const names = data.ctx_names as string[];
  return (
    <>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(520px, 1fr))" }}>
        <div className="card">
          <h3>Trade gate: contextual Thompson sampling <small>Bayesian linear model of net R on the context · fitted {data.gates_ts ? when(data.gates_ts) : "—"}</small></h3>
          <div className="note">For each LIVE or PROBATION trade the gate draws a coefficient vector from the posterior and refuses the trade if the predicted net R in
            this context is below zero. Backtest rows count {data.lab_weight}× a live trade. It acts only when it has {data.ready_n} effective observations
            AND passes a walk-forward check: fitted on the oldest 70% of the agent's trades (lab, live and shadow), the newest 30% it would have kept must
            beat all of them with t ≥ 2 while keeping at least a fifth. Otherwise it only learns.</div>
          {gates.length ? <table className="mt" style={{ marginTop: 6 }}><thead><tr><th>Agent</th><th className="r">n eff.</th><th>Ready</th>
            {names.map((n) => <th key={n} className="r"><small>{n}</small></th>)}<th className="r" title="Mean R of all held-out lab trades vs those the gate keeps">Walk-forward</th></tr></thead>
            <tbody>{gates.map(([id, g]) => (
              <tr key={id}><td><b>{id}</b></td><td className="r">{f(g.n_eff, 0)}</td>
                <td>{g.acting ? <span className="tag up" title="Validated walk-forward: it may refuse trades">acting</span>
                  : <small className="muted" title={g.ready ? "Enough data, but the walk-forward check did not show the kept trades beating all trades (t ≥ 2, ≥ 20% kept)" : "Not enough data yet"}>{g.ready ? "not validated" : "learning"}</small>}</td>
                {names.map((n) => <td key={n} className={`r ${sg(g.coef?.[n])}`}><small>{f(g.coef?.[n], 3)}</small></td>)}
                <td className="r"><small>{g.validation ? <>{f(g.validation.base_r)} → <b className={sg((g.validation.kept_r ?? 0) - g.validation.base_r)}>{f(g.validation.kept_r)}</b> ({p1(g.validation.kept_share, 0)} kept, t {f(g.validation.t_vs_all, 1)})</> : "—"}</small></td></tr>))}</tbody></table>
            : <div className="empty">The gates are fitted after the first lab run or close.</div>}
        </div>
        <div className="card">
          <h3>Exit policy: learned optimal stopping <small>Monte-Carlo policy iteration on replayed trade paths · lab {data.lab_ran_at ? when(data.lab_ran_at) : "not run"}</small></h3>
          <div className="note">State = unrealised net R (exit costs included), time held vs the typical holding time, and R given back from the best point. The policy
            exits early in a state only where, on the training trades, exiting beat holding by more than 0.02R with at least 30 visits. It is adopted for live
            trades only if, on the newest 30% of trades it never saw, it beats the agent's own exits by ≥ {data.adopt.delta}R with t ≥ {data.adopt.t} on ≥ {data.adopt.n} trades.</div>
          {pols.length ? <table className="mt" style={{ marginTop: 6 }}><thead><tr><th>Agent</th><th className="r">Trades</th><th className="r">Typical bars</th><th className="r">Exit states</th>
            <th className="r">Own exits R</th><th className="r">RL exits R</th><th className="r">Gain</th><th className="r">t</th><th className="r">Early exits</th><th>Status</th></tr></thead>
            <tbody>{pols.map(([id, p]) => (
              <tr key={id} title={p.why}><td><b>{id}</b></td><td className="r">{p.n}</td><td className="r">{f(p.length, 0)}</td><td className="r">{p.states_exit ?? "—"}</td>
                <td className="r">{f(p.base_r, 3)}</td><td className="r">{f(p.rl_r, 3)}</td><td className={`r ${sg(p.delta)}`}>{f(p.delta, 3)}</td><td className="r">{f(p.t, 1)}</td><td className="r">{p1(p.early_exit_share, 0)}</td>
                <td>{p.adopted ? <span className="tag up">ADOPTED</span> : <small className="muted">{p.n_test ? "not adopted" : p.why}</small>}</td></tr>))}</tbody></table>
            : <div className="empty">Exit policies are learned by the backtest lab (Backtest lab tab → Run).</div>}
        </div>
      </div>
      <p className="note" style={{ marginTop: 10 }}>
        What "reinforcement learning" means here, honestly: two small, auditable learners on logged data, not a deep RL agent. Prices are exogenous to a
        paper book this size, so every exit rule can be evaluated exactly on replayed paths, and the gate is a bandit that learns which contexts lose
        money. Both are judged out of sample and switch themselves off when they do not help. They cannot create an edge a strategy does not have.
      </p>
    </>
  );
}

// ------------------------------------------------------------------ shadow book (v2)
function Shadow() {
  const { data } = useM(`shadow`, 5000);
  if (!data) return <div className="empty">Loading the shadow book…</div>;
  const closed = (data.closed ?? []) as Any[];
  return (
    <>
      <div className="stats">
        <Stat label="Shadow net (after charges)" value={sinr(data.net)} cls={sg(data.net)} sub={`charges ${inr(data.charges)} · no capital at risk`} />
        <Stat label="Open shadow trades" value={(data.open ?? []).length} />
        <Stat label="Closed shadow trades" value={closed.length} />
      </div>
      <div className="note" style={{ marginBottom: 8 }}>{data.note}</div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 2fr)" }}>
        <div className="card">
          <h3>By agent <small>the record that earns a licence</small></h3>
          {(data.by_agent ?? []).length ? <table className="mt"><thead><tr><th>Agent</th><th className="r">Trades</th><th className="r">Win</th><th className="r">Sum R</th><th className="r">Net</th></tr></thead>
            <tbody>{data.by_agent.map((a: Any) => <tr key={a.agent}><td><b>{a.agent}</b></td><td className="r">{a.n}</td><td className="r">{p1(a.wins / a.n, 0)}</td><td className={`r ${sg(a.sum_r)}`}>{f(a.sum_r)}</td><td className={`r ${sg(a.net)}`}>{sinr(a.net)}</td></tr>)}</tbody></table>
            : <div className="empty">No closed shadow trades yet.</div>}
        </div>
        <div className="card">
          <h3>Closed shadow trades</h3>
          {closed.length ? <table className="mt"><thead><tr><th>Closed</th><th>Agent</th><th>Symbol</th><th>Side</th><th className="r">Gross</th><th className="r">Charges</th><th className="r">Net</th><th className="r">R</th><th>Exit</th></tr></thead>
            <tbody>{closed.slice(0, 200).map((r) => <tr key={r.id} title={r.thesis}><td className="num">{when(r.closed)}</td><td>{r.agent}</td><td>{r.sym}</td><td>{r.side > 0 ? "long" : "short"}</td>
              <td className={`r ${sg(r.gross)}`}>{sinr(r.gross)}</td><td className="r">{inr(r.charges)}</td><td className={`r ${sg(r.net)}`}><b>{sinr(r.net)}</b></td><td className="r">{f(r.r)}</td><td><small>{r.exit_reason}</small></td></tr>)}</tbody></table>
            : <div className="empty">Nothing closed yet.</div>}
        </div>
      </div>
      <h3 style={{ marginTop: 12 }}>Open shadow trades</h3>
      {(data.open ?? []).length ? data.open.map((t: Any) => <TradeCard key={t.id} t={t} closable />) : <div className="empty">No open shadow trades.</div>}
    </>
  );
}

// ------------------------------------------------------------------ risk
function Risk() {
  const { data } = useM(`risk`, 10000);
  if (!data) return <div className="empty">Loading risk…</div>;
  const v = data.risk?.var ?? {};
  const L = data.limits;
  const nav = data.nav;
  const greeks = Object.entries(data.risk?.greeks ?? {}) as [string, Any][];
  const varPct = v.hist ? v.hist.var99 / nav : 0;
  return (
    <>
      <div className="stats">
        <Stat label="Margin use" value={p1((data.margin_used) / nav)} sub={`limit ${p1(L.max_margin_use, 0)} of NAV`} />
        <Stat label="Gross exposure" value={`${(data.exposure.gross / nav).toFixed(2)}x`} sub={`limit ${L.max_gross}x NAV`} />
        <Stat label="VaR 99% / NAV" value={p1(varPct, 2)} sub={`limit ${p1(L.var_limit, 0)}`} cls={varPct > L.var_limit ? "dn" : ""} />
        <Stat label="Daily loss stop" value={p1(L.daily_loss_stop, 1)} sub="no new trades + intraday flattened" />
        <Stat label="Drawdown halt" value={p1(L.dd_halt, 0)} sub="risk halved from 8%, quartered from 12%" />
        <Stat label="Per-trade risk cap" value={p1(L.max_risk_per_trade, 2)} sub="quarter-Kelly below it" />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
        <div className="card">
          <h3>Value at risk, three ways <small>1 day · Hull ch 22</small></h3>
          <table className="mt"><thead><tr><th>Method</th><th className="r">VaR 99%</th><th className="r">ES 99%</th><th>Detail</th></tr></thead><tbody>
            <tr><td>Historical simulation</td><td className="r">{inr(v.hist?.var99)}</td><td className="r">{inr(v.hist?.es99)}</td><td><small>{v.hist ? `${v.hist.days} days, full revaluation; worst ${sinr(v.hist.worst)}` : "—"}</small></td></tr>
            <tr><td>Model-building (EWMA, δ-normal)</td><td className="r">{inr(v.normal?.var99)}</td><td className="r">{inr(v.normal?.es99)}</td><td><small>{v.normal ? `σ ${inr(v.normal.sd)}` : "—"}</small></td></tr>
            <tr><td>Monte Carlo</td><td className="r">{inr(v.mc?.var99)}</td><td className="r">{inr(v.mc?.es99)}</td><td><small>{v.mc ? `${v.mc.paths} paths, options repriced` : "—"}</small></td></tr>
          </tbody></table>
          {v.note && <div className="note">{v.note}</div>}
        </div>
        <div className="card">
          <h3>Stress tests <small>index shock × beta, India VIX shock</small></h3>
          <table className="mt"><tbody>{(data.risk?.stress ?? []).map((s: Any) => <tr key={s.name}><td>{s.name}</td><td className={`r ${sg(s.pnl)}`}>{sinr(s.pnl)}</td><td className="r"><small>{p1(s.pnl / nav, 2)}</small></td></tr>)}</tbody></table>
          {!(data.risk?.stress ?? []).length && <div className="empty">No positions.</div>}
        </div>
        <div className="card">
          <h3>Greeks by underlying <small>Hull ch 19</small></h3>
          <table className="mt"><thead><tr><th>Underlying</th><th className="r">Δ units</th><th className="r">Δ ₹/1%</th><th className="r">Γ ₹/1%²</th><th className="r">Vega ₹/pt</th><th className="r">Θ ₹/day</th></tr></thead>
            <tbody>{greeks.map(([u, g]) => <tr key={u}><td>{u}</td><td className="r">{f(g.delta_units, 0)}</td><td className={`r ${sg(g.delta_inr)}`}>{sinr(g.delta_inr)}</td><td className="r">{sinr(g.gamma_inr)}</td><td className="r">{sinr(g.vega_inr)}</td><td className="r">{sinr(g.theta_inr)}</td></tr>)}</tbody></table>
          {!greeks.length && <div className="empty">No positions.</div>}
        </div>
        <div className="card">
          <h3>Volatility models vs implied <small>GARCH(1,1), EWMA (Hull ch 23)</small></h3>
          <table className="mt"><thead><tr><th>Index</th><th className="r">ATM IV</th><th className="r">GARCH 10d</th><th className="r">EWMA</th><th className="r">RV 20d</th><th className="r">α</th><th className="r">β</th><th className="r">Long-run</th><th className="r">IV/GARCH</th></tr></thead>
            <tbody>{Object.entries(data.vol ?? {}).map(([s, x]: [string, Any]) => (
              <tr key={s}><td>{s}</td><td className="r">{x.atm_iv != null ? `${f(x.atm_iv, 1)}%` : "—"}</td><td className="r">{p1(x.garch_10d)}</td><td className="r">{p1(x.ewma_vol)}</td><td className="r">{p1(x.rv20)}</td>
                <td className="r">{f(x.garch?.alpha, 3)}</td><td className="r">{f(x.garch?.beta, 3)}</td><td className="r">{p1(x.garch?.vol_long_run)}</td>
                <td className={`r ${x.atm_iv && x.garch_10d ? (x.atm_iv / 100 / x.garch_10d >= 1.1 ? "up" : x.atm_iv / 100 / x.garch_10d <= 0.85 ? "dn" : "") : ""}`}>{x.atm_iv && x.garch_10d ? f(x.atm_iv / 100 / x.garch_10d) : "—"}</td></tr>))}</tbody></table>
          <div className="note">VRP_CONDOR sells when IV/GARCH ≥ 1.10; LONG_VOL buys when ≤ 0.85.</div>
        </div>
        <div className="card">
          <h3>Minimum-variance hedge of the stock book <small>h* = ρσS/σF, effectiveness ρ² (Hull 3.4)</small></h3>
          {data.min_var_hedge?.length ? <table className="mt"><thead><tr><th>Hedge</th><th className="r">h*</th><th className="r">ρ</th><th className="r">Effectiveness</th><th className="r">Days</th></tr></thead>
            <tbody>{data.min_var_hedge.map((h: Any) => <tr key={h.hedge}><td>{h.hedge}</td><td className="r">{f(h.h, 3)}</td><td className="r">{f(h.rho, 3)}</td><td className="r">{p1(h.effectiveness, 0)}</td><td className="r">{h.n}</td></tr>)}</tbody></table>
            : <div className="empty">No stock positions to hedge.</div>}
          <div className="note">Beta hedge: {data.settings.hedge_beta === "auto" ? `automatic, NIFTY futures, band ${p1(data.settings.beta_band, 0)} of NAV` : "off"} · options delta hedge: {data.settings.hedge_delta ? "on (0.6-lot band)" : "off"}. Betas estimated for {data.betas_n} stocks (OLS, Blume-adjusted).</div>
        </div>
        <div className="card">
          <h3>VaR backtest <small>Kupiec test (Hull 22.10)</small></h3>
          {data.var_backtest ? <div className="note">{data.var_backtest.exceptions} breaches in {data.var_backtest.n} days (expected {f(data.var_backtest.expected, 1)}); LR {f(data.var_backtest.lr)}, p {f(data.var_backtest.p_value, 3)} → {data.var_backtest.reject ? <b className="dn">model rejected</b> : <b className="up">not rejected</b>}</div>
            : <div className="empty">Builds up one row per session (yesterday's VaR vs today's P&L).</div>}
        </div>
      </div>
      <RiskReview data={data} />
    </>
  );
}

// Review 2026-12-18: exposure net of hedges, crisis replay, where the tail comes from, liquidity, fat tails, data quality.
function RiskReview({ data }: { data: Any }) {
  const nav = data.nav as number;
  const ex = data.exposure ?? {};
  const rv = data.review ?? {};
  const replay = (data.risk?.replay ?? []) as Any[];
  const priced = data.risk?.priced_legs as number | undefined, bookLegs = data.risk?.book_legs as number | undefined;
  const unpriced = priced != null && bookLegs != null && priced < bookLegs;
  const es = data.risk?.es_split;
  const liq = rv.liquidity;
  const cor = rv.correlation, cf = rv.book_var_cf, ch = rv.christoffersen, dq = rv.data_quality;
  const unds = (Object.entries(ex.by_und ?? {}) as [string, number][]).sort((a, b) => b[1] - a[1]);
  const secs = (Object.entries(ex.by_sector ?? {}) as [string, number][]).sort((a, b) => b[1] - a[1]);
  const vols = Object.entries(rv.ohlc_vol ?? {}) as [string, Any][];
  const var99 = data.risk?.var?.hist?.var99 as number | undefined;
  return (
    <>
      <h3 style={{ marginTop: 14 }}>Exposure, tails and liquidity <small>{rv.ts ? `slower analytics, every 10 minutes · last ${when(rv.ts)}` : "slower analytics run with the first risk cycle"}{rv.error ? ` · error: ${rv.error}` : ""}</small></h3>
      {unpriced && <div className="note dn" style={{ marginBottom: 8 }}>{bookLegs! - priced!} of {bookLegs} open legs have no live spot price yet (the feed fills in at the market open), so VaR, the crisis replay and the ES split are N/A until then. Exposure below uses each leg's last mark.</div>}
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
        <div className="card">
          <h3>Exposure by underlying <small>gross counts against the 25% cap · net is the directional bet</small></h3>
          {unds.length ? <table className="mt"><thead><tr><th>Underlying</th><th className="r">Gross</th><th className="r">Net Δ</th><th className="r">Net / NAV</th></tr></thead>
            <tbody>{unds.slice(0, 25).map(([u, g]) => { const n = ex.by_und_net?.[u]; return <tr key={u}><td>{u}</td><td className="r">{lakh(g)}</td><td className={`r ${sg(n)}`}>{n == null ? "—" : sinr(n)}</td><td className="r">{n == null ? "—" : p1(n / nav, 1)}</td></tr>; })}</tbody></table>
            : <div className="empty">No positions.</div>}
          <div className="note">Whole book: gross {lakh(ex.gross)} · net delta {sinr(ex.net)} ({ex.net == null ? "—" : p1(ex.net / nav, 1)} of NAV). Options count at delta × spot.
            {(ex.net_unknown ?? []).length > 0 && <> Net is N/A for {(ex.net_unknown as string[]).join(", ")} (an option leg's delta needs a live spot) and left out of the total.</>}</div>
        </div>
        <div className="card">
          <h3>Gross by sector <small>stocks only; index legs are the hedge</small></h3>
          {secs.length ? <table className="mt"><thead><tr><th>Sector</th><th className="r">Gross</th><th className="r">/ NAV</th></tr></thead>
            <tbody>{secs.map(([k, v]) => <tr key={k}><td>{k}</td><td className="r">{lakh(v)}</td><td className="r">{p1(v / nav, 1)}</td></tr>)}</tbody></table>
            : <div className="empty">No stock positions.</div>}
        </div>
        <div className="card">
          <h3>Crisis replay <small>today's book through past Indian episodes</small></h3>
          {replay.length ? <table className="mt"><thead><tr><th>Episode</th><th>Window</th><th className="r">NIFTY</th><th className="r" title="Relative change applied to every implied volatility">IV shock</th><th className="r">P&L</th><th className="r">/ NAV</th><th>Moves</th></tr></thead>
            <tbody>{replay.map((r) => <tr key={r.name}><td>{r.name}</td><td><small>{r.from} → {r.to}</small></td><td className={`r ${sg(r.nifty)}`}>{p1(r.nifty, 1)}</td><td className="r">{r.vol_shock > 0 ? "+" : ""}{p1(r.vol_shock, 0)}</td>
              <td className={`r ${sg(r.pnl)}`}>{sinr(r.pnl)}</td><td className="r">{p1(r.pnl / nav, 2)}</td><td><small className="muted" title={(r.own_moves ?? []).join(", ")}>{r.basis}</small></td></tr>)}</tbody></table>
            : <div className="empty">{bookLegs ? "N/A until the legs have live spot prices." : "No positions to replay."}</div>}
          <div className="note">A stock moves by its own history over the window where the store covers it, else by beta × NIFTY (correlation one, which is what crises do). The long export starts in 2010, so 1987, 2000 and 2008 cannot be replayed.</div>
        </div>
        <div className="card">
          <h3>Where the tail comes from <small>Euler split of historical ES{es ? ` ${p1(es.level, 1)}` : ""}</small></h3>
          {es ? <>
            <table className="mt"><thead><tr><th>Underlying</th><th className="r">ES share</th><th className="r">Contribution</th><th className="r">Standalone ES</th></tr></thead>
              <tbody>{(es.parts as Any[]).map((x) => <tr key={x.und}><td>{x.und}</td><td className="r">{p1(x.share, 0)}</td><td className={`r ${sg(-x.es)}`}>{inr(x.es)}</td><td className="r">{inr(x.standalone_es)}</td></tr>)}</tbody></table>
            <div className="note">Book ES {inr(es.es)} over {es.days} days ({es.tail_days} tail days); diversification benefit {inr(es.diversification)}. Shares add to 100%; a negative share is a hedge.</div>
          </> : <div className="empty">{bookLegs ? "N/A until the legs have live spot prices and price history." : "No positions."}</div>}
        </div>
        <div className="card">
          <h3>Liquidity <small>{liq ? `square-root impact (Y = ${liq.impact_y}) · days to exit at ${p1(liq.participation, 0)} of ADV` : "square-root impact"}</small></h3>
          {liq?.rows?.length ? <table className="mt"><thead><tr><th>Symbol</th><th className="r">Notional</th><th className="r">ADV</th><th className="r">Days to exit</th><th className="r">Impact (bp)</th></tr></thead>
            <tbody>{(liq.rows as Any[]).map((r) => <tr key={r.sym}><td>{r.sym}</td><td className="r">{lakh(r.notional)}</td><td className="r">{lakh(r.adv)}</td><td className={`r ${(r.days_to_liquidate ?? 0) > 1 ? "dn" : ""}`}>{f(r.days_to_liquidate, 2)}</td><td className="r">{f(r.impact_bps, 1)}</td></tr>)}</tbody></table>
            : <div className="empty">No stock or stock-futures legs.</div>}
          {liq && <div className="note">Liquidity-adjusted VaR: VaR 99% {inr(var99)} + the impact cost of exiting every stock leg at once {inr(liq.lvar_extra_inr)} = <b>{var99 == null ? "—" : inr(var99 + liq.lvar_extra_inr)}</b>. Index legs are treated as liquid.</div>}
        </div>
        <div className="card">
          <h3>Diversification and fat tails</h3>
          <table className="mt"><tbody>
            <tr><td title="Share of the variance of the held names in the first principal component (Kritzman et al. 2011): high = they move as one">Absorption ratio</td><td className="r">{cor ? p1(cor.absorption, 0) : "—"}</td><td><small className="muted">{cor ? `${cor.n} names, 120 days` : "needs 2+ stocks with history"}</small></td></tr>
            <tr><td title="exp(entropy of the eigenvalue shares): how many independent bets the names amount to">Effective bets</td><td className="r">{cor ? f(cor.effective_bets, 1) : "—"}</td><td><small className="muted">{cor ? `average correlation ${f(cor.avg_corr, 2)}` : ""}</small></td></tr>
            <tr><td title="Cornish-Fisher 99% VaR of the stock book's daily return (skew and kurtosis bend the normal quantile)">VaR 99%, Cornish-Fisher</td><td className="r">{cf ? p1(cf.var, 2) : "—"}</td><td><small className="muted">{cf ? `normal ${p1(cf.var_normal, 2)} · skew ${f(cf.skew, 2)} · excess kurtosis ${f(cf.excess_kurt, 1)} (of stock gross)` : "needs 30 days of book returns"}</small></td></tr>
            <tr><td title="Christoffersen (1998): are VaR breaches independent, and is the coverage right? Kupiec alone cannot see clusters">VaR breaches clustered?</td><td className="r">{ch ? f(ch.p_ind, 3) : "—"}</td><td><small className="muted">{ch ? `p (independence) · conditional coverage p ${f(ch.p_cc, 3)} · ${ch.breaches} breaches in ${ch.n} days` : "needs 20 sessions of VaR history"}</small></td></tr>
          </tbody></table>
        </div>
        <div className="card">
          <h3>Range-based volatility <small>last 20 sessions, annualised · HAR-RV forecast</small></h3>
          {vols.length ? <table className="mt"><thead><tr><th>Index</th><th className="r">Close-close</th><th className="r">Parkinson</th><th className="r">Garman-Klass</th><th className="r">Rogers-Satchell</th><th className="r">Yang-Zhang</th><th className="r">HAR next</th><th className="r">HAR 10d</th></tr></thead>
            <tbody>{vols.map(([k, x]) => <tr key={k}><td>{k}</td><td className="r">{p1(x.cc)}</td><td className="r">{p1(x.parkinson)}</td><td className="r">{p1(x.gk)}</td><td className="r">{p1(x.rs)}</td><td className="r"><b>{p1(x.yz)}</b></td><td className="r">{p1(x.har?.vol_next)}</td><td className="r" title={x.har ? `R² ${x.har.r2}, ${x.har.n} days` : ""}>{p1(x.har?.vol_10d)}</td></tr>)}</tbody></table>
            : <div className="empty">Needs 60+ daily bars of the index.</div>}
          <div className="note">Range estimators use the high and low as well as the close, so 20 days carry the information of far more close-to-close days. Yang-Zhang also handles the overnight gap.</div>
        </div>
        <div className="card">
          <h3>Data quality <small>{dq?.totals ? `${dq.totals.series} series, ${dq.totals.bars} bars · flags only, nothing deleted` : "flags only"}</small></h3>
          {dq?.totals ? <>
            <div className="note">OHLC inconsistent {dq.totals.ohlc_bad} · zero volume {dq.totals.zero_vol} · moves over 20% {dq.totals.jumps} (kept: they may be real) · sessions missing vs the index calendar {dq.totals.missing}</div>
            {(dq.flagged ?? []).length > 0 && <table className="mt"><thead><tr><th>Series</th><th className="r">Bars</th><th className="r">OHLC bad</th><th className="r">Missing</th><th>Large moves</th></tr></thead>
              <tbody>{(dq.flagged as Any[]).slice(0, 12).map((r) => <tr key={r.key}><td><small>{r.key}</small></td><td className="r">{r.bars}</td><td className="r">{r.ohlc_bad}</td><td className="r">{r.missing}</td><td><small>{(r.jumps as Any[]).map((j) => `${dm(j.t * 1000)} ${p1(j.move, 0)}`).join(" · ")}</small></td></tr>)}</tbody></table>}
          </> : <div className="empty">{dq?.error ?? "Runs with the slower analytics."}</div>}
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ lab
function Lab() {
  const { data } = useM(`lab`, 8000);
  const [msg, setMsg] = useState("");
  if (!data) return <div className="empty">Loading the lab…</div>;
  const ag = Object.entries(data.agents ?? {}) as [string, Any][];
  const h = data.history ?? {};
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <button className="chip on" disabled={data.running} onClick={async () => { const r = await control("lab"); setMsg(r.ok ? "Lab started (runs in the background, ~1-3 minutes)." : r.error); }}>{data.running ? "Running…" : "▶ Run backtest lab"}</button>
        <span className="sub">{data.ran_at ? `last run ${when(data.ran_at)} in ${data.secs}s · ${data.data?.stocks} stocks, ${data.data?.daily_bars} daily bars from ${data.data?.first_day}, ${data.data?.intraday} with 5-minute bars` : "not run yet"}
          {" "}· history: daily {h.daily} ({h.daily_keys}), 5-min {h.intra} ({h.intra_keys}){h.total ? ` · fetched ${h.done}/${h.total}, ${h.errors} errors` : ""}</span>
        {msg && <span className="note">{msg}</span>}
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>Agent</th><th className="r">Trades</th><th className="r">Win</th><th className="r">Avg R</th><th className="r">Avg win R</th><th className="r">Avg loss R</th><th className="r">t</th><th className="r">Hurdle t</th><th className="r">Profit factor</th><th className="r" title="Peak-to-trough of cumulative net P&L, as % of a notional Rs 10 lakh book (can exceed 100% over many trades)">Max DD (% of ₹10 L)</th><th>Verdict</th><th>Note</th></tr></thead>
        <tbody>{ag.map(([id, s]) => (
          <tr key={id}><td><b>{id}</b></td><td className="r">{s.n}</td><td className="r">{p1(s.win_rate, 0)}</td><td className={`r ${sg(s.avg_r)}`}>{f(s.avg_r)}</td><td className="r">{f(s.avg_win_r)}</td><td className="r">{f(s.avg_loss_r)}</td>
            <td className="r">{f(s.t)}</td><td className="r">{f(s.hurdle_t)}</td><td className="r">{f(s.profit_factor)}</td><td className="r">{s.max_dd_pct != null ? `${f(s.max_dd_pct, 1)}%` : "—"}</td>
            <td><small className={s.verdict === "WORKING" ? "up" : s.verdict === "NOT WORKING" ? "dn" : "muted"}>{s.verdict}</small></td><td><small className="muted">{s.note}{s.measure ? ` · ${s.measure}` : ""}</small></td></tr>))}</tbody></table>
        {!ag.length && <div className="empty">The lab runs once history is cached (after the board's own seeding) and then every evening.</div>}</div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Read these before trusting any row</h3>
        {(data.caveats ?? []).map((c: string, i: number) => <div key={i} className="note">• {c}</div>)}
        <div className="note">• The verdict needs t above a Bonferroni hurdle across all agents tested; "WORKING" in a backtest is still only a prior for the paper book.</div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ models
function Models() {
  const { data } = useM(`models`, 15000);
  const [msg, setMsg] = useState("");
  if (!data) return <div className="empty">Loading models…</div>;
  const c = data.meta_label ?? {};
  const coefs = Object.entries(c.coef ?? {}) as [string, number][];
  const maxc = Math.max(0.01, ...coefs.map(([, v]) => Math.abs(v)));
  const co = data.colab ?? {};
  return (
    <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(420px, 1fr))" }}>
      <div className="card">
        <h3>Meta-label model <small>logistic regression · trained on {c.n ?? 0} labelled trades ({data.lab_rows} from the lab)</small></h3>
        <div className="note"><span className={`tag ${c.enabled ? "up" : "dn"}`}>{c.enabled ? "IN USE" : "NOT USED"}</span> {c.reason}</div>
        {c.auc != null && <div className="stats" style={{ marginTop: 8 }}>
          <Stat label="Out-of-sample AUC" value={f(c.auc, 3)} sub={`${c.test_n} newest trades held out`} />
          <Stat label="Brier vs base" value={`${f(c.brier, 4)} / ${f(c.brier_base, 4)}`} sub="lower is better" />
          <Stat label="Base win rate" value={p1(c.base_rate)} sub={`test ${p1(c.test_rate)}`} />
        </div>}
        {coefs.length > 0 && <table className="mt"><tbody>{coefs.map(([k, v]) => (
          <tr key={k}><td><small>{k}</small></td><td className="r num" style={{ width: 70 }}>{v.toFixed(3)}</td><td style={{ width: "50%" }}>
            <div style={{ height: 8, width: `${(50 * Math.abs(v)) / maxc}%`, marginLeft: v >= 0 ? "50%" : `${50 - (50 * Math.abs(v)) / maxc}%`, background: v >= 0 ? "var(--up)" : "var(--dn)", borderRadius: 3 }} /></td></tr>))}</tbody></table>}
        {c.reliability?.length > 0 && <><div className="note" style={{ marginTop: 6 }}>Calibration on held-out trades (predicted vs realised win rate):</div>
          <table className="mt"><tbody>{c.reliability.map((r: Any) => <tr key={r.lo}><td>{p1(r.lo, 0)}–{p1(r.hi, 0)}</td><td className="r">n {r.n}</td><td className="r">pred {p1(r.pred)}</td><td className="r">real {p1(r.real)}</td></tr>)}</tbody></table></>}
        <button className="chip" style={{ marginTop: 8 }} onClick={async () => { const r = await control("retrain"); setMsg(r.ok ? "Retrained." : r.error); }}>Retrain now</button> <span className="note">{msg}</span>
      </div>
      <div className="card">
        <h3>Google Colab Pro+ (GPU) <small>LightGBM + temporal CNN, walk-forward</small></h3>
        <div className="note">Drive folder: <b className="strong">{co.drive_dir ?? "not found"}</b> {co.drive_ok ? <span className="tag up">ready</span> : co.drive_dir ? <span className="tag">created on first export</span> : <span className="tag dn">not found</span>}</div>
        <div className="note">Last export: {co.exported ? `${when(co.exported.ts)} · ${co.exported.series} series, ${co.exported.trades} trades, ${co.exported.lab_rows} lab rows` : "never"}</div>
        <div className="note">Signals file: {co.signals ? `${co.signals.model} · ${co.signals.n} names · ${f(co.signals.age_days, 1)} days old · OOS AUC ${f(co.signals.oos_auc, 3)} on ${co.signals.oos_n}` : "none yet (signals/signals_latest.json)"}</div>
        <ol className="note" style={{ paddingLeft: 18 }}>
          <li>Export below: daily bars, trades, backtest rows and the trainer script go to the Drive folder.</li>
          <li>On Colab (GPU runtime): <code>from google.colab import drive; drive.mount('/content/drive')</code> then
            <code>!python "/content/drive/MyDrive/antigravity_workspace/nexus_masterai/MASTER_AI_Colab.py"</code></li>
          <li>It writes <code>signals/signals_latest.json</code> with out-of-sample metrics; the COLAB_NN agent trades it only if AUC ≥ 0.52 and the file is under 4 days old.</li>
        </ol>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="chip on" onClick={async () => { const r = await control("export_colab"); setMsg(r.ok ? `Exported to ${r.dir}` : r.error); }}>Export training data to Drive</button>
          <button className="chip" disabled={co.long_export?.state === "running"} title="Every board stock (~925) and NIFTY / India VIX, daily since 2010; the trainer uses it automatically"
            onClick={async () => { const r = await control("export_long"); setMsg(r.ok ? "Long export started (about 10-15 minutes)" : r.error); }}>Long export: all stocks since 2010</button>
        </div>
        {co.long_export && co.long_export.state !== "never" && (() => { const L = co.long_export; return (
          <div className="note" style={{ marginTop: 6 }}>Long export: <b className={L.state === "done" ? "up" : L.state === "failed" ? "dn" : ""}>{L.state}</b>
            {L.total ? ` ${L.done}/${L.total}` : ""}{L.errors ? ` · ${L.errors} errors` : ""}
            {L.state === "done" ? ` · ${L.stocks} stocks, median ${L.median_bars} sessions, ${L.over_10y} with 10+ years (${when(L.finished)})` : ""}
            {L.last_error ? ` · last error: ${L.last_error}` : ""}</div>); })()}
      </div>
      <div className="card">
        <h3>LLM CIO (Claude) <small>optional · read-only tools · can only reduce risk</small></h3>
        <div className="note">{data.llm?.configured ? <><span className="tag up">configured</span> model {data.llm.model} · {data.llm.enabled ? "enabled" : "disabled (turn on in Controls)"}</> : <><span className="tag dn">not configured</span> {data.llm?.note}</>}</div>
        {data.llm?.last && <div className="note" style={{ whiteSpace: "pre-wrap", marginTop: 6 }}><b>{data.llm.last.day}:</b> {data.llm.last.memo}</div>}
      </div>
      <div className="card">
        <h3>Agent posteriors <small>Beta win rate + NIG mean R (Thompson)</small></h3>
        <table className="mt"><thead><tr><th>Agent</th><th className="r">Live n</th><th className="r">P(win)</th><th className="r">Mean R</th><th className="r">P(edge&gt;0)</th><th className="r">Lab weight</th></tr></thead>
          <tbody>{Object.entries(data.posteriors ?? {}).map(([a, p]: [string, Any]) => <tr key={a}><td>{a}</td><td className="r">{p.live_n}</td><td className="r">{p1(p.p_post)}</td><td className="r">{f(p.mean_r, 3)}</td><td className="r">{p1(p.p_edge, 0)}</td><td className="r">{f(p.lab_weight, 3)}</td></tr>)}</tbody></table>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ research
function Research() {
  const [q, setQ] = useState("");
  const [qq, setQQ] = useState("");
  useEffect(() => { const id = window.setTimeout(() => setQQ(q), 300); return () => window.clearTimeout(id); }, [q]);
  const { data } = useM(`research?q=${encodeURIComponent(qq)}`, 60000);
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
      <div className="card">
        <h3>Knowledge & journal search <small>BM25 over {data?.docs ?? 0} documents: Hull-chapter method cards, agent cards, every closed trade's note</small></h3>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. delta hedging band, iron condor stop, cost of carry, VaR backtest…"
          style={{ width: "100%", padding: "7px 10px", background: "var(--panel2)", border: "1px solid var(--line2)", borderRadius: 8, marginBottom: 8 }} />
        {(data?.results ?? []).map((r: Any, i: number) => (
          <div key={i} className="kv" style={{ flexDirection: "column", alignItems: "flex-start", gap: 2 }}>
            <div><span className="tag">{r.kind}</span> <b className="strong">{r.title}</b> <small className="muted">{r.src} · score {r.score}</small>{r.outcome != null && <span className={sg(r.outcome)}> · {sinr(r.outcome)}</span>}</div>
            <div style={{ color: "var(--text)" }}>{r.text}</div>
          </div>))}
        {qq && !(data?.results ?? []).length && <div className="empty">Nothing matches.</div>}
      </div>
      <div className="card">
        <h3>Daily memos <small>automatic report after each close{data?.memos?.some((m: Any) => m.kind === "llm") ? " + LLM CIO" : ""}</small></h3>
        {(data?.memos ?? []).map((m: Any, i: number) => <div key={i} className="kv" style={{ flexDirection: "column", alignItems: "flex-start" }}><b className="strong">{m.day} <span className="tag">{m.kind}</span></b><div style={{ whiteSpace: "pre-wrap", color: "var(--text)" }}>{m.text}</div></div>)}
        {!(data?.memos ?? []).length && <div className="empty">The first memo is written after today's close.</div>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ controls
function Controls({ st }: { st: Any }) {
  const [msg, setMsg] = useState("");
  const [confirmTxt, setConfirm] = useState("");
  const s = st?.trading?.settings ?? {};
  const act = async (a: string, b: Any = {}) => { const r = await control(a, b); setMsg(r.ok ? `${a}: done` : `${a}: ${r.error}`); };
  const halt = st?.trading?.halt ?? {};
  const llmOk = st?.llm?.configured;
  return (
    <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
      <div className="card">
        <h3>Trading</h3>
        <div className="note">Status: <b className={st?.trading?.allowed ? "up" : "dn"}>{st?.trading?.allowed ? "trading" : st?.trading?.why}</b>
          {halt.day_loss ? " · daily loss stop hit today" : ""}{halt.drawdown ? " · drawdown halt" : ""}{halt.manual ? " · kill switch" : ""}</div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
          <button className="chip on" onClick={() => act("resume")}>▶ Resume</button>
          <button className="chip" onClick={() => act("pause")}>⏸ Pause new trades</button>
          <button className="chip" onClick={() => act("flatten_intraday")}>Flatten intraday</button>
          <button className="chip" style={{ borderColor: "var(--dn)", color: "var(--dn)" }} onClick={() => { if (confirm("Kill switch: close every paper position at market and stop trading?")) act("kill"); }}>■ Kill switch</button>
        </div>
      </div>
      <div className="card">
        <h3>Hedging engine <small>Hull ch 3 and 19</small></h3>
        <div className="kv"><span>Beta hedge with NIFTY futures</span><div className="seg sm">{(["auto", "off"] as const).map((v) => <button key={v} className={s.hedge_beta === v ? "on" : ""} onClick={() => act("settings", { hedge_beta: v })}>{v}</button>)}</div></div>
        <div className="kv"><span>Beta band (share of NAV left unhedged)</span><div className="seg sm">{[0.1, 0.2, 0.3, 0.5].map((v) => <button key={v} className={Math.abs((s.beta_band ?? 0.3) - v) < 1e-9 ? "on" : ""} onClick={() => act("settings", { beta_band: v })}>{v * 100}%</button>)}</div></div>
        <div className="kv"><span>Delta-hedge options books</span><div className="seg sm">{[true, false].map((v) => <button key={String(v)} className={s.hedge_delta === v ? "on" : ""} onClick={() => act("settings", { hedge_delta: v })}>{v ? "on" : "off"}</button>)}</div></div>
      </div>
      <div className="card">
        <h3>LLM CIO</h3>
        <div className="kv"><span>Review after the close (max 2 a day)</span><div className="seg sm">{[true, false].map((v) => <button key={String(v)} disabled={!llmOk} className={!!s.llm === v ? "on" : ""} onClick={() => act("settings", { llm: v })}>{v ? "on" : "off"}</button>)}</div></div>
        <button className="chip" disabled={!llmOk} onClick={() => act("llm_review")}>Run a review now</button>
        {!llmOk && <div className="note">{st?.llm?.note}</div>}
        {st?.llm_directive?.risk_multiplier != null && <div className="note">Active directive for {st.llm_directive.for_day}: risk × {f(st.llm_directive.risk_multiplier)}, paused {JSON.stringify(st.llm_directive.pause_agents)}</div>}
      </div>
      <div className="card">
        <h3>Reset the paper fund</h3>
        <div className="note">Deletes every paper trade, fill, NAV point, journal note and memo, the shadow book and the order log, and restarts at ₹50,00,000
          with licences reset from the backtest. Backtest results are kept.</div>
        <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
          <input value={confirmTxt} onChange={(e) => setConfirm(e.target.value)} placeholder="type RESET" style={{ padding: "4px 8px", background: "var(--panel2)", border: "1px solid var(--line2)", borderRadius: 6 }} />
          <button className="chip" disabled={confirmTxt !== "RESET"} onClick={() => { act("reset", { confirm: confirmTxt }); setConfirm(""); }}>Reset</button>
        </div>
      </div>
      {msg && <div className="note">{msg}</div>}
      <ErrorsCard st={st} />
    </div>
  );
}

function ErrorsCard({ st }: { st: Any }) {
  const errs = useMemo(() => [...(st?.errors ?? []), ...((st?.last_scan?.errors ?? []).map((e: string) => ({ ts: st.last_scan.ts, error: e })))], [st]);
  if (!errs.length) return null;
  return <div className="card"><h3>Recent engine errors</h3>{errs.map((e: Any, i: number) => <div key={i} className="note">{when(e.ts)} · {e.error}</div>)}</div>;
}

// ------------------------------------------------------------------ evidence (review 2026-12-18)
function Evidence() {
  const { data } = useM(`evidence`, 30000);
  const [all, setAll] = useState(false);
  if (!data) return <div className="empty">Loading the evidence…</div>;
  const T = data.fund?.tear ?? {};
  const L = data.ledger ?? {};
  const order: Record<string, number> = { LIVE: 0, PROBATION: 1, SHADOW: 2, BENCHED: 3 };
  const rows = (data.agents as Any[]).filter((a) => all || a.n > 0 || a.lic === "LIVE" || a.lic === "PROBATION")
    .sort((a, b) => (order[a.lic] - order[b.lic]) || b.n - a.n || a.id.localeCompare(b.id));
  const led = (k: string) => { const x = L[k] ?? {}; return x.ok == null ? "—" : x.ok ? "reconciled" : "BREAK"; };
  return (
    <>
      <div className="stats">
        <Stat label="Sessions recorded" value={data.fund?.days ?? 0} sub={data.fund?.first ? `since ${data.fund.first}` : "daily NAV"} />
        <Stat label="Sharpe (annualised)" value={f(T.sharpe)} cls={sg(T.sharpe)} sub={T.psr != null ? `P(true Sharpe > 0) ${p1(T.psr, 0)} · needs ${T.min_trl ?? "—"} days for 95%` : "needs 3+ sessions"} />
        <Stat label="Max drawdown" value={p1(T.max_dd, 2)} sub={T.underwater_now != null ? `now ${p1(T.underwater_now, 2)} below peak` : ""} />
        <Stat label="Beta to NIFTY" value={f(T.beta)} sub={T.alpha_ann != null ? `alpha ${p1(T.alpha_ann, 1)} a year, t ${f(T.alpha_t, 1)}` : "needs NIFTY closes for every day"} />
        <Stat label="Mean return = 0?" value={T.sign_flip_p != null ? `p ${f(T.sign_flip_p, 3)}` : "—"} sub={T.nw_t != null ? `sign-flip test · Newey-West t ${f(T.nw_t, 2)}` : "sign-flip permutation test"} />
        <Stat label="Ledgers" value={`${led("live")} / ${led("shadow")}`} cls={L.live?.ok === false || L.shadow?.ok === false ? "dn" : "up"} sub={`${L.live?.n_fills ?? 0} live + ${L.shadow?.n_fills ?? 0} shadow fills replayed`} />
      </div>
      <div className="note" style={{ marginBottom: 8 }}>
        {data.fund?.note}. A few weeks of paper P&L cannot tell skill from luck: read P(true Sharpe &gt; 0) and the days it still needs, not the Sharpe itself.
        The beta line splits the fund's return into the part NIFTY explains and alpha; a fund that only made money because the market rose has beta, not skill.
      </div>
      <div className="card">
        <h3>Licence evidence <small>always-valid bars at family level {f(data.alpha_probation)} (shadow → probation) and {f(data.alpha_live)} (→ live, and the kill) split across {data.family} agents</small>
          <span style={{ flex: 1 }} /><button className="chip" onClick={() => setAll(!all)}>{all ? "Only agents with a record" : `All ${data.agents.length} agents`}</button></h3>
        {rows.length ? <table className="mt">
          <thead><tr><th>Agent</th><th>Licence</th><th>Book</th><th className="r">Trades</th><th className="r">Sessions</th><th className="r">Mean R</th>
            <th className="r" title="Summed (clipped) R of the trades under this licence vs the always-valid bar it must clear to move up; then the same on session sums">Promotion: sum / bar</th>
            <th className="r" title="Summed session R vs the losing-side bar; below it the agent is retired to shadow">Kill: sum / bar</th>
            <th className="r" title="Probabilistic Sharpe ratio: P(true per-trade Sharpe > 0) given skew and kurtosis">PSR</th>
            <th className="r" title="Minimum track record length: trades needed for 95% confidence that the Sharpe is above zero at the current estimate">Min trades</th>
            <th className="r" title="One-sided CUSUM against a +0.05R mean: display only (the kill rule is the always-valid bar)">CUSUM</th></tr></thead>
          <tbody>{rows.map((a) => (
            <tr key={a.id}><td><b className="strong">{a.id}</b></td><td><LicTag lic={a.lic} /></td><td><small>{a.book}</small></td><td className="r">{a.n}</td><td className="r">{a.sessions}</td>
              <td className={`r ${sg(a.mean_r)}`}>{f(a.mean_r, 3)}</td>
              <td className="r">{a.next ? <>{a.promote_pass ? <span className="tag up">clears</span> : null} {f(a.promote_sum, 1)} / {a.promote_need == null ? "—" : f(a.promote_need, 1)}
                {a.promote_need_s != null && <><br /><small className="muted">sessions {f(a.promote_sum_s, 1)} / {f(a.promote_need_s, 1)}</small></>}</> : <small className="muted">top licence</small>}</td>
              <td className="r">{a.kill_need != null ? <>{a.kill ? <span className="tag dn">retire</span> : null} {f(a.kill_sum, 1)} / {f(a.kill_need, 1)}</> : <small className="muted">{a.lic === "SHADOW" ? "no capital" : "—"}</small>}</td>
              <td className="r">{p1(a.psr, 0)}</td><td className="r">{a.min_trl == null ? "—" : Math.ceil(a.min_trl)}</td>
              <td className="r">{a.cusum ? <span className={a.cusum.alarm ? "dn" : ""} title={`statistic ${f(a.cusum.s, 2)} vs limit ${f(a.cusum.limit, 2)}`}>{a.cusum.alarm ? "alarm" : `${f(a.cusum.s, 1)} / ${f(a.cusum.limit, 1)}`}</span> : "—"}</td></tr>))}</tbody></table>
          : <div className="empty">No agent has a record under its current licence yet. Use “All agents” to see every row.</div>}
        <div className="note" style={{ marginTop: 6 }}>
          The bars come from a normal-mixture boundary that stays valid however often it is checked (Robbins; Howard et al. 2021), so reviewing after every
          close cannot promote a lucky run. Trades on the same day are one bet on that day, so promotion must also clear the bar on session sums. R is clipped
          to ±5 per trade before summing. “—” means not enough trades for the statistic, never zero.
        </div>
      </div>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(420px, 1fr))", marginTop: 10 }}>
        <div className="card">
          <h3>Fund tear sheet <small>daily NAV returns · {T.n ?? 0} days</small></h3>
          {T.n >= 3 ? <table className="mt"><tbody>
            {([["Mean return, annualised", p1(T.mean_ann, 1)], ["Volatility, annualised", p1(T.vol_ann, 1)], ["Sortino", f(T.sortino)], ["Calmar", f(T.calmar)],
              ["Omega (threshold 0)", f(T.omega)], ["Tail ratio (95th / 5th pct)", f(T.tail_ratio)], ["Skew / kurtosis", `${f(T.skew)} / ${f(T.kurt, 1)}`],
              ["Ulcer index", f(T.ulcer, 4)], ["Longest time under water", T.longest_underwater == null ? "—" : `${T.longest_underwater} days`],
              ["Information ratio vs NIFTY", f(T.ir)], ["Tracking error", p1(T.tracking_error, 1)], ["Treynor", T.treynor == null ? "— (|beta| < 0.1)" : f(T.treynor, 3)],
              ["VaR 99%, Cornish-Fisher", T.var99_cf ? p1(T.var99_cf.var, 2) : "— (30+ days)"], ["VaR 99% / ES, historical", T.var99_hist ? `${p1(T.var99_hist.var, 2)} / ${p1(T.var99_hist.es, 2)}` : "— (30+ days)"],
            ] as [string, string][]).map(([k, v]) => <tr key={k}><td>{k}</td><td className="r">{v}</td></tr>)}
          </tbody></table> : <div className="empty">The tear sheet needs at least three sessions of NAV.</div>}
        </div>
        <div className="card">
          <h3>Ledger reconciliation <small>every fill replayed from the corpus; SHA-256 chain sealed at each day roll</small></h3>
          <table className="mt"><thead><tr><th>Book</th><th>Status</th><th className="r">Fills</th><th className="r">Cash (book)</th><th className="r">Cash (replay)</th><th className="r">Difference</th><th>Head</th></tr></thead>
            <tbody>{(["live", "shadow"] as const).map((k) => { const x = L[k] ?? {}; return (
              <tr key={k}><td>{k}</td><td>{x.ok == null ? "—" : <span className={`tag ${x.ok ? "up" : "dn"}`}>{x.ok ? "OK" : "BREAK"}</span>}</td><td className="r" title={x.error ?? ""}>{x.n_fills ?? (x.error ? "error" : "—")}</td>
                <td className="r">{inr(x.cash_book)}</td><td className="r">{inr(x.cash_replay)}</td><td className="r">{f(x.cash_diff, 2)}</td><td><small className="muted">{x.head ? `${String(x.head).slice(0, 12)}…` : "—"}</small></td></tr>); })}</tbody></table>
          {(L.breaks ?? []).length > 0 && <div className="note dn">Breaks: {(L.breaks as Any[]).map((b) => JSON.stringify(b)).join(" · ")}</div>}
          <div className="note">Seals (newest last): {(L.seals ?? []).length ? (L.seals as Any[]).map((s) => `${s.day} ${s.live?.ok === false || s.shadow?.ok === false ? "BREAK" : "ok"} ${String(s.live?.head ?? "").slice(0, 8)}`).join(" · ") : "the first seal is written at the next IST day roll"}</div>
        </div>
        <div className="card">
          <h3>Learners at the family hurdle</h3>
          <div className="note">The RL trade gate must beat “keep every trade” with walk-forward t ≥ {f(data.rl?.gate_t, 2)} (2.0 Bonferroni-split across {data.family} agents),
            and a learned exit policy must beat the agent's own exits with paired t ≥ {f(data.rl?.exit_t, 2)} across the strategy library. Testing 23 learners at t 2 would
            adopt about one useless learner by luck.</div>
        </div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ strategy factory (stored run)
function Factory() {
  const { data } = useM(`factory`, 600000);
  const [uni, setUni] = useState<"fno" | "all">("fno");
  const [only, setOnly] = useState<"best" | "all" | "pass">("best");
  if (!data) return <div className="empty">Loading the factory run…</div>;
  if (!data.available) return <div className="empty">No stored factory run (docs/strategies/factory_2026-12-18.json is missing).</div>;
  const ref = data.run, U = ref[uni];
  const rowsAll = (U.rows as Any[]);
  const fams: string[] = [];
  rowsAll.forEach((r) => { if (!fams.includes(r.family)) fams.push(r.family); });
  const best = fams.map((fm) => { const av = rowsAll.filter((r) => r.family === fm && r.available); return av.length ? av.reduce((a, b) => ((b.t_nw ?? -99) > (a.t_nw ?? -99) ? b : a)) : rowsAll.find((r) => r.family === fm); });
  const rows = only === "best" ? best : only === "pass" ? rowsAll.filter((r) => r.verdict === "SHADOW CANDIDATE") : rowsAll;
  return (
    <>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg">{(["fno", "all"] as const).map((u) => <button key={u} className={uni === u ? "on" : ""} onClick={() => setUni(u)}>{u === "fno" ? `F&O names (${ref.fno.n_stocks})` : `All listed (${ref.all.n_stocks})`}</button>)}</div>
        <div className="seg">{(["best", "pass", "all"] as const).map((o) => <button key={o} className={only === o ? "on" : ""} onClick={() => setOnly(o)}>{o === "best" ? "Best per family" : o === "pass" ? "Passing" : "All variants"}</button>)}</div>
        <span className="sub">run {ref.ran} · {U.first} → {U.last}, {U.sessions} sessions · {U.n_trials} variants counted · hurdle t {f(U.hurdle_t, 2)} · costs {f(U.cost_oneway_bps?.futures, 1)} bp one way (futures)</span>
      </div>
      <div className="card" style={{ marginBottom: 10 }}>
        <h3>What this run found</h3>
        {(ref.findings ?? []).map((x: string, i: number) => <div key={i} className="note">• {x}</div>)}
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>Variant</th><th className="r" title="Mean daily return of the long/short book after costs">Net bp/day</th><th className="r">Newey-West t</th><th className="r">Sharpe</th><th className="r">Beta</th>
          <th className="r" title="Deflated Sharpe ratio across all 80 variants">DSR</th><th className="r" title="Probability of backtest overfitting within the family (CSCV)">PBO</th>
          <th className="r" title="t of the newest half of the sample">Latest-half t</th><th className="r" title="Mean after costs over the last 504 sessions">Last 2y</th>
          <th className="r" title="Mean after costs in the more liquid half of names">Liquid half</th><th className="r" title="Mean bp/day in the first and second half">Halves</th><th>Verdict</th></tr></thead>
        <tbody>{rows.map((r: Any) => (
          <tr key={r.id} title={r.why}><td><b>{r.id}</b></td>
            {r.available ? <>
              <td className={`r ${sg(r.mean_bps)}`}>{f(r.mean_bps, 2)}</td><td className="r">{f(r.t_nw, 2)}</td><td className="r">{f(r.sr_ann, 2)}</td><td className="r">{f(r.beta, 2)}</td>
              <td className="r">{f(r.dsr, 2)}</td><td className="r">{f(r.pbo_family, 2)}</td><td className="r">{f(r.t_recent, 2)}</td><td className={`r ${sg(r.mean_last_bps)}`}>{f(r.mean_last_bps, 2)}</td>
              <td className={`r ${sg(r.mean_liquid_bps)}`}>{f(r.mean_liquid_bps, 2)}</td><td className="r"><small>{r.halves_bps ? `${f(r.halves_bps[0], 1)} → ${f(r.halves_bps[1], 1)}` : "—"}</small></td>
              <td>{r.verdict === "SHADOW CANDIDATE" ? <span className="tag up">candidate</span> : <small className="dn">{r.why}</small>}</td>
            </> : <td colSpan={11}><small className="muted">no data: {r.needs}</small></td>}</tr>))}</tbody></table></div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Read these before trusting any row</h3>
        {(ref.caveats ?? []).map((c: string, i: number) => <div key={i} className="note">• {c}</div>)}
        <div className="note">• Gates: t ≥ the hurdle, DSR ≥ 0.95, family PBO &lt; 0.5, |beta| ≤ 0.2, positive after costs, latest-half t ≥ 2, positive after costs in the last 504 sessions and in the more liquid half of names. A candidate earns a shadow agent, not capital.</div>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ methods triage (owner's vocabulary, 2026-12-18)
const ST_CLS: Record<string, string> = { BUILT: "up", ADDED: "up", TESTED: "", ROADMAP: "", DISCARD: "dn" };
const LIST_NAME: Record<string, string> = { B1: "Blueprint: finance", B2: "Blueprint: AI/tech", S1: "Stock market 1-100", S2: "Stock market 101-250", S3: "Portfolio & risk" };
function Methods() {
  const { data } = useM(`methods`, 600000);
  const [st, setSt] = useState<string>("");
  const [ls, setLs] = useState<string>("");
  const [q, setQ] = useState("");
  const rows = useMemo(() => {
    const all = (data?.rows ?? []) as Any[];
    const qq = q.trim().toLowerCase();
    return all.filter((r) => (!st || r.status === st) && (!ls || r.id.startsWith(ls))
      && (!qq || `${r.term} ${r.why} ${r.result ?? ""} ${r.section ?? ""}`.toLowerCase().includes(qq)));
  }, [data, st, ls, q]);
  if (!data) return <div className="empty">Loading the methods triage…</div>;
  const c = data.counts ?? {};
  return (
    <>
      <div className="stats">
        {(data.statuses as string[]).map((s) => <Stat key={s} label={s} value={c[s] ?? 0} cls={ST_CLS[s]} sub={{ BUILT: "in the code before the review", ADDED: "built in the review, with tests", TESTED: "run on Indian data", ROADMAP: "useful, blocked by data", DISCARD: "does not help this fund" }[s]} />)}
      </div>
      <div className="note" style={{ marginBottom: 8 }}>
        Every concept from the owner's three lists ({data.n} terms) with one verdict for this fund: a ₹50 L paper book on NSE equities and F&O, deciding every 20 s to 5 min through a retail API.
        A concept earns its place only if it protects the record from luck, makes fills and costs more realistic, measures risk better, or tests a published effect on data the fund has.
        “Built” claims link to the file and symbol (a test checks each one exists); “tested” rows read their numbers from the stored factory run{data.factory_ref ? ` (${data.factory_ref.file})` : ""}.
      </div>
      <div className="h1" style={{ marginTop: 0 }}>
        <div className="seg"><button className={!st ? "on" : ""} onClick={() => setSt("")}>All</button>{(data.statuses as string[]).map((s) => <button key={s} className={st === s ? "on" : ""} onClick={() => setSt(s)}>{s}</button>)}</div>
        <div className="seg"><button className={!ls ? "on" : ""} onClick={() => setLs("")}>Every list</button>{Object.entries(LIST_NAME).map(([k, v]) => <button key={k} className={ls === k ? "on" : ""} onClick={() => setLs(k)}>{v}</button>)}</div>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="search terms and reasons"
          style={{ padding: "4px 8px", background: "var(--panel2)", border: "1px solid var(--line2)", borderRadius: 6, color: "var(--text)", minWidth: 220 }} />
        <span className="sub">{rows.length} shown</span>
      </div>
      <div className="card"><table className="mt">
        <thead><tr><th>#</th><th>Concept</th><th>Verdict</th><th>Why, for this fund</th><th>Where</th></tr></thead>
        <tbody>{rows.map((r: Any) => (
          <tr key={r.id}><td><small className="muted">{r.id}</small></td><td style={{ maxWidth: 260 }}><b className="strong">{r.term}</b>{r.section ? <><br /><small className="muted">{r.section}</small></> : null}</td>
            <td><span className={`tag ${ST_CLS[r.status] ?? ""}`}>{r.status}</span></td>
            <td style={{ maxWidth: 620 }}><small>{r.why}</small>{r.result && <div className="note" style={{ marginTop: 2 }}>{r.result}</div>}</td>
            <td style={{ maxWidth: 280 }}>{(r.where as string[]).map((w) => <div key={w}><small className="muted" style={{ fontFamily: "var(--mono, monospace)" }}>{w.replace("services/api/nexus/", "")}</small></div>)}</td></tr>))}</tbody></table>
        {!rows.length && <div className="empty">Nothing matches.</div>}</div>
    </>
  );
}
