import { useEffect, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, post, qs } from "../api/http";
import type { OptionChain, OptionRow, OptionSide, StrategyLeg, StrategyOut } from "../api/types";
import { OiProfile, PayoffChart } from "../charts";
import { Empty, PanelHeader, StatusTag } from "../components";
import { usePoll } from "../hooks";
import { useTerminal } from "../store";
import { useOptionExpiries } from "./Options";

const inr = (v: number) => `${v < 0 ? "−" : ""}₹${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(Math.abs(v))}`;
const side = (r: OptionRow, kind: "C" | "P"): OptionSide | null | undefined => (kind === "C" ? r.call : r.put);

function makeLeg(r: OptionRow | undefined, kind: "C" | "P", lots: number): StrategyLeg | null {
  if (!r) return null;
  const s = side(r, kind);
  const px = lots > 0 ? s?.ask ?? s?.last : s?.bid ?? s?.last;
  if (!s || px === null || px === undefined) return null;
  return { kind, strike: r.strike, lots, premium: px, iv: s.provider.iv ?? s.model.iv ?? null };
}

const PRESETS: { id: string; label: string; build: (rows: OptionRow[], atm: number) => (StrategyLeg | null)[] }[] = [
  { id: "long-straddle", label: "Long straddle", build: (r, i) => [makeLeg(r[i], "C", 1), makeLeg(r[i], "P", 1)] },
  { id: "short-strangle", label: "Short strangle", build: (r, i) => [makeLeg(r[i + 4], "C", -1), makeLeg(r[i - 4], "P", -1)] },
  { id: "bull-call", label: "Bull call spread", build: (r, i) => [makeLeg(r[i], "C", 1), makeLeg(r[i + 4], "C", -1)] },
  { id: "iron-condor", label: "Iron condor", build: (r, i) => [makeLeg(r[i - 4], "P", -1), makeLeg(r[i - 8], "P", 1), makeLeg(r[i + 4], "C", -1), makeLeg(r[i + 8], "C", 1)] },
];

