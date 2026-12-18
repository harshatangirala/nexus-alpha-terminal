import { useMemo, useState } from "react";
import { api, post, qs } from "../api/http";
import type { LabOut, VolOut } from "../api/types";
import { Empty, PanelHeader } from "../components";
import { usePoll } from "../hooks";
import { fmtClock } from "../lib/format";
import { useTerminal } from "../store";
import { inr, Spark } from "./Desk";

/** Live evaluation: how the allocator is learning from paper outcomes. */
export function LabPanel() {
  const { data, error } = usePoll(() => api<LabOut>("/api/v1/lab"), 10_000, []);
  const history = useMemo(() => {
    const by: Record<string, number[]> = {};
    for (const a of [...(data?.allocations ?? [])].reverse()) (by[a.strategy] ??= []).push(a.weight);
    return by;
  }, [data]);
  if (!data) return <div className="panel" data-testid="lab-panel"><Empty title={error ? "Research lab unavailable" : "Loading…"} detail={error} /></div>;
  const ids = Object.keys(data.state).length ? Object.keys(data.state) : Object.keys(history);
  return (
    <div className="panel lab" data-testid="lab-panel">
      <div className="lab-intro small">
        <b>How the learning loop works.</b> Every closed paper trade is scored in R (net profit divided by the risk taken). Each evening a
        Thompson-sampling allocator updates a sceptical Bayesian estimate of each strategy's edge (older trades fade with a 60-trade half-life),
        then scales next day's risk per trade between 0.25x and your maximum. Strategies with P(edge &gt; 0) below 10% after 30 trades are
        suspended to shadow trading; they come back if their shadow results recover. Your capital and loss limits are never changed by it.
        Market regime now: <b>{data.regime.label}</b>.
      </div>
      <PanelHeader title="Allocator state" />
      <div className="table">
        <div className="tr thead"><span className="th">Strategy</span><span className="th">Status</span><span className="th r">Multiplier</span><span className="th r">Trades</span>
          <span className="th r">Mean R</span><span className="th">P(edge &gt; 0)</span><span className="th">Multiplier history</span></div>
        {ids.map((id) => {
          const s = data.state[id];
          const p = s?.p_positive ?? null;
          return (
            <div key={id} className="tr" role="row">
              <span className="td"><b>{id}</b></span>
              <span className="td"><span className={`st st-${(s?.status ?? "active").toLowerCase()}`}>{(s?.status ?? "ACTIVE").toLowerCase()}</span></span>
              <span className="td r num">{s ? `${s.multiplier.toFixed(2)}x` : "1.00x"}</span>
              <span className="td r num">{s?.n ?? 0}</span>
              <span className="td r num">{s?.mean_r !== undefined ? `${s.mean_r >= 0 ? "+" : ""}${s.mean_r.toFixed(3)}` : "-"}</span>
              <span className="td"><span className="pbar" title={p === null ? "no estimate yet" : `${(100 * p).toFixed(0)}%`}><span style={{ width: `${100 * (p ?? 0.5)}%` }} className={p !== null && p < 0.3 ? "bad" : p !== null && p > 0.7 ? "good" : ""} /></span></span>
              <span className="td"><Spark points={history[id] ?? []} width={140} height={22} /></span>
            </div>
          );
        })}
        {!ids.length && <Empty title="No allocator decisions yet" detail="The first decision is made after the first market close with the engine running." />}
      </div>
      <div className="two-col">
        <div>
          <PanelHeader title="Feedback: latest closed trades" />
          <div className="table">
            {data.feedback.slice(0, 40).map((f) => {
              let ctx = "";
              try { ctx = JSON.parse(f.context_json).ctx ?? ""; } catch { /* */ }
              return (
                <div key={f.id} className={`tr ${f.shadow ? "shadow" : ""}`}>
                  <span className="td"><b>{f.symbol}</b> <span className="muted small">{f.strategy}</span></span>
                  <span className="td small muted">{ctx}</span>
                  <span className="td small">{f.exit_reason}</span>
                  <span className="td r num"><span className={f.net_pnl >= 0 ? "up" : "down"}>{inr(f.net_pnl)}</span></span>
                  <span className="td r num">{f.r_mult >= 0 ? "+" : ""}{f.r_mult?.toFixed(2)}R</span>
                </div>
              );
            })}
            {!data.feedback.length && <Empty title="No feedback yet" detail="Closed paper trades appear here and feed the allocator." />}
          </div>
        </div>
        <div>
          <PanelHeader title="Learning and engine events" />
          <div className="log">{data.events.slice(0, 60).map((e, i) => <div key={i} className={`log-row k-${e.kind}`}><span className="muted num">{fmtClock(e.ts, "Asia/Kolkata")}</span> {e.text}</div>)}</div>
        </div>
      </div>
    </div>
  );
}

