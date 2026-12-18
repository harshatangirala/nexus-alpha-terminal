"""Live thesis and invalidation book (idea #46), exit capacity (#43) and attention order (#45).

Each open position keeps the thesis it was opened on and is re-checked live:

* levels: distance to the stop and to the target in R (risk per unit = the plan's stop distance);
* horizon: bars or sessions used of the plan's limit (intraday: the 15:15 square-off; options: expiry);
* P&L split: for single-stock legs, market-explained = qty x entry price x beta x NIFTY return since entry, residual =
  the rest. A long book that rises with the market shows its gain as market, not skill;
* invalidation: an explicit, agent-specific rule on daily closes (trend, breakout, mean-reversion, arbitrage), else the
  plan's stop / target / horizon only;
* exit capacity: cost to exit now (charges + slippage schedule + square-root impact at 20-day ADV; options: half the
  quoted spread) and under a correlated-selling stress (ADV halved and cut a further 25% for each other held name in the
  same industry, volatility x1.5, option spreads x3); days to liquidate at 20% of ADV;
* attention: capital at stake x nearness to a decision boundary (stop, target, end of horizon) x status weight.
"""
from __future__ import annotations

import math
import re

import numpy as np

from ..masterai import execution as X
from ..masterai.costs import PRODUCT_SEGMENT, breakdown, slip_bps

IST_S = 19800
STATUS_W = {"BROKEN": 3.0, "EXPIRED": 2.0, "WATCH": 1.5, "INTACT": 1.0}
STRESS_ADV, CROWD_CUT, STRESS_VOL, STRESS_SPREAD = 0.5, 0.75, 1.5, 3.0
NEAR_STOP_R = 0.3
HIGH_RE = re.compile(r"high\s+([\d,]+(?:\.\d+)?)", re.I)