export function OptionsAnalyticsPanel(_props: IDockviewPanelProps) {
  const opt = useTerminal((s) => s.options);
  const setOptions = useTerminal((s) => s.setOptions);
  const updateLeg = useTerminal((s) => s.updateLeg);
  const removeLeg = useTerminal((s) => s.removeLeg);
  useOptionExpiries();
  const chain = usePoll(
    () => (opt.expiry ? api<OptionChain>(`/api/v1/options/chain?${qs({ key: opt.key, expiry: opt.expiry, strikes: 25 })}`) : Promise.resolve(null)),
    6000, [opt.key, opt.expiry]);
  const c = chain.data && chain.data.underlying_key === opt.key && chain.data.expiry === opt.expiry ? chain.data : undefined;
  const [out, setOut] = useState<StrategyOut | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const spot = c?.spot ?? opt.spot;
  const lot = c?.assumptions.lot_size ?? opt.lot ?? 1;

  useEffect(() => {
    if (!opt.legs.length || !opt.expiry || !spot) {
      setOut(null);
      return;
    }
    const t = window.setTimeout(() => {
      post<StrategyOut>("/api/v1/options/strategy", { underlying_key: opt.key, expiry: opt.expiry, spot, lot_size: lot, legs: opt.legs })
        .then((r) => { setOut(r); setErr(null); }, (e: Error) => setErr(e.message));
    }, 250);
    return () => window.clearTimeout(t);
  }, [opt.legs, opt.expiry, opt.key, spot, lot]);

  const applyPreset = (id: string) => {
    if (!c) return;
    const atmI = c.rows.findIndex((r) => r.strike === c.atm_strike);
    const legs = PRESETS.find((p) => p.id === id)!.build(c.rows, atmI).filter((x): x is StrategyLeg => !!x);
    setOptions({ legs });
  };

  return (
    <div className="panel" data-testid="options-analytics-panel">
      <PanelHeader title={<span className="sym">{c?.underlying_symbol ?? ""} <span className="muted">{opt.expiry ?? ""}</span></span>}
        right={<>{c && <StatusTag status={c.prov.status} note={c.prov.note} compact />}<span className="muted">analysis only · no orders</span></>} />
      <div className="scroll">
        <div className="section-label">Open interest by strike <span className="muted">(calls cyan, puts amber; ±25 strikes)</span></div>
        {c ? (
          <OiProfile strikes={c.rows.map((r) => r.strike)} calls={c.rows.map((r) => r.call?.oi ?? 0)} puts={c.rows.map((r) => r.put?.oi ?? 0)}
            markers={[...(c.spot ? [{ x: c.spot, label: "spot", color: "var(--text)" }] : []),
              ...(c.max_pain ? [{ x: c.max_pain, label: "max pain (est.)", color: "var(--violet)", dashed: true }] : [])]} />
        ) : <Empty title="No chain loaded" detail={chain.error} />}
        <div className="section-label">Strategy payoff
          <span className="presets">{PRESETS.map((p) => <button key={p.id} type="button" className="btn" disabled={!c} onClick={() => applyPreset(p.id)}>{p.label}</button>)}
            <button type="button" className="btn" disabled={!opt.legs.length} onClick={() => setOptions({ legs: [] })}>Clear</button></span>
        </div>
        {!opt.legs.length && <Empty title="No legs yet" detail="Click a call/put price in the option chain to add a BUY leg (Shift+click for SELL), or pick a preset." />}
        {opt.legs.length > 0 && (
          <div className="legs" data-testid="strategy-legs">
            {opt.legs.map((l, i) => (
              <div key={`${i}-${l.kind}-${l.strike}`} className="leg">
                <button type="button" className={`side ${l.lots > 0 ? "buy" : "sell"}`} title="Toggle buy/sell" onClick={() => updateLeg(i, { lots: -l.lots })}>
                  {l.lots > 0 ? "BUY" : "SELL"}
                </button>
                <span className="num">{l.strike} {l.kind === "C" ? "CE" : "PE"}</span>
                <label className="muted">lots <input aria-label="Lots" type="number" min={1} max={500} value={Math.abs(l.lots)}
                  onChange={(e) => updateLeg(i, { lots: Math.sign(l.lots) * Math.max(1, Math.min(500, Number(e.target.value) || 1)) })} /></label>
                <label className="muted">@ <input aria-label="Premium" key={`${i}-${l.premium}`} defaultValue={l.premium}
                  onBlur={(e) => { const v = Number(e.target.value); if (Number.isFinite(v) && v >= 0) updateLeg(i, { premium: v }); else e.target.value = String(l.premium); }} /></label>
                <span className="muted num">IV {l.iv ? (l.iv * 100).toFixed(1) : "—"}%</span>
                <button type="button" className="x vis" aria-label="Remove leg" onClick={() => removeLeg(i)}>×</button>
              </div>
            ))}
          </div>
        )}
        {err && <Empty title="Payoff unavailable" detail={err} />}
        {out && (
          <>
            <div className="opt-summary">
              <span>{out.net_premium >= 0 ? "Net debit" : "Net credit"} <b className="num">{inr(Math.abs(out.net_premium))}</b></span>
              <span>Max profit <b className="num up">{out.profit_unbounded ? "Unlimited" : inr(out.max_profit ?? 0)}</b></span>
              <span>Max loss <b className="num down">{out.loss_unbounded ? "Unlimited" : inr(out.max_loss ?? 0)}</b></span>
              <span>Breakevens <b className="num">{out.breakevens.length ? out.breakevens.map((b) => b.toFixed(0)).join(" / ") : "none"}</b></span>
              <span title="Lot size source in the chain footer">Lot <b className="num">{lot}</b></span>
              <span>DTE <b className="num">{out.days_to_expiry.toFixed(2)}</b></span>
            </div>
            <PayoffChart grid={out.grid} expiry={out.expiry_pnl} now={out.now_pnl}
              markers={[...(spot ? [{ x: spot, label: "spot", color: "var(--text)" }] : []),
                ...out.breakevens.map((b) => ({ x: b, label: "BE", color: "var(--amber)", dashed: true }))]} />
            <div className="legend-row"><span className="swatch-line solid" /> at expiry <span className="swatch-line dashed" /> today (T+0, BSM at leg IV)</div>
            <ul className="notes">{out.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          </>
        )}
      </div>
    </div>
  );
}
