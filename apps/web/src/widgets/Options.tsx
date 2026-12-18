import { useEffect, useMemo, useState, type MouseEvent } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import type { OptionChain, OptionGreeks, OptionSide, OptionUnderlying } from "../api/types";
import { Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { usePoll } from "../hooks";
import { fmtPrice, fmtVolume } from "../lib/format";
import { useTerminal } from "../store";

type GreekMode = "provider" | "model";
const WINDOWS = [{ value: "10", label: "±10" }, { value: "15", label: "±15" }, { value: "25", label: "±25" }];
const LEG_HINT = "Click: add BUY 1 lot at ask · Shift+click: add SELL 1 lot at bid (analysis only - no orders are placed)";

const pct = (v?: number | null) => (v === null || v === undefined ? "—" : (v * 100).toFixed(1));
const fix = (v?: number | null, d = 2) => (v === null || v === undefined ? "—" : v.toFixed(d));

export function useOptionExpiries() {
  const opt = useTerminal((s) => s.options);
  const setOptions = useTerminal((s) => s.setOptions);
  const exps = usePoll(() => api<{ key: string; expiries: string[] }>(`/api/v1/options/expiries?${qs({ key: opt.key })}`), 300_000, [opt.key]);
  useEffect(() => {
    const list = exps.data?.key === opt.key ? exps.data.expiries : [];
    if (list.length && (!opt.expiry || !list.includes(opt.expiry))) setOptions({ expiry: list[0], legs: [] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exps.data, opt.key]);
  return exps.data?.key === opt.key ? exps.data.expiries : [];
}

export function OptionsPanel(_props: IDockviewPanelProps) {
  const opt = useTerminal((s) => s.options);
  const setOptions = useTerminal((s) => s.setOptions);
  const addLeg = useTerminal((s) => s.addLeg);
  const mode = useTerminal((s) => s.mode);
  const [win, setWin] = useState("15");
  const [greeks, setGreeks] = useState<GreekMode>("provider");
  const unds = usePoll(() => api<OptionUnderlying[]>("/api/v1/options/underlyings"), 600_000, []);
  const expiries = useOptionExpiries();
  const chain = usePoll(
    () => (opt.expiry ? api<OptionChain>(`/api/v1/options/chain?${qs({ key: opt.key, expiry: opt.expiry, strikes: win })}`) : Promise.resolve(null)),
    mode === "DEMO" ? 3000 : 4000, [opt.key, opt.expiry, win]);
  const c = chain.data && chain.data.underlying_key === opt.key && chain.data.expiry === opt.expiry ? chain.data : undefined;
  useEffect(() => {
    if (c) setOptions({ spot: c.spot, lot: c.assumptions.lot_size });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c?.spot, c?.assumptions.lot_size]);
  const maxOi = useMemo(() => Math.max(1, ...(c?.rows ?? []).flatMap((r) => [r.call?.oi ?? 0, r.put?.oi ?? 0])), [c]);
  const g = (s?: OptionSide | null): OptionGreeks | undefined => (s ? (greeks === "provider" ? s.provider : s.model) : undefined);
  const leg = (kind: "C" | "P", strike: number, s: OptionSide | null | undefined, e: MouseEvent) => {
    if (!s) return;
    const sell = e.shiftKey;
    const px = sell ? s.bid ?? s.last : s.ask ?? s.last;
    if (px === null || px === undefined) return;
    addLeg({ kind, strike, lots: sell ? -1 : 1, premium: px, iv: s.provider.iv ?? s.model.iv ?? null });
  };
  const bar = (oi: number | null | undefined, dir: "left" | "right", color: string) => {
    const w = Math.round(((oi ?? 0) / maxOi) * 100);
    return { background: `linear-gradient(to ${dir}, rgb(from var(${color}) r g b / 0.22) ${w}%, transparent ${w}%)` };
  };

  return (
    <div className="panel options-panel" data-testid="options-panel">
      <PanelHeader>
        <Segmented label="Underlying" value={opt.key} onChange={(key) => setOptions({ key, expiry: null, legs: [] })}
          options={(unds.data ?? []).map((u) => ({ value: u.key, label: u.symbol }))} />
        <select aria-label="Expiry" value={opt.expiry ?? ""} onChange={(e) => setOptions({ expiry: e.target.value, legs: [] })}>
          {expiries.map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
        <Segmented label="Strikes shown" value={win} onChange={setWin} options={WINDOWS} />
        <Segmented label="Greeks source" value={greeks} onChange={setGreeks}
          options={[{ value: "provider", label: mode === "DEMO" ? "Provider (sim)" : "Dhan" }, { value: "model", label: "Model (BSM)" }]} />
      </PanelHeader>
      <div className="opt-summary">
        <span>Spot <b className="num">{fmtPrice(c?.spot)}</b></span>
        <span>ATM <b className="num">{c?.atm_strike ?? "—"}</b></span>
        <span title="Calendar days to 15:30 IST on expiry (ACT/365)">DTE <b className="num">{fix(c?.days_to_expiry)}</b></span>
        <span title={c?.pcr_scope}>PCR OI <b className="num">{fix(c?.pcr_oi)}</b></span>
        <span title={c?.pcr_scope}>PCR vol <b className="num">{fix(c?.pcr_volume)}</b></span>
        <span title={c?.max_pain_note}>Max pain<sup>est</sup> <b className="num">{c?.max_pain ?? "—"}</b></span>
        <span title={c?.assumptions.lot_size_source}>Lot <b className="num">{c?.assumptions.lot_size ?? "—"}</b></span>
        {c && <StatusTag status={c.prov.status} note={c.prov.note} compact />}
      </div>
      {!c && chain.error && <Empty title="Option chain unavailable" detail={chain.error} />}
      {c && c.rows.length === 0 && <Empty title="No option chain" detail={c.prov.note} />}
      <div className="oc" role="grid" aria-label={`${c?.underlying_symbol ?? ""} option chain`}>
        <div className="oc-row oc-head">
          <span>OI</span><span>{"Δ"}OI</span><span>Vol</span><span>IV%</span><span>{"Δ"}</span><span>CALL LTP</span>
          <span className="oc-k">STRIKE</span>
          <span>PUT LTP</span><span>{"Δ"}</span><span>IV%</span><span>Vol</span><span>{"Δ"}OI</span><span>OI</span>
        </div>
        {c?.rows.map((r) => {
          const spot = c.spot ?? NaN;
          const itmC = r.strike < spot, itmP = r.strike > spot;
          const gc = g(r.call), gp = g(r.put);
          return (
            <div key={r.strike} className={`oc-row ${r.strike === c.atm_strike ? "atm" : ""}`} data-strike={r.strike}>
              <span className={`num ${itmC ? "itm" : ""}`} style={bar(r.call?.oi, "left", "--cyan")}>{fmtVolume(r.call?.oi)}</span>
              <span className={`num ${itmC ? "itm" : ""} ${(r.call?.oi_change ?? 0) >= 0 ? "up" : "down"}`}>{fmtVolume(r.call?.oi_change)}</span>
              <span className={`num ${itmC ? "itm" : ""}`}>{fmtVolume(r.call?.volume)}</span>
              <span className={`num ${itmC ? "itm" : ""}`}>{pct(gc?.iv)}</span>
              <span className={`num ${itmC ? "itm" : ""}`}>{fix(gc?.delta)}</span>
              <button type="button" className={`num ltp ${itmC ? "itm" : ""}`} title={`${LEG_HINT}\nbid ${fix(r.call?.bid)} / ask ${fix(r.call?.ask)}`}
                onClick={(e) => leg("C", r.strike, r.call, e)} disabled={!r.call?.last}>{fix(r.call?.last)}</button>
              <span className="oc-k num">{r.strike}</span>
              <button type="button" className={`num ltp ${itmP ? "itm" : ""}`} title={`${LEG_HINT}\nbid ${fix(r.put?.bid)} / ask ${fix(r.put?.ask)}`}
                onClick={(e) => leg("P", r.strike, r.put, e)} disabled={!r.put?.last}>{fix(r.put?.last)}</button>
              <span className={`num ${itmP ? "itm" : ""}`}>{fix(gp?.delta)}</span>
              <span className={`num ${itmP ? "itm" : ""}`}>{pct(gp?.iv)}</span>
              <span className={`num ${itmP ? "itm" : ""}`}>{fmtVolume(r.put?.volume)}</span>
              <span className={`num ${itmP ? "itm" : ""} ${(r.put?.oi_change ?? 0) >= 0 ? "up" : "down"}`}>{fmtVolume(r.put?.oi_change)}</span>
              <span className={`num ${itmP ? "itm" : ""}`} style={bar(r.put?.oi, "right", "--amber")}>{fmtVolume(r.put?.oi)}</span>
            </div>
          );
        })}
      </div>
      <div className="panel-foot">
        <span className="muted" title={c ? `${c.assumptions.style}. ${c.assumptions.model}. ${c.assumptions.day_count}. IV ${c.assumptions.iv_source}.` : undefined}>
          {c ? `Model: BSM r=${(c.assumptions.rate * 100).toFixed(1)}% q=${(c.assumptions.dividend_yield * 100).toFixed(1)}% · ${c.strikes_total} strikes · ITM shaded` : ""}
        </span>
        <span className="muted" title="Total put OI minus total call OI over all strikes returned">
          {c && c.total_call_oi !== null && c.total_put_oi !== null
            ? `put − call OI ${c.total_put_oi >= c.total_call_oi ? "+" : "−"}${fmtVolume(Math.abs(c.total_put_oi - c.total_call_oi))}` : ""}
        </span>
      </div>
    </div>
  );
}
