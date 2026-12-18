import { useEffect, useState } from "react";
import { api, post } from "../api/http";
import type { ProviderHealth, StoreOverview } from "../api/types";
import { Empty, PanelHeader } from "../components";
import { usePoll } from "../hooks";
import { fmtClock } from "../lib/format";
import { useTerminal } from "../store";

const STATE_CLASS: Record<string, string> = {
  verified: "ok", simulated: "sim", configured: "info", documented: "muted", degraded: "warn",
  unauthorized: "bad", unavailable: "muted", unsupported: "muted",
};
const JOB_CLASS: Record<string, string> = { done: "ok", running: "info", queued: "info", failed: "bad", cancelled: "warn", interrupted: "warn" };

/** Local daily-candle store: coverage per universe and the backfill job queue. */
function StoreSection() {
  const toast = useTerminal((s) => s.toast);
  const [tick, setTick] = useState(0);
  const [fast, setFast] = useState(true);
  const { data, error } = usePoll(() => api<StoreOverview>("/api/v1/store"), fast ? 2000 : 15000, [tick]);
  useEffect(() => setFast(data?.running != null), [data?.running]);      // poll quickly only while a job runs
  if (!data) return error ? <Empty title="Store unavailable" detail={error} /> : null;
  const start = (universe: string) =>
    post(`/api/v1/backfill`, { universe }).then(() => setTick((t) => t + 1),
      (e: Error) => toast({ kind: "error", title: "Backfill not started", body: e.message }));
  const cancel = (id: number) => post(`/api/v1/backfill/${id}/cancel`, {}).then(() => setTick((t) => t + 1), () => undefined);
  return (
    <div data-testid="store-section">
      <div className="section-label">Daily-candle store <span className="muted">({data.source}; completed sessions only)</span></div>
      <div className="kv">
        <span>Stored</span><b className="num">{data.stats.keys.toLocaleString()} instruments · {data.stats.bars.toLocaleString()} bars</b>
        <span>Range</span><b className="num">{data.stats.first_day ?? "—"} → {data.stats.last_day ?? "—"}</b>
      </div>
      <div className="table store-unis">
        <div className="tr thead"><span className="th">Universe</span><span className="th r">Stored</span><span className="th" /></div>
        {data.universes.map((u) => (
          <div key={u.name} className="tr">
            <span className="td">{u.label}</span>
            <span className="td r num">{u.stored.toLocaleString()} / {u.members.toLocaleString()}</span>
            <span className="td r"><button type="button" className="btn" disabled={data.running !== null || u.members === 0}
              onClick={() => start(u.name)} aria-label={`Backfill ${u.label}`}>Backfill</button></span>
          </div>
        ))}
      </div>
      {data.jobs.length > 0 && (
        <div className="table jobs">
          <div className="tr thead"><span className="th">Job</span><span className="th">State</span><span className="th">Progress</span><span className="th" /></div>
          {data.jobs.map((j) => {
            const n = j.done + j.failed + j.skipped;
            return (
              <div key={j.id} className="tr" title={j.error ?? undefined}>
                <span className="td">#{j.id} {j.params.universe}</span>
                <span className={`td state ${JOB_CLASS[j.state] ?? ""}`}>{j.state}</span>
                <span className="td"><span className="progress" role="progressbar" aria-valuenow={n} aria-valuemax={j.total} aria-label={`Job ${j.id} progress`}>
                  <span style={{ width: `${j.total ? (n / j.total) * 100 : 0}%` }} /></span>
                  <span className="num small"> {n}/{j.total}{j.failed ? ` · ${j.failed} failed` : ""}{j.skipped ? ` · ${j.skipped} up to date` : ""}</span></span>
                <span className="td r">{data.running === j.id && <button type="button" className="btn" onClick={() => cancel(j.id)}>Cancel</button>}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function HealthPanel() {
  const { data, error } = usePoll(() => api<ProviderHealth>("/api/v1/providers/health"), 3000, []);
  if (!data) return <div className="panel"><PanelHeader title="Data administration" />{error ? <Empty title="Backend unreachable" detail={error} /> : <Empty title="Loading…" />}</div>;
  const p = data.provider;
  const exp = p.token_expires_at ? new Date(p.token_expires_at) : null;
  const hoursLeft = exp ? (exp.getTime() - Date.now()) / 3.6e6 : null;
  return (
    <div className="panel" data-testid="health-panel">
      <PanelHeader right={<span className="muted">uptime {Math.round(data.uptime_s / 60)} min</span>} />
      <div className="scroll">
        <div className="kv">
          <span>Mode</span><b>{data.mode}</b>
          <span>Provider</span><b>{p.provider}</b>
          {p.simulated_clock && <><span>Simulated clock</span><b className="num">IN {fmtClock(p.simulated_clock.IN, "Asia/Kolkata")} · US {fmtClock(p.simulated_clock.US, "America/New_York")}</b></>}
          {p.provider === "dhan" && (
            <>
              <span>Credentials</span><b>{p.configured ? (p.auth_failed ? "rejected - re-authenticate" : "configured") : "not configured"}</b>
              <span>Token expiry</span>
              <b className={hoursLeft !== null && hoursLeft < 2 ? "warn" : ""}>{exp ? `${exp.toLocaleString("en-GB", { timeZone: "Asia/Kolkata" })} IST (${hoursLeft!.toFixed(1)} h)` : "unknown"}</b>
              {data.token && <><span>Auto-renew</span><b>{`on - renews below ${data.token.renews_when_hours_left} h`}
                {data.token.can_generate_after_expiry ? " · can re-login after expiry (PIN + TOTP set)" : " · re-login after expiry needs PIN + TOTP (top bar → Dhan)"}
                {data.token.last_success ? ` · last: ${data.token.last_method} ${fmtClock(data.token.last_success, "Asia/Kolkata", true)}` : ""}
                {data.token.last_error ? ` · last error: ${data.token.last_error}` : ""}</b></>}
              <span>India stream</span><b>{String((p.stream as Record<string, unknown> | undefined)?.state ?? "disabled")}</b>
              <span>US stream</span><b>{String((p.us_stream as Record<string, unknown> | undefined)?.state ?? "disabled")}</b>
            </>
          )}
          {data.sockets && <><span>Dhan WebSockets</span><b className="num">{data.sockets.held.length}/{data.sockets.limit} in use{data.sockets.held.length ? ` (${data.sockets.held.join(", ")})` : ""}
            {Object.keys(data.sockets.refused).length ? ` · refused: ${Object.keys(data.sockets.refused).join(", ")}` : ""}</b></>}
          {data.macro && <><span>Macro source</span><b>{data.macro.source === "demo" ? "simulated" : data.macro.fred_configured ? `FRED (${data.macro.calls} calls)` : "FRED_API_KEY not configured"}
            {data.macro.last_error ? ` · ${data.macro.last_error}` : ""}</b></>}
          <span>Hub</span><b className="num">{data.hub.active_keys} instruments · {data.hub.connections} sockets · {data.hub.polls} polls</b>
          <span>Last poll</span><b className="num">{data.hub.last_poll_ok ? fmtClock(data.hub.last_poll_ok, "Asia/Kolkata", true) : "-"}{data.hub.last_error ? ` · ${data.hub.last_error}` : ""}</b>
          <span>Catalog</span><b>{data.catalog.instruments.toLocaleString()} instruments ({data.catalog.status})</b>
          <span>Storage</span><b>{data.storage.engine} {data.storage.bytes ? `${(data.storage.bytes / 1024).toFixed(0)} KB` : ""}</b>
          <span>Alerts</span><b>{data.alerts.rules} rules · {data.alerts.listeners} listeners</b>
        </div>
        <StoreSection />
        {p.rate_limits && <pre className="mono small">{JSON.stringify(p.rate_limits, null, 1)}</pre>}
        <div className="table caps">
          <div className="tr thead"><span className="th">Capability</span><span className="th">State</span><span className="th">Documented limit</span></div>
          {data.capabilities.map((c) => (
            <div key={c.id} className="tr" title={c.error ?? c.note ?? undefined}>
              <span className="td">{c.label}{c.pro_only && <span className="pro">PRO</span>}</span>
              <span className={`td state ${STATE_CLASS[c.state] ?? ""}`}>{c.state}</span>
              <span className="td muted small">{c.limit}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