type Rec = { action: string; evidence: string };
type Reg = { loaded: boolean; path: string; note?: string; run?: string; created?: string; mode?: string;
  champions?: { name: string; family: string; excess_ann: number; t_nw: number; sharpe: number }[];
  desk_recommendations?: Record<string, Rec>;
  risk_model?: { rv_r2_model: number; rv_r2_trailing_vol: number; dd_auc_model: number; dd_auc_trailing_vol: number; useful: boolean } | null;
  allocators?: { ppo?: { sharpe_diff_vs_ew: [number, number, number]; test_window: string[] } };
  survivorship_check?: Record<string, { ic_survivors_only: number; ic_point_in_time_universe: number }>;
  oos_window?: string[]; n_trials_cumulative?: number; [k: string]: unknown };

export function ModelsPanel() {
  const { data, refresh } = usePoll(() => api<LabOut>("/api/v1/lab"), 30_000, []);
  const [msg, setMsg] = useState<string | null>(null);
  const reg = data?.registry as Reg | undefined;
  const apply = async () => {
    if (!confirm("Suspend (shadow-trade) the desk strategies that the Colab history says lose? Nothing is promoted.")) return;
    try {
      const r = await post<{ suspended: string[]; candidates: string[] }>("/api/v1/strategies/apply-registry", {});
      setMsg(`Suspended: ${r.suspended.join(", ") || "none"}. Candidates (not promoted): ${r.candidates.join(", ") || "none"}.`);
      refresh();
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <div className="panel" data-testid="models-panel">
      <PanelHeader title="Colab engine results" right={reg?.loaded ? <span className="muted small">{reg.run} · {reg.mode} · {reg.created}</span> : undefined} />
      <div className="pad small">
        {!reg && <Empty title="Loading…" />}
        {reg && !reg.loaded && <><p>{reg.note}</p><p className="muted">Expected: <code>{reg.path}</code></p></>}
        {reg?.loaded && (
          <>
            <p className="muted">Source: <code>{reg.path}</code> · out-of-sample {reg.oos_window?.join(" to ")} · {reg.n_trials_cumulative} trials counted</p>
            <h4>Champions</h4>
            {reg.champions?.length ? (
              <div className="table">{reg.champions.map((c) => <div key={c.name} className="tr"><span className="td"><b>{c.name}</b></span><span className="td">{c.family}</span>
                <span className="td r num">{(100 * c.excess_ann).toFixed(1)}%/yr</span><span className="td r num">t {c.t_nw?.toFixed(2)}</span></div>)}</div>
            ) : <p>None: nothing survived every gate. Keep paper trading; do not trade money on these models.</p>}
            {reg.risk_model && <><h4>Risk model (volatility / drawdown)</h4>
              <p>Volatility R² {reg.risk_model.rv_r2_model.toFixed(3)} vs baseline {reg.risk_model.rv_r2_trailing_vol.toFixed(3)}; drawdown AUC {reg.risk_model.dd_auc_model.toFixed(3)} vs {reg.risk_model.dd_auc_trailing_vol.toFixed(3)} → {reg.risk_model.useful ? "useful, saved" : "not better than the baseline"}</p></>}
            {reg.allocators?.ppo && <p>PPO allocator vs equal weight ({reg.allocators.ppo.test_window.join(" to ")}): Sharpe {reg.allocators.ppo.sharpe_diff_vs_ew[0] >= 0 ? "+" : ""}{reg.allocators.ppo.sharpe_diff_vs_ew[0].toFixed(2)} [{reg.allocators.ppo.sharpe_diff_vs_ew[1].toFixed(2)}, {reg.allocators.ppo.sharpe_diff_vs_ew[2].toFixed(2)}]</p>}
            <h4>What history says about the live desk</h4>
            <div className="table">{Object.entries(reg.desk_recommendations ?? {}).map(([k, r]) => (
              <div key={k} className="tr"><span className="td"><b>{k}</b></span><span className="td"><span className={`verdict ${r.action === "SUSPEND" ? "v-bad" : r.action === "CANDIDATE" ? "v-good" : "v-none"}`}>{r.action.toLowerCase().replace("_", " ")}</span></span>
                <span className="td small muted">{r.evidence}</span></div>))}</div>
            <div className="owner-actions" style={{ marginTop: 8 }}>
              <button type="button" className="btn primary" onClick={apply} disabled={!Object.values(reg.desk_recommendations ?? {}).some((r) => r.action === "SUSPEND")}>Apply history to the live desk</button>
            </div>
            {msg && <p>{msg}</p>}
            <details><summary>Full registry</summary><pre className="registry">{JSON.stringify(reg, null, 1).slice(0, 8000)}</pre></details>
          </>
        )}
      </div>
    </div>
  );
}

/** Options volatility cockpit: implied vs forecast realised volatility and the short-volatility gate. */
export function VolPanel() {
  const key = useTerminal((s) => s.options.key);
  const { data, error } = usePoll(() => api<VolOut>(`/api/v1/options/vol?${qs({ key })}`), 30_000, [key]);
  if (!data) return <div className="panel" data-testid="vol-panel"><Empty title={error ? "Volatility data unavailable" : "Loading volatility…"} detail={error} /></div>;
  const f1 = (v: number | null | undefined, s = "%") => (v === null || v === undefined ? "-" : `${v.toFixed(1)}${s}`);
  return (
    <div className="panel" data-testid="vol-panel">
      <PanelHeader title={`${data.symbol} volatility`} right={<span className="muted small">front expiry {data.front_expiry ?? "-"} · {data.dte?.toFixed(1) ?? "-"} days</span>} />
      <div className="vol-grid">
        <div className="kcard"><div className="kcard-title">ATM implied vol</div><div className="kcard-big num">{f1(data.term[0]?.atm_iv)}</div><div className="muted small">front month</div></div>
        <div className="kcard"><div className="kcard-title">HAR forecast to expiry</div><div className="kcard-big num">{f1(data.har_vol)}</div><div className="muted small">{data.har_horizon_sessions ?? "-"} sessions ahead</div></div>
        <div className="kcard"><div className="kcard-title">Volatility premium</div><div className={`kcard-big num ${data.vrp !== null && data.vrp > 0 ? "up" : "down"}`}>{data.vrp === null ? "-" : `${data.vrp >= 0 ? "+" : ""}${data.vrp.toFixed(1)} pts`}</div><div className="muted small">implied minus forecast</div></div>
        <div className="kcard"><div className="kcard-title">Realised (20 days)</div><div className="kcard-big num">{f1(data.rv20_cc)}</div><div className="muted small">Garman-Klass {f1(data.rv20_gk)}</div></div>
        <div className="kcard"><div className="kcard-title">India VIX</div><div className="kcard-big num">{data.india_vix?.toFixed(2) ?? "-"}</div><div className="muted small">skew {data.skew === null ? "-" : `${data.skew.toFixed(1)} pts`} · PCR {data.pcr_oi?.toFixed(2) ?? "-"}</div></div>
      </div>
      <div className="two-col">
        <div>
          <PanelHeader title="Term structure (ATM IV)" />
          <div className="table">{data.term.map((t) => <div key={t.expiry} className="tr"><span className="td">{t.expiry}</span><span className="td r num">{t.dte?.toFixed(1)} d</span><span className="td r num">{f1(t.atm_iv)}</span></div>)}</div>
        </div>
        <div>
          <PanelHeader title="Short-volatility gate (study GX-IN-O1)" />
          <div className="table gate">{data.gate.map((g) => (
            <div key={g.name} className="tr"><span className="td">{g.ok === null ? "○" : g.ok ? "✔" : "✖"} {g.name}</span><span className="td small muted">{g.detail}</span></div>
          ))}</div>
        </div>
      </div>
      <div className="panel-foot"><span>{data.note}</span></div>
    </div>
  );
}
