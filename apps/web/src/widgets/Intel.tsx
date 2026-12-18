import { useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, del, post } from "../api/http";
import { Empty, PanelHeader, Segmented } from "../components";
import { useInstrument, usePoll } from "../hooks";
import { useTerminal } from "../store";

const inr = (v: number | null | undefined) => (v == null ? "—" : `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
const sign = (v: number | null | undefined) => (v == null ? "" : v >= 0 ? "up" : "down");

// --------------------------------------------------------------- paper trading
interface PaperAcct {
  cash: number; market_value: number; equity: number; pnl: number; rules: string; mode: "PAPER";
  positions: { key: string; symbol: string; qty: string; avg_cost: string | null; last: number | null; value: number | null; unrealised: number | null; realised: number }[];
  orders: { id: number; created_at: string; key: string; side: string; type: string; qty: string; limit_price: string | null; stop_price: string | null;
    status: string; reason: string | null; fill_price: string | null; fees: string | null }[];
}
interface Journal { id: number; ts: string; order_id: number | null; text: string; tags: string | null }

export function PaperPanel(_props: IDockviewPanelProps) {
  const toast = useTerminal((s) => s.toast);
  const key = useTerminal((s) => s.selected.A);
  const inst = useInstrument(key);
  const [tick, setTick] = useState(0);
  const acct = usePoll(() => api<PaperAcct>("/api/v1/paper"), 3000, [tick]);
  const jr = usePoll(() => api<Journal[]>("/api/v1/journal"), 30_000, [tick]);
  const [f, setF] = useState({ side: "BUY", type: "MARKET", qty: "1", limit_price: "", stop_price: "" });
  const [note, setNote] = useState("");
  const refresh = () => setTick((t) => t + 1);
  const submit = () =>
    post<PaperAcct["orders"][number]>("/api/v1/paper/orders", { key, ...f, limit_price: f.limit_price || null, stop_price: f.stop_price || null })
      .then((o) => { toast({ kind: o.status === "REJECTED" ? "error" : "info", title: `Paper ${o.side} ${o.qty} ${inst?.symbol ?? ""}: ${o.status}`, body: o.reason ?? undefined }); refresh(); },
        (e: Error) => toast({ kind: "error", title: "Paper order rejected", body: e.message }));
  const a = acct.data;
  return (
    <div className="panel" data-testid="paper-panel">
      <PanelHeader title={<><span className="paper-badge">PAPER</span><span className="sym">{inst?.symbol ?? key.split(":").pop()}</span><span className="muted">simulated fills · no broker</span></>} />
      <div className="filters">
        <Segmented label="Paper side" value={f.side} onChange={(side) => setF({ ...f, side })} options={[{ value: "BUY", label: "Buy" }, { value: "SELL", label: "Sell" }]} />
        <Segmented label="Paper order type" value={f.type} onChange={(type) => setF({ ...f, type })} options={[{ value: "MARKET", label: "Market" }, { value: "LIMIT", label: "Limit" }, { value: "STOP", label: "Stop" }]} />
        <span className="frange"><span className="muted">qty</span><input aria-label="Paper quantity" value={f.qty} onChange={(e) => setF({ ...f, qty: e.target.value })} /></span>
        {f.type === "LIMIT" && <span className="frange"><span className="muted">limit</span><input aria-label="Limit price" value={f.limit_price} onChange={(e) => setF({ ...f, limit_price: e.target.value })} /></span>}
        {f.type === "STOP" && <span className="frange"><span className="muted">stop</span><input aria-label="Stop price" value={f.stop_price} onChange={(e) => setF({ ...f, stop_price: e.target.value })} /></span>}
        <button type="button" className="btn" onClick={submit}>Place paper order</button>
        <button type="button" className="btn" onClick={() => post("/api/v1/paper/reset", {}).then(refresh)}>Reset account</button>
      </div>
      {a && (
        <div className="scroll">
          <div className="opt-summary"><span>Equity <b className="num" data-testid="paper-equity">{inr(a.equity)}</b></span><span>Cash <b className="num">{inr(a.cash)}</b></span>
            <span>P&L <b className={`num ${sign(a.pnl)}`}>{inr(a.pnl)}</b></span><span className="muted">{a.rules}</span></div>
          <div className="table pf-table">
            <div className="tr thead"><span className="th">Position</span><span className="th r">Qty</span><span className="th r">Avg</span><span className="th r">Last</span><span className="th r">Value</span><span className="th r">Unreal.</span><span className="th r">Realised</span><span /></div>
            {a.positions.map((p) => (
              <div key={p.key} className="tr"><span className="td"><b>{p.symbol}</b></span><span className="td r num">{p.qty}</span><span className="td r num">{p.avg_cost ?? "—"}</span>
                <span className="td r num">{p.last?.toFixed(2) ?? "—"}</span><span className="td r num">{inr(p.value)}</span><span className={`td r num ${sign(p.unrealised)}`}>{inr(p.unrealised)}</span>
                <span className={`td r num ${sign(p.realised)}`}>{inr(p.realised)}</span><span /></div>))}
          </div>
          <div className="section-label">Orders</div>
          <div className="table paper-orders">{a.orders.map((o) => (
            <div key={o.id} className="tr" title={o.reason ?? undefined}><span className="td num">#{o.id}</span><span className={`td ${o.side === "BUY" ? "up" : "down"}`}>{o.side} {o.qty}</span>
              <span className="td">{o.key.split(":").pop()} {o.type}{o.limit_price ? ` @${o.limit_price}` : ""}{o.stop_price ? ` stop ${o.stop_price}` : ""}</span>
              <span className={`td state ${o.status === "FILLED" ? "ok" : o.status === "OPEN" ? "info" : "warn"}`}>{o.status}</span>
              <span className="td r num">{o.fill_price ? `${o.fill_price} (fees ${o.fees})` : o.reason ?? ""}</span>
              <span className="td r">{o.status === "OPEN" && <button type="button" className="btn" onClick={() => post(`/api/v1/paper/orders/${o.id}/cancel`, {}).then(refresh)}>Cancel</button>}</span></div>))}</div>
          <div className="section-label">Journal</div>
          <div className="filters"><input className="journal-in" aria-label="Journal entry" placeholder="Why this trade? What would make you exit?" value={note} onChange={(e) => setNote(e.target.value)} />
            <button type="button" className="btn" disabled={!note.trim()} onClick={() => post("/api/v1/journal", { text: note, order_id: a.orders[0]?.id ?? null, instrument_key: key }).then(() => { setNote(""); refresh(); })}>Add note</button></div>
          <ul className="notes">{jr.data?.map((j) => <li key={j.id}><span className="muted">{j.ts.slice(0, 16).replace("T", " ")}{j.order_id ? ` · order #${j.order_id}` : ""}</span> {j.text}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

// -------------------------------------------------------------- signal rules
interface Rule { id: number; kind: string; instrument_key: string | null; params: Record<string, number | string>; enabled: boolean; cooldown_s: number;
  state: { holds?: boolean }; last_fired_at: string | null }
type Channel = "email" | "telegram" | "whatsapp";
interface Notify { configured: Record<Channel, boolean>; enabled: Record<Channel, boolean>; sent: Record<string, number>; last_error: string | null }
const KIND_LABEL: Record<string, string> = { rsi_above: "RSI above", rsi_below: "RSI below", sma_cross_up: "SMA fast crosses above slow",
  sma_cross_down: "SMA fast crosses below slow", news_keyword: "News keyword", provider_health: "Data capability degraded" };

export function SignalsPanel(_props: IDockviewPanelProps) {
  const toast = useTerminal((s) => s.toast);
  const key = useTerminal((s) => s.selected.A);
  const inst = useInstrument(key);
  const [tick, setTick] = useState(0);
  const rules = usePoll(() => api<{ rules: Rule[]; kinds: Record<string, Record<string, number | string>> }>("/api/v1/signals"), 30_000, [tick]);
  const nt = usePoll(() => api<Notify>("/api/v1/notify"), 60_000, [tick]);
  const [kind, setKind] = useState("rsi_above");
  const [params, setParams] = useState<Record<string, string>>({ n: "14", level: "70" });
  const refresh = () => setTick((t) => t + 1);
  const pick = (k: string) => { setKind(k); setParams(Object.fromEntries(Object.entries(rules.data?.kinds[k] ?? {}).map(([a, b]) => [a, String(b)]))); };
  const add = () => post("/api/v1/signals", { kind, instrument_key: ["news_keyword", "provider_health"].includes(kind) ? null : key,
    params: Object.fromEntries(Object.entries(params).map(([a, b]) => [a, a === "keyword" || a === "capability" ? b : Number(b)])) })
    .then(refresh, (e: Error) => toast({ kind: "error", title: "Rule not added", body: e.message }));
  const test = () => post<{ delivered: string[]; last_error: string | null }>("/api/v1/notify/test", {}).then((r) => {
    toast({ kind: r.last_error ? "error" : "info", title: r.delivered.length ? `Test sent: ${r.delivered.join(", ")}` : "No test sent (switch a channel on)", body: r.last_error ?? undefined });
    refresh();
  });
  const channel = (ch: Channel, on: boolean) => api("/api/v1/notify", { method: "PUT", body: JSON.stringify({ [ch]: on }) })
    .then(refresh, (e: Error) => toast({ kind: "error", title: `Cannot enable ${ch}`, body: e.message }));
  return (
    <div className="panel" data-testid="signals-panel">
      <PanelHeader title={<span className="sym">Signal rules</span>} right={<span className="muted">notification only · never trades</span>} />
      <div className="filters">
        <select aria-label="Signal kind" value={kind} onChange={(e) => pick(e.target.value)}>{Object.keys(KIND_LABEL).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}</select>
        {!["news_keyword", "provider_health"].includes(kind) && <span className="muted">on {inst?.symbol ?? key.split(":").pop()}</span>}
        {Object.keys(params).map((p) => <span key={p} className="frange"><span className="muted">{p}</span><input aria-label={`Signal ${p}`} value={params[p]} onChange={(e) => setParams({ ...params, [p]: e.target.value })} /></span>)}
        <button type="button" className="btn" onClick={add}>Add rule</button>
        <button type="button" className="btn" onClick={() => post<{ fired: unknown[] }>("/api/v1/signals/evaluate", {}).then((r) => { toast({ kind: "info", title: `${r.fired.length} signal(s) fired` }); refresh(); })}>Evaluate now</button>
      </div>
      <div className="scroll">
        {rules.data && !rules.data.rules.length && <Empty title="No signal rules" detail="Indicator rules use completed daily bars and fire when the condition turns true. Evaluated every minute." />}
        <div className="table sig-table">{rules.data?.rules.map((r) => (
          <div key={r.id} className="tr"><span className="td">{KIND_LABEL[r.kind] ?? r.kind} {r.instrument_key ? <b>{r.instrument_key.split(":").pop()}</b> : null}</span>
            <span className="td muted">{Object.entries(r.params).map(([a, b]) => `${a} ${b}`).join(" · ")}</span>
            <span className={`td state ${r.state.holds ? "ok" : ""}`}>{r.state.holds ? "condition true" : "waiting"}</span>
            <span className="td muted">{r.last_fired_at ? `fired ${r.last_fired_at.slice(0, 16).replace("T", " ")}` : "never fired"}</span>
            <span className="td r"><button type="button" className="btn" onClick={() => api(`/api/v1/signals/${r.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !r.enabled }) }).then(refresh)}>{r.enabled ? "Disable" : "Enable"}</button>
              <button type="button" className="x" aria-label={`Delete rule ${r.id}`} onClick={() => del(`/api/v1/signals/${r.id}`).then(refresh)}>×</button></span></div>))}</div>
        <div className="section-label">Outbound channels <span className="muted">(alerts and signals; off unless configured in .env and switched on here)</span></div>
        {nt.data && (["telegram", "whatsapp", "email"] as const).map((ch) => (
          <div key={ch} className="opt-summary"><span><b>{ch}</b> {nt.data!.configured[ch] ? "configured" : "not configured"}</span>
            <button type="button" className="btn" disabled={!nt.data!.configured[ch]} onClick={() => channel(ch, !nt.data!.enabled[ch])}>{nt.data!.enabled[ch] ? "Switch off" : "Switch on"}</button>
            <span className="muted">{nt.data!.sent[ch]} sent</span></div>))}
        <div className="opt-summary"><button type="button" className="btn" onClick={test}>Send test</button><span className="muted">WhatsApp uses CallMeBot, a third-party relay</span></div>
        {nt.data?.last_error && <div className="notice">{nt.data.last_error}</div>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ analyst
interface AnalystStatus { configured: boolean; enabled: boolean; model: string; effort: string; tools: string[]; data_sent: string; note: string | null }
interface Answer { available: boolean; answer?: string; error?: string; stop_reason?: string; refusal?: { category: string | null } | null;
  tool_calls?: { tool: string; input: Record<string, unknown>; ok: boolean; status: string | null }[]; usage?: { input_tokens?: number; output_tokens?: number };
  simulated_data?: boolean; notice?: string }

export function AnalystPanel(_props: IDockviewPanelProps) {
  const toast = useTerminal((s) => s.toast);
  const [tick, setTick] = useState(0);
  const st = usePoll(() => api<AnalystStatus>("/api/v1/analyst"), 60_000, [tick]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<Answer | null>(null);
  const s = st.data;
  const ask = () => { setBusy(true); post<Answer>("/api/v1/analyst/ask", { question: q }).then(setRes, (e: Error) => setRes({ available: true, error: e.message })).finally(() => setBusy(false)); };
  const enable = (on: boolean) => api("/api/v1/analyst", { method: "PUT", body: JSON.stringify({ enabled: on }) })
    .then(() => setTick((t) => t + 1), (e: Error) => toast({ kind: "error", title: "Analyst", body: e.message }));
  return (
    <div className="panel" data-testid="analyst-panel">
      <PanelHeader title={<><span className="sym">AI analyst</span><span className="muted">{s ? `${s.model} · effort ${s.effort}` : ""}</span></>}
        right={s?.enabled ? <button type="button" className="btn" onClick={() => enable(false)}>Turn off</button> : null} />
      {s && !s.configured && <Empty title="AI analyst not configured" detail={s.note} />}
      {s?.configured && !s.enabled && (
        <div className="notice">Opt-in. {s.data_sent} Tools are read-only ({s.tools.join(", ")}); the analyst cannot trade or change anything.
          <button type="button" className="btn" onClick={() => enable(true)}>Enable analyst</button></div>
      )}
      {s?.enabled && (
        <>
          <div className="filters"><textarea className="ask-in" aria-label="Question for the analyst" rows={2} value={q} onChange={(e) => setQ(e.target.value)}
            placeholder="e.g. How has RELIANCE moved against NIFTY over three months, and what does the option chain imply?" />
            <button type="button" className="btn" disabled={busy || q.trim().length < 3} onClick={ask}>{busy ? "Thinking…" : "Ask"}</button></div>
          <div className="scroll">
            {res?.error && <div className="notice">{res.error}</div>}
            {res?.simulated_data && <div className="notice">The tools returned SIMULATED data (DEMO mode) - the answer is about simulated prices, not the market.</div>}
            {res?.answer && <div className="answer" data-testid="analyst-answer">{res.answer}</div>}
            {res?.stop_reason === "refusal" && <div className="notice">The model declined ({res.refusal?.category ?? "no category"}).</div>}
            {res?.tool_calls && res.tool_calls.length > 0 && (
              <><div className="section-label">Sources used</div>
                <ul className="notes">{res.tool_calls.map((c, i) => <li key={i}>{c.tool} {JSON.stringify(c.input)} {c.ok ? `→ ${c.status ?? "ok"}` : "→ error"}</li>)}</ul></>)}
            {res?.usage && <div className="muted small">{res.usage.input_tokens ?? 0} input / {res.usage.output_tokens ?? 0} output tokens · {res.notice}</div>}
          </div>
        </>
      )}
    </div>
  );
}