def ist_day(ts: float) -> int:
    return int((ts + IST_S) // 86400)


def _sma(c: np.ndarray, n: int) -> float | None:
    return float(np.mean(c[-n:])) if len(c) >= n else None


def _ema(c: np.ndarray, n: int) -> float | None:
    if len(c) < n:
        return None
    k = 2.0 / (n + 1)
    e = float(np.mean(c[:n]))
    for x in c[n:]:
        e = x * k + e * (1 - k)
    return e


# ------------------------------------------------------------------ invalidation rules (daily closes incl. today)
def rule_trend(c: np.ndarray, entry_idx: int, thesis: str) -> tuple[str, str]:
    s50, e20 = _sma(c, 50), _ema(c, 20)
    if s50 is None:
        return "unknown", "fewer than 50 daily closes"
    if c[-1] < s50:
        return "broken", f"close {c[-1]:,.2f} is below the 50-day average {s50:,.2f}: the uptrend is broken"
    if e20 is not None and c[-1] < e20:
        return "weak", f"close {c[-1]:,.2f} is under the 20-day EMA {e20:,.2f}: the pullback is deepening"
    return "ok", f"close {c[-1]:,.2f} holds above the 50-day average {s50:,.2f}"


def rule_breakout(c: np.ndarray, entry_idx: int, thesis: str) -> tuple[str, str]:
    if entry_idx < 60:
        return "unknown", "not enough history before the entry"
    prior = float(np.max(c[max(0, entry_idx - 252):entry_idx]))
    m = HIGH_RE.search(thesis or "")
    level = float(m.group(1).replace(",", "")) if m else float(c[entry_idx])
    if c[-1] < prior:
        return "broken", f"close {c[-1]:,.2f} is back below the prior 52-week high {prior:,.2f}: a failed breakout"
    if c[-1] < level:
        return "weak", f"close {c[-1]:,.2f} is under the breakout close {level:,.2f} (prior high {prior:,.2f} still holds)"
    return "ok", f"close {c[-1]:,.2f} holds above the breakout close {level:,.2f}"


def rule_rsi2(c: np.ndarray, entry_idx: int, thesis: str) -> tuple[str, str]:
    s200, s5 = _sma(c, 200), _sma(c, 5)
    if s200 is None or s5 is None:
        return "unknown", "fewer than 200 daily closes"
    if c[-1] < s200:
        return "broken", f"close {c[-1]:,.2f} fell below the 200-day average {s200:,.2f}: the long-term uptrend is gone"
    if c[-1] > s5:
        return "done", f"close {c[-1]:,.2f} is back above the 5-day average {s5:,.2f}: the bounce has happened (exit rule)"
    return "ok", f"still washed out: close {c[-1]:,.2f} under the 5-day average {s5:,.2f}, above the 200-day {s200:,.2f}"


def rule_arb(c: np.ndarray, entry_idx: int, thesis: str) -> tuple[str, str]:
    return "ok", "arbitrage: the lock is realised at expiry; interim marks move with the basis"


RULES = {
    "TREND_PULLBACK": ("Uptrend: holds while the close stays above the 50-day average", rule_trend),
    "BREAKOUT_52W": ("Breakout: holds while the close stays above the prior 52-week high", rule_breakout),
    "RSI2_MR": ("Mean reversion inside an uptrend: needs the close above the 200-day average; done above the 5-day", rule_rsi2),
    "CARRY_ARB": ("Cash-and-carry: basis converges to fair value by expiry", rule_arb),
    "PARITY_ARB": ("Put-call parity lock: realised at expiry", rule_arb),
}


# ------------------------------------------------------------------ exit capacity
def leg_exit(leg: dict, adv: float | None, sigma: float | None, crowd: int, quote: dict | None) -> dict:
    """Cost of closing one open leg now and under stress (rupees, positive = cost)."""
    qty, px = abs(int(leg.get("qty") or 0)), float(leg.get("mark") or leg.get("avg") or 0.0)
    if not qty or px <= 0:
        return {"cost_now": 0.0, "cost_stress": 0.0, "days": 0.0, "notional": 0.0}
    product = leg["product"]
    side = "sell" if leg["qty"] > 0 else "buy"
    notional = qty * px
    charges = breakdown(side, qty, px, PRODUCT_SEGMENT[product])["total"]
    if leg.get("kind") in ("CE", "PE"):
        b, a = (quote or {}).get("bid"), (quote or {}).get("ask")
        half = (a - b) / 2 if b and a and a >= b else px * slip_bps("OPT") / 1e4
        spread = half * qty
        return {"cost_now": charges + spread, "cost_stress": charges + STRESS_SPREAD * spread, "days": None, "notional": notional,
                "impact_bps": None, "spread_inr": spread, "oi": (quote or {}).get("oi"), "vol": (quote or {}).get("vol"),
                "note": "option: half the quoted spread" if b and a else "option: no live quote, slippage schedule used"}
    slip = notional * slip_bps(product) / 1e4
    imp = X.impact_bps(notional, adv, sigma)
    d2l = X.days_to_liquidate(notional, adv)
    adv_s = adv * STRESS_ADV * CROWD_CUT ** max(crowd - 1, 0) if adv else None
    imp_s = X.impact_bps(notional, adv_s, sigma * STRESS_VOL if sigma else None)
    d2l_s = X.days_to_liquidate(notional, adv_s)
    return {"cost_now": charges + slip + notional * (imp or 0.0) / 1e4,
            "cost_stress": charges + 2 * slip + notional * (imp_s or 0.0) / 1e4,
            "days": d2l, "days_stress": d2l_s, "notional": notional, "impact_bps": imp, "impact_stress_bps": imp_s,
            "adv": adv, "crowd": crowd, "note": None if adv else "no 20-day volume: impact not priced"}


# ------------------------------------------------------------------ one card
def horizon(t: dict, today: int, sessions_since: int) -> dict:
    plan, st = t.get("plan") or {}, t.get("structure")
    if plan.get("eod") or st == "EQ_MIS":
        return {"kind": "intraday", "label": "square-off 15:15 today", "frac": None}
    if plan.get("max_bars"):
        used, mx = int(plan.get("bars_held") or 0), int(plan["max_bars"])
        return {"kind": "bars", "used": used, "max": mx, "frac": used / mx, "label": f"day {used} of {mx}"}
    if plan.get("max_sessions"):
        used, mx = int(plan.get("sessions") or sessions_since), int(plan["max_sessions"])
        return {"kind": "sessions", "used": used, "max": mx, "frac": used / mx, "label": f"session {used} of {mx}"}
    exps = [lg.get("expiry") for lg in t.get("legs") or [] if lg.get("expiry")]
    if exps:
        return {"kind": "expiry", "label": f"to expiry {min(exps)}", "frac": None, "expiry": min(exps)}
    return {"kind": None, "label": "no stated horizon", "frac": None}


def card(t: dict, *, mark_nifty: float | None, nifty_entry: float | None, beta: float | None, closes: np.ndarray | None,
         entry_idx: int | None, exits: list[dict], lineage: dict | None, regime_now: dict, today: int,
         sessions_since: int) -> dict:
    """Thesis card of one open trade (``t`` = the fund's trade view: legs, plan, p, features...)."""
    legs = [lg for lg in t.get("legs") or [] if lg.get("qty")]
    plan = t.get("plan") or {}
    side = int(t.get("side") or 1)
    risk = float(t.get("risk_inr") or 0.0)
    net = float(t.get("net") or 0.0)
    one = legs[0] if len(legs) == 1 else None
    out: dict = {"id": t["id"], "book": t.get("book", "live"), "agent": t["agent"], "sym": t["sym"], "structure": t["structure"],
                 "side": side, "opened": t.get("opened"), "thesis": t.get("thesis") or "", "net": net, "risk_inr": risk,
                 "r": net / risk if risk else None, "p_win": t.get("p_win"), "edge_net": (t.get("p") or {}).get("edge_net"),
                 "lic": (t.get("p") or {}).get("lic"), "stop": plan.get("stop"), "target": plan.get("target")}
    reasons: list[str] = []
    # ---- levels (single-leg stock / futures with a stop)
    to_stop = to_target = progress = None
    if one and one.get("kind") in ("EQ", "FUT") and plan.get("stop") is not None:
        mk, avg = one.get("mark"), float(one.get("avg") or 0.0)
        rps = abs(avg - float(plan["stop"])) or None
        out.update({"entry": avg, "mark": mk})
        if mk and rps:
            to_stop = (mk - float(plan["stop"])) * side / rps
            if plan.get("target") is not None:
                to_target = (float(plan["target"]) - mk) * side / rps
                span = (float(plan["target"]) - avg) * side
                progress = (mk - avg) * side / span if span > 0 else None
    elif one:
        out.update({"entry": one.get("avg"), "mark": one.get("mark")})
    out.update({"to_stop_r": to_stop, "to_target_r": to_target, "progress": progress})
    # ---- horizon
    hz = horizon(t, today, sessions_since)
    out["horizon"] = hz
    # ---- P&L split
    split = None
    stock_legs = [lg for lg in legs if lg.get("kind") in ("EQ", "FUT")]
    if t["structure"] in ("CARRY", "PARITY", "CAL_SPREAD", "IRON_CONDOR", "STRADDLE"):
        split = {"why": "hedged or option structure: a market/residual split does not apply"}
    elif stock_legs and len(stock_legs) == len(legs):
        if mark_nifty and nifty_entry and beta is not None:
            rm = mark_nifty / nifty_entry - 1
            gross = sum((float(lg.get("mark") or lg["avg"]) - float(lg["avg"])) * lg["qty"] for lg in stock_legs)
            market = sum(lg["qty"] * float(lg["avg"]) * beta * rm for lg in stock_legs)
            split = {"market": market, "residual": gross - market, "beta": beta, "nifty_ret": rm, "gross": gross,
                     "market_r": market / risk if risk else None, "residual_r": (gross - market) / risk if risk else None}
        else:
            split = {"why": "NIFTY level at entry or the stock's beta is unknown"}
    else:
        split = {"why": "option legs: delta-adjusted split not computed"}
    out["split"] = split
    # ---- invalidation rule
    rule = RULES.get(t["agent"])
    if rule and closes is not None and len(closes) > 5 and entry_idx is not None:
        state, detail = rule[1](closes, min(entry_idx, len(closes) - 1), out["thesis"])
        out["rule"] = {"text": rule[0], "state": state, "detail": detail}
    else:
        out["rule"] = {"text": "No agent-specific rule: the plan's stop, target and horizon decide", "state": None, "detail": ""}
    # ---- exit capacity
    cost_now = sum(e["cost_now"] for e in exits)
    cost_stress = sum(e["cost_stress"] for e in exits)
    days = [e.get("days") for e in exits if e.get("days") is not None]
    out["exit"] = {"cost_now": round(cost_now, 2), "cost_stress": round(cost_stress, 2),
                   "cost_now_r": cost_now / risk if risk else None, "cost_stress_r": cost_stress / risk if risk else None,
                   "days": round(max(days), 4) if days else None, "legs": exits,
                   "notional": round(sum(e.get("notional") or 0.0 for e in exits), 0)}
    out["lineage"] = lineage
    out["regime"] = {"entry_vix": (t.get("features") or {}).get("vix"), "entry_mkt_up": (t.get("features") or {}).get("mkt_up"),
                     "now": regime_now.get("label"), "now_vix": regime_now.get("vix")}
    # ---- status
    status = "INTACT"
    rs = out["rule"]["state"]
    if rs == "broken":
        status = "BROKEN"
        reasons.append(out["rule"]["detail"])
    if to_stop is not None and to_stop <= 0:
        status = "BROKEN"
        reasons.append("price is beyond the stop: the exit is pending")
    if status != "BROKEN" and hz.get("frac") is not None and hz["frac"] >= 1:
        status = "EXPIRED"
        reasons.append(f"the plan's horizon is used up ({hz['label']})")
    if status == "INTACT":
        if to_stop is not None and to_stop <= NEAR_STOP_R:
            status = "WATCH"
            reasons.append(f"{to_stop:.2f}R from the stop")
        if hz.get("frac") is not None and hz["frac"] >= 0.7 and (progress is None or progress < 0.25):
            status = "WATCH"
            reasons.append(f"{100 * hz['frac']:.0f}% of the horizon used with little progress")
        if split and split.get("residual_r") is not None and split["residual_r"] <= -0.5 and (split.get("market_r") or 0) > 0:
            status = "WATCH"
            reasons.append(f"the market carries it: residual {split['residual_r']:+.2f}R against market {split['market_r']:+.2f}R")
        if rs == "weak":
            status = "WATCH"
            reasons.append(out["rule"]["detail"])
        if rs == "done":
            status = "WATCH"
            reasons.append("the agent's own exit rule is met: expect an exit at its next review")
        if out["exit"]["cost_stress_r"] is not None and out["exit"]["cost_stress_r"] >= 0.3:
            status = "WATCH"
            reasons.append(f"a stressed exit would cost {out['exit']['cost_stress_r']:.2f}R")
    if lineage and lineage.get("status") in ("CORRECTED", "ADJUSTED", "MISSING"):
        if status == "INTACT":
            status = "WATCH"
        reasons.append(f"entry data {lineage['status'].lower()}: {lineage.get('summary') or 're-check the inputs'}")
    elif lineage and lineage.get("flags"):
        if status == "INTACT":
            status = "WATCH"
        reasons.extend(lineage["flags"])
    out["status"], out["reasons"] = status, reasons
    near = [x for x in (to_stop, to_target) if x is not None and math.isfinite(x)]
    if hz.get("frac") is not None:
        near.append(max(0.0, 1 - hz["frac"]) * 5)
    out["_prox"] = 1.0 / (1.0 + max(0.0, min(near))) if near else 0.5
    return out


def book_view(cards: list[dict]) -> dict:
    """Attention order and book totals (live book)."""
    live = [c for c in cards if c["book"] == "live"]
    tot_risk = sum(max(c["risk_inr"], 0.0) for c in live) or 1.0
    for c in cards:
        share = max(c["risk_inr"], 0.0) / tot_risk if c["book"] == "live" else 0.0
        c["attention"] = round(STATUS_W[c["status"]] * c.pop("_prox") * max(share, 0.02), 4)
    cards.sort(key=lambda c: (c["book"] != "live", -c["attention"]))
    market = sum(c["split"]["market"] for c in live if c.get("split") and c["split"].get("market") is not None)
    resid = sum(c["split"]["residual"] for c in live if c.get("split") and c["split"].get("residual") is not None)
    cost_now = sum(c["exit"]["cost_now"] for c in live)
    cost_stress = sum(c["exit"]["cost_stress"] for c in live)
    driver = max(live, key=lambda c: c["exit"]["cost_stress"], default=None)
    return {"counts": {s: sum(1 for c in live if c["status"] == s) for s in STATUS_W},
            "pnl_market": round(market, 2), "pnl_residual": round(resid, 2),
            "market_share": round(market / (abs(market) + abs(resid)), 3) if (abs(market) + abs(resid)) > 0 else None,
            "exit_now": round(cost_now, 2), "exit_stress": round(cost_stress, 2),
            "exit_driver": {"sym": driver["sym"], "id": driver["id"], "cost_stress": driver["exit"]["cost_stress"],
                            "share": round(driver["exit"]["cost_stress"] / cost_stress, 3) if cost_stress else None} if driver else None,
            "days_to_exit": max((c["exit"]["days"] or 0.0 for c in live), default=None),
            "stress_note": f"stress: ADV x{STRESS_ADV}, x{CROWD_CUT} more per other held name in the same industry, volatility "
                           f"x{STRESS_VOL}, option spreads x{STRESS_SPREAD}; liquidation at {int(100 * X.LIQ_PARTICIPATION)}% of ADV"}
