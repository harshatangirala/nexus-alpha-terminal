import { useEffect, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, del, patch, post } from "../api/http";
import type { AlertCondition, AlertEvent, AlertRule, AlertRuleIn } from "../api/types";
import { Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { useInstrument, usePoll, useQuote } from "../hooks";
import { fmtClock, fmtPrice } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

const CONDITIONS: { value: AlertCondition; label: string }[] = [
  { value: "cross_above", label: "Crosses above" }, { value: "cross_below", label: "Crosses below" },
  { value: "price_above", label: "Price above" }, { value: "price_below", label: "Price below" },
  { value: "pct_change_above", label: "Day % change above" }, { value: "pct_change_below", label: "Day % change below" },
];
const label = (c: AlertCondition) => CONDITIONS.find((x) => x.value === c)?.label ?? c;

export function AlertsPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const version = useTerminal((s) => s.alertsVersion);
  const bump = useTerminal((s) => s.bumpAlerts);
  const toast = useTerminal((s) => s.toast);
  const mode = useTerminal((s) => s.mode);
  const inst = useInstrument(key);
  const quote = useQuote(key);
  const [view, setView] = useState<"inbox" | "rules" | "new">("inbox");
  const [cond, setCond] = useState<AlertCondition>("cross_above");
  const [threshold, setThreshold] = useState("");
  const [cooldown, setCooldown] = useState("300");
  const [repeat, setRepeat] = useState(false);
  const [sessionOnly, setSessionOnly] = useState(true);
  const rules = usePoll(() => api<AlertRule[]>("/api/v1/alerts"), 5000, [version]);
  const events = usePoll(() => api<AlertEvent[]>("/api/v1/alerts/events?limit=50"), 5000, [version]);

  useEffect(() => {
    if (quote?.last != null && threshold === "") setThreshold(String(Number(quote.last.toPrecision(6))));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quote?.last, key]);
  useEffect(() => setThreshold(""), [key]);

  const create = async () => {
    const thr = Number(threshold);
    if (!Number.isFinite(thr)) {
      toast({ kind: "error", title: "Threshold must be a number" });
      return;
    }
    const body: AlertRuleIn = { instrument_key: key, condition: cond, threshold: thr, cooldown_s: Math.max(0, Number(cooldown) || 0),
      repeat, hysteresis_pct: 0.2, session_only: sessionOnly };
    try {
      await post<AlertRule>("/api/v1/alerts", body);
      if ("Notification" in window && Notification.permission === "default") void Notification.requestPermission();
      toast({ kind: "info", title: `Alert created for ${inst?.symbol ?? key}`, body: `${label(cond)} ${thr}` });
      bump();
      setView("rules");
    } catch (e) {
      toast({ kind: "error", title: "Could not create alert", body: (e as Error).message });
    }
  };
  const unacked = events.data?.filter((e) => !e.acknowledged_at).length ?? 0;

  return (
    <div className="panel" data-testid="alerts-panel">
      <PanelHeader right={<span className="muted">notification-only · never places orders</span>}>
        <Segmented label="Alerts view" value={view} onChange={setView}
          options={[{ value: "inbox", label: `Inbox${unacked ? ` (${unacked})` : ""}` }, { value: "rules", label: `Rules (${rules.data?.length ?? 0})` }, { value: "new", label: "+ New" }]} />
      </PanelHeader>
      {mode === "DEMO" && <div className="notice">Demo mode: alerts evaluate simulated prices and are tagged SIMULATED.</div>}
      <div className="scroll">
        {view === "new" && (
          <form className="form" onSubmit={(e) => { e.preventDefault(); void create(); }} data-testid="alert-form">
            <div className="form-row"><span className="muted">Instrument</span><b>{inst?.symbol ?? key}</b>
              <span className="muted">last {fmtPrice(quote?.last, inst?.currency)}</span></div>
            <label className="form-row">Condition
              <select value={cond} onChange={(e) => setCond(e.target.value as AlertCondition)}>
                {CONDITIONS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
              </select>
            </label>
            <label className="form-row">Threshold {cond.startsWith("pct") ? "(%)" : `(${inst?.currency ?? ""})`}
              <input inputMode="decimal" value={threshold} onChange={(e) => setThreshold(e.target.value)} aria-label="Threshold" />
            </label>
            <label className="form-row">Cooldown (s)
              <input inputMode="numeric" value={cooldown} onChange={(e) => setCooldown(e.target.value)} />
            </label>
            <label className="form-row check"><input type="checkbox" checked={repeat} onChange={(e) => setRepeat(e.target.checked)} /> Repeat (re-arms after moving back through a 0.2% band)</label>
            <label className="form-row check"><input type="checkbox" checked={sessionOnly} onChange={(e) => setSessionOnly(e.target.checked)} /> Regular session only</label>
            <button type="submit" className="btn primary">Create alert</button>
          </form>
        )}
        {view === "rules" && (
          <>
            {rules.data?.length === 0 && <Empty title="No alert rules" detail="Use + New to create one for the selected instrument." />}
            {rules.data?.map((r) => (
              <div key={r.id} className={`rule ${r.enabled ? "" : "off"}`}>
                <div><b>{useTerminal.getState().instruments[r.instrument_key]?.symbol ?? r.instrument_key}</b> {label(r.condition)} <span className="num">{r.threshold}</span></div>
                <div className="muted small">
                  {r.enabled ? (r.state.armed ? "armed" : "waiting to re-arm") : "disabled"} · fired {r.state.fire_count}× · {r.repeat ? "repeat" : "once"} · cooldown {r.cooldown_s}s
                  {Object.keys(r.state.skips).length > 0 && ` · skipped: ${Object.entries(r.state.skips).map(([k, v]) => `${k} ${v}`).join(", ")}`}
                </div>
                <div className="rule-actions">
                  <button type="button" className="btn" onClick={() => patch(`/api/v1/alerts/${r.id}`, { enabled: !r.enabled }).then(bump)}>{r.enabled ? "Disable" : "Enable"}</button>
                  <button type="button" className="btn" onClick={() => del(`/api/v1/alerts/${r.id}`).then(bump)}>Delete</button>
                </div>
              </div>
            ))}
          </>
        )}
        {view === "inbox" && (
          <>
            {events.data?.length === 0 && <Empty title="No alerts fired yet" detail="Fired alerts land here and as toasts/desktop notifications." />}
            {events.data?.map((e) => (
              <div key={e.id} className={`event ${e.acknowledged_at ? "acked" : ""}`}>
                <div className="event-head">
                  <span className="num">{fmtClock(e.fired_at, "Asia/Kolkata", true)}</span>
                  {e.simulated && <StatusTag status="SIMULATED" compact />}
                  <b>{e.symbol}</b>
                </div>
                <div>{e.message}</div>
                {!e.acknowledged_at && (
                  <button type="button" className="btn" onClick={() => post(`/api/v1/alerts/events/${e.id}/ack`, {}).then(bump)}>Acknowledge</button>
                )}
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
