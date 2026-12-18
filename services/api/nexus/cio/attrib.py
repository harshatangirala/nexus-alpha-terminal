"""Decision and non-trade attribution (idea #42) and live signal-decay attribution (idea #23).

Counterfactual replay: every decision the fund made (vetoed, missed or filled) is replayed on the bars that followed it
with the agent's own plan:

* library swing agents (plan has ``max_bars`` / ``exit_rule`` / ``trail_atr``) through the strategy library's own daily
  exit code (``strategies.sim.check_bar`` + ``after_close``: stops with gaps, targets, ATR trail, rule exits, max bars);
* intraday agents (EQ_MIS) on 5-minute bars: stop, target, the plan's time exit and the 15:15 IST square-off;
* other single-leg agents (stock / index futures, delivery) on daily bars: stop, target, ``max_sessions`` and a
  percentage trail where the plan has one. Futures are replayed on the underlying's path times the decision's basis.

Entry is priced three ways: the decision price (best case, a passive fill), crossing the quote the fund saw (base, what a
marketable order pays) and base plus twice the slippage schedule (worst). Charges are the contract-note model. Option and
multi-leg structures are not replayed (no option price history): their counterfactual is N/A, never zero.

Signal decay splits every closed trade into signal R (P&L at the decision prices), execution R (fills against those
prices), charges R and net R, and measures post-fill markouts. Each value says what it is computed from.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

import numpy as np

from ..masterai.costs import PRODUCT_SEGMENT, breakdown, fill_price, slip_bps
from ..masterai.evidence import clustered_t
from ..strategies.frame import Frame
from ..strategies.sim import Position, after_close, check_bar

IST_S = 19800
EOD_MIN = 15 * 60 + 15                  # the fund squares intraday positions at 15:15 IST
SINGLE = ("EQ_MIS", "EQ_CNC", "FUT")
DEFAULT_SESSIONS = 10                   # horizon of a swing plan that states none
NOMINAL_RISK = 0.001                    # sizing of a decision rejected before the CIO sized it: probation 0.1% of NAV
T_CUT = 2.0                             # |clustered t| needed before a gate is called helpful or harmful
TRADE_RE = re.compile(r"trade #(\d+)")

# ------------------------------------------------------------------ categories
_TABLE = [
    ("benched", "benched by the owner"), ("paused by the llm", "LLM pause"), ("stale", "stale price"),
    ("round-trip costs", "cost gate"), ("below the", "hurdle"), ("shadow trades today", "trade budget"),
    ("daily budget", "trade budget"), ("intraday budget", "trade budget"), ("already traded", "trade budget"),
    ("turnover", "turnover cap"), ("no intraday entries in the first", "timing"), ("too late", "timing"),
    ("stopped out earlier today", "cooldown"), ("done for the day", "agent day stop"), ("defensive mode", "P&L throttle"),
    ("only arbitrage", "P&L throttle"), ("rl gate", "RL gate"), ("overlap allocator", "overlap allocator"),
    ("not enough free margin", "risk: margin"), ("margin use would exceed", "risk: margin"),
    ("gross exposure would exceed", "risk: gross"), ("var ", "risk: VaR"), ("short vega", "risk: short vega"),
    ("would exceed", "risk: concentration"), ("no room left under", "concentration cap"), ("trades too little", "liquidity cap"),
    ("negative expected value", "sizing: negative edge"), ("one unit risks", "sizing: unit too large"),
    ("budget below one share", "sizing: unit too large"), ("no defined risk", "sizing: no defined risk"),
    ("fill failed", "fill failed"), ("could not be filled", "fill failed"),
]
TAKEN = "filled"


def category(status: str | None, why: str | None) -> str:
    """One label per decision: the gate (or outcome) that decided it."""
    s, w = (status or "").lower(), (why or "").lower()
    if s == "filled":
        return TAKEN
    if s == "working":
        return "working"
    if s == "missed":
        return "missed passive order"
    if s == "cancelled":
        return "cancelled order"
    if "open trades" in w:
        return "risk: max open trades" if "fund already has" in w else "agent at capacity"
    for needle, cat in _TABLE:
        if needle in w:
            return cat
    return "other"


def ist_day(ts: float) -> int:
    """Epoch-day number of the IST calendar date of an epoch second."""
    return int((ts + IST_S) // 86400)


def _bar_day(t: float, daily: bool) -> int:
    return int(t // 86400) if daily else ist_day(t)          # daily bars are stamped at UTC midnight of the trading date


def _minute(t: float) -> int:
    return int(((t + IST_S) % 86400) // 60)


def group_key(d: dict) -> tuple:
    """One opportunity = one idea per IST day: (day, agent, symbol, structure, direction, book)."""
    return (d.get("day"), d.get("agent"), d.get("sym"), d.get("structure"), d.get("dir"), d.get("book"))


def representative(members: list[dict]) -> dict:
    """The decision that stands for an opportunity: its first fill when the idea was taken, else its first decision."""
    ms = sorted(members, key=lambda x: x.get("ts") or 0.0)
    return next((d for d in ms if d.get("status") == "filled"), ms[0])


def opportunities(decisions: list[dict]) -> list[dict]:
    """Collapse repeated decisions into opportunities: one per (IST day, agent, symbol, structure, direction, book).

    The same idea is re-proposed every scan (e.g. 'agent already has 5 open trades' 21 times), so counting decisions
    would inflate every sample. The representative is the fill when the idea was taken, else its first decision."""
    groups: dict[tuple, dict] = {}
    for d in sorted(decisions, key=lambda x: x.get("ts") or 0.0):
        k = group_key(d)
        g = groups.setdefault(k, {"first": d, "n": 0, "cats": {}, "taken": None})
        g["n"] += 1
        g["cats"][d.get("cat")] = g["cats"].get(d.get("cat"), 0) + 1
        if d.get("status") == "filled" and g["taken"] is None:
            g["taken"] = d
    out = []
    for g in groups.values():
        rep = g["taken"] or g["first"]
        out.append({**rep, "repeats": g["n"], "cats_seen": g["cats"], "outcome": TAKEN if g["taken"] else rep.get("cat")})
    return sorted(out, key=lambda x: -(x.get("ts") or 0.0))


# ------------------------------------------------------------------ path replay
def entry_prices(leg: dict) -> dict[str, float]:
    """Entry three ways: decision price (best), the quote the fund saw crossed (base), base + 2x slippage (worst)."""
    ref = float(leg["ref"])
    side, product = leg["side"], leg["product"]
    base = fill_price(ref, side, product, leg.get("bid"), leg.get("ask"))
    k = 2 * slip_bps(product) / 1e4
    worst = base * (1 + k) if side == "buy" else base * (1 - k)
    return {"best": ref, "base": base, "worst": worst}


def _scaled(a: np.ndarray | None, ratio: float) -> np.ndarray | None:
    if a is None or not len(a):
        return None
    out = np.array(a, float, copy=True)
    out[:, 1:5] *= ratio
    return out


def walk_intraday(bars: np.ndarray | None, start_ts: float, d: int, stop: float | None, target: float | None,
                  time_exit: float | None) -> dict:
    """Replay an intraday plan on the decision day's 5-minute bars (rows t, o, h, l, c[, v]; t = bar start, UTC epoch).
    The bar in progress at the decision counts as the entry bar (no gap test on it); a target needs a trade through."""
    if bars is None or not len(bars):
        return {"state": "na", "why": "no 5-minute bars for the decision day"}
    day = ist_day(start_ts)
    rows = [b for b in bars if ist_day(b[0]) == day and b[0] >= start_ts - 300 and _minute(b[0]) < EOD_MIN]
    if not rows:
        return {"state": "na", "why": "no 5-minute bars after the decision"}
    first = True
    for b in rows:
        t, o, h, lo, c = (float(x) for x in b[:5])
        if not first:
            if stop is not None and (o - stop) * d <= 0:
                return {"state": "final", "px": o, "why": "stop (gap)", "t": t, "stop": True}
            if target is not None and (o - target) * d >= 0:
                return {"state": "final", "px": o, "why": "target (gap)", "t": t, "stop": False}
        if stop is not None and ((lo if d > 0 else h) - stop) * d <= 0:
            return {"state": "final", "px": stop, "why": "stop", "t": t, "stop": True}
        if target is not None and ((h if d > 0 else lo) - target) * d > 0:
            return {"state": "final", "px": target, "why": "target", "t": t, "stop": False, "limit": True}
        if time_exit and t + 300 >= time_exit:
            return {"state": "final", "px": c, "why": "time", "t": t, "stop": False}
        first = False
    last = rows[-1]
    if _minute(last[0]) >= EOD_MIN - 5:
        return {"state": "final", "px": float(last[4]), "why": "intraday square-off 15:15", "t": float(last[0]), "stop": False}
    return {"state": "running", "px": float(last[4]), "why": "session not finished in the data", "t": float(last[0]), "stop": False}


def walk_library_swing(daily: np.ndarray | None, start_ts: float, d: int, entry: float, plan: dict) -> dict:
    """The strategy library's own end-of-day exits on daily bars after the entry session."""
    if daily is None or len(daily) < 2:
        return {"state": "na", "why": "no daily history"}
    stop = plan.get("stop")
    if stop is None:
        return {"state": "na", "why": "plan has no stop"}
    fr = Frame("cf", daily[:, 0], daily[:, 1], daily[:, 2], daily[:, 3], daily[:, 4], daily[:, 5], False)
    days = (daily[:, 0] // 86400).astype(np.int64)
    js = np.nonzero(days > ist_day(start_ts))[0]
    p = Position(d, entry, float(stop), plan.get("target"), plan.get("max_bars"), plan.get("trail_atr"), plan.get("exit_rule"),
                 1, float(plan.get("risk_ps") or abs(entry - float(stop))), 0)
    for j in js:
        hit = check_bar(p, fr.o[j], fr.h[j], fr.l[j], first_bar=False)
        if hit is None:
            hit = after_close(p, fr, int(j))
        if hit is not None:
            return {"state": "final", "px": float(hit[0]), "why": hit[1], "t": float(fr.t[j]), "stop": hit[1].startswith("stop"),
                    "limit": hit[1] == "target", "sessions": int(np.searchsorted(js, j) + 1)}
    if not len(js):
        return {"state": "running", "px": float(fr.c[-1]), "why": "no session after the entry yet", "t": float(fr.t[-1]),
                "stop": False, "sessions": 0}
    return {"state": "running", "px": float(fr.c[js[-1]]), "why": "horizon not reached", "t": float(fr.t[js[-1]]), "stop": False,
            "sessions": len(js)}


def walk_generic_swing(daily: np.ndarray | None, start_ts: float, d: int, stop: float | None, target: float | None,
                       max_sessions: int, trail_pct: float | None) -> dict:
    """Stop / target with gaps, a percentage trail at each close (TSMOM_FUT style) and a session limit."""
    if daily is None or len(daily) < 2:
        return {"state": "na", "why": "no daily history"}
    if stop is None:
        return {"state": "na", "why": "plan has no stop"}
    days = (daily[:, 0] // 86400).astype(np.int64)
    js = np.nonzero(days > ist_day(start_ts))[0]
    st = float(stop)
    n = 0
    for j in js:
        t, o, h, lo, c = (float(x) for x in daily[j, :5])
        if (o - st) * d <= 0:
            return {"state": "final", "px": o, "why": "stop (gap)", "t": t, "stop": True, "sessions": n + 1}
        if target is not None and (o - target) * d >= 0:
            return {"state": "final", "px": o, "why": "target (gap)", "t": t, "stop": False, "sessions": n + 1}
        if ((lo if d > 0 else h) - st) * d <= 0:
            return {"state": "final", "px": st, "why": "stop", "t": t, "stop": True, "sessions": n + 1}
        if target is not None and ((h if d > 0 else lo) - target) * d >= 0:
            return {"state": "final", "px": float(target), "why": "target", "t": t, "stop": False, "limit": True, "sessions": n + 1}
        if trail_pct:
            dist = float(trail_pct) / 100.0 * c
            st = max(st, c - dist) if d > 0 else min(st, c + dist)
        n += 1
        if n >= max_sessions:
            return {"state": "final", "px": c, "why": "time", "t": t, "stop": False, "sessions": n}
    last = daily[js[-1]] if len(js) else daily[-1]
    return {"state": "running", "px": float(last[4]), "why": "horizon not reached", "t": float(last[0]), "stop": False, "sessions": n}


def counterfactual(dec: dict, bars5: np.ndarray | None, daily: np.ndarray | None, *, nav: float,
                   library: set[str]) -> tuple[str, dict]:
    """(state, result) of replaying one decision. state: final | running | na. R is net of charges, per the size the
    CIO gave it (or a probation-size nominal when it was rejected before sizing)."""
    snap = dec.get("snap") or {}
    legs = snap.get("legs") or []
    st = dec.get("structure")
    if st not in SINGLE or len(legs) != 1:
        return "na", {"why": "option or multi-leg structure: there is no option price history to replay it on"}
    leg = legs[0]
    unit_risk = float(snap.get("unit_risk") or 0.0)
    if unit_risk <= 0 or not leg.get("ref"):
        return "na", {"why": "no defined risk"}
    plan = snap.get("plan") or {}
    d = 1 if leg["side"] == "buy" else -1
    ratio = 1.0
    if leg.get("kind") == "FUT":
        if not leg.get("spot"):
            return "na", {"why": "futures decision without the underlying's price at the time"}
        ratio = float(leg["ref"]) / float(leg["spot"])
    units = max(int(leg.get("units") or 1), 1)
    n = int(dec.get("n") or 0)
    sized = n >= 1
    if not sized:
        n = max(1, int(NOMINAL_RISK * nav // unit_risk))
    qty = n * units
    E = entry_prices(leg)
    stop, target = plan.get("stop"), plan.get("target")
    if stop is None and plan.get("stop_r") is not None:
        stop = E["base"] - d * abs(float(plan["stop_r"])) * unit_risk / units
    ts = float(dec["ts"])
    if st == "EQ_MIS":
        res, method = walk_intraday(_scaled(bars5, ratio), ts, d, stop, target, plan.get("time_exit")), "5-minute bars, intraday plan"
    elif dec.get("agent") in library and ({"max_bars", "exit_rule", "trail_atr"} & set(plan)):
        res, method = walk_library_swing(_scaled(daily, ratio), ts, d, E["base"], plan), "daily bars, the strategy library's exit rules"
    else:
        res = walk_generic_swing(_scaled(daily, ratio), ts, d, stop, target, int(plan.get("max_sessions") or DEFAULT_SESSIONS),
                                 plan.get("trail_pct"))
        method = "daily bars, stop / target / session limit" + (" on the underlying x basis" if ratio != 1.0 else "")
    if res["state"] == "na":
        return "na", {"why": res["why"], "method": method}
    seg = PRODUCT_SEGMENT[leg["product"]]
    exit_side = "sell" if d > 0 else "buy"
    raw = float(res["px"])
    if res.get("limit"):
        xpx = raw                                            # a resting target fills at its limit
    else:
        xpx = fill_price(raw, exit_side, leg["product"], stop_exit=bool(res.get("stop")))
    out = {"method": method, "exit": res["why"], "exit_t": res.get("t"), "exit_px": round(xpx, 4), "sessions": res.get("sessions"),
           "n": n, "sized": sized, "ratio": round(ratio, 6)}
    for k, epx in E.items():
        ch = breakdown(leg["side"], qty, epx, seg)["total"] + breakdown(exit_side, qty, xpx, seg)["total"]
        out[f"r_{k}"] = round(((xpx - epx) * d * qty - ch) / (n * unit_risk), 4)
        if k == "base":
            out["entry_px"], out["charges"] = round(epx, 4), round(ch, 2)
    out["r"] = out.pop("r_base")
    return res["state"], out


# ------------------------------------------------------------------ summaries
MIN_T_SESSIONS = 5                      # a day-clustered t on fewer sessions is not shown (2 sessions gave t = 14.9)


def shown_t(ct: dict | None) -> float | None:
    """The clustered t to display: None below MIN_T_SESSIONS sessions (clustered_t returns 0 for one session, and a
    t on 2 to 4 clusters has 1 to 3 degrees of freedom)."""
    if not ct or ct.get("groups", 0) < MIN_T_SESSIONS:
        return None
    return round(float(ct["t"]), 2)


def _verdict(cat: str, mean: float, t: float, n_groups: int) -> str:
    if cat == TAKEN:
        return "taken trades (replayed for calibration)"
    if n_groups < 5:
        return "too few sessions"
    if t <= -T_CUT:
        return "saved money: the blocked ideas lost"
    if t >= T_CUT:
        return "cost money: the blocked ideas won"
    return "inconclusive"


def summarize_cf(opps: list[dict]) -> dict:
    """Group final counterfactuals by deciding gate and by agent; clustered by IST day (ideas the same day are not
    independent). The verdict needs |t| >= 2 with at least 5 sessions."""
    by: dict[str, dict[str, list]] = {"cat": defaultdict(list), "agent": defaultdict(list)}
    running = defaultdict(int)
    na = defaultdict(int)
    for o in opps:
        cat = o.get("outcome") or o.get("cat") or "other"
        if o.get("cf_state") == "running":
            running[cat] += 1
            continue
        if o.get("cf_state") == "na":
            na[cat] += 1
            continue
        cf = o.get("cf") or {}
        if o.get("cf_state") != "final" or cf.get("r") is None:
            continue
        by["cat"][cat].append(o)
        if cat != TAKEN:
            by["agent"][o.get("agent") or "?"].append(o)

    def block(items: list[dict], cat: str) -> dict:
        rs = [float(x["cf"]["r"]) for x in items]
        ct = clustered_t(rs, [x.get("day") for x in items])
        best = [x["cf"].get("r_best") for x in items if x["cf"].get("r_best") is not None]
        worst = [x["cf"].get("r_worst") for x in items if x["cf"].get("r_worst") is not None]
        return {"n": len(rs), "sessions": ct["groups"], "mean_r": round(ct["mean"], 4), "t": shown_t(ct),
                "sum_r": round(sum(rs), 3), "win_rate": round(sum(1 for r in rs if r > 0) / len(rs), 3) if rs else None,
                "mean_best": round(float(np.mean(best)), 4) if best else None, "mean_worst": round(float(np.mean(worst)), 4) if worst else None,
                "verdict": _verdict(cat, ct["mean"], ct["t"], ct["groups"])}

    cats = [{"cat": c, **block(v, c), "running": running.get(c, 0), "na": na.get(c, 0)} for c, v in by["cat"].items()]
    for c in set(running) | set(na):
        if c not in by["cat"]:
            cats.append({"cat": c, "n": 0, "sessions": 0, "mean_r": None, "t": None, "sum_r": 0.0, "win_rate": None,
                         "mean_best": None, "mean_worst": None, "verdict": "nothing final yet", "running": running.get(c, 0),
                         "na": na.get(c, 0)})
    agents = [{"agent": a, **block(v, "vetoed")} for a, v in by["agent"].items()]
    cats.sort(key=lambda x: -(x["n"] + x["running"]))
    agents.sort(key=lambda x: -x["n"])
    return {"by_gate": cats, "by_agent": agents}


def calibration(opps: list[dict], actual_r: dict[tuple[str, int], float]) -> dict:
    """Replayed R of taken ideas against the trade's real R: how far the replay is from the fund's real fills/exits."""
    pairs = []
    for o in opps:
        if o.get("outcome") != TAKEN or o.get("cf_state") != "final":
            continue
        m = TRADE_RE.search(o.get("why") or "")
        if not m:
            continue
        a = actual_r.get((o.get("book") or "live", int(m.group(1))))
        r = (o.get("cf") or {}).get("r")
        if a is None or r is None:
            continue
        pairs.append((float(r), float(a), o.get("agent")))
    if not pairs:
        return {"n": 0}
    diff = np.array([p[0] - p[1] for p in pairs])
    return {"n": len(pairs), "mean_diff_r": round(float(diff.mean()), 4), "mae_r": round(float(np.abs(diff).mean()), 4),
            "corr": round(float(np.corrcoef([p[0] for p in pairs], [p[1] for p in pairs])[0, 1]), 3) if len(pairs) > 2 and
            np.std([p[0] for p in pairs]) > 0 and np.std([p[1] for p in pairs]) > 0 else None}


# ------------------------------------------------------------------ signal decay (closed trades)
def decompose(trade: dict, fills: list[dict]) -> dict | None:
    """Signal R (fills at their reference prices), execution R (fills against those), charges R, net R. For a flat trade
    the signed cash flows are the P&L whatever the product, so the identity net = signal + execution + charges holds."""
    risk = float(trade.get("risk_inr") or 0.0)
    if risk <= 0 or not fills:
        return None
    g_ref = g_fill = ch = 0.0
    for f in fills:
        s = 1.0 if f.get("side") == "sell" else -1.0
        q, px = float(f.get("qty") or 0), float(f.get("price") or 0.0)
        ref = float(f.get("ref") or px)
        g_ref += s * q * ref
        g_fill += s * q * px
        ch += float(f.get("charges") or 0.0)
    return {"signal_r": g_ref / risk, "exec_r": (g_fill - g_ref) / risk, "charges_r": -ch / risk, "net_r": (g_fill - ch) / risk,
            "gross_inr": g_fill, "charges_inr": ch}


HORIZONS = ("5m", "30m", "close", "1d", "3d")


def markouts(d: int, fill_px: float, fill_ts: float, risk_ps: float, bars5: np.ndarray | None, daily: np.ndarray | None,
             ratio: float = 1.0) -> dict:
    """Signed price move after an entry fill, in bp and in R (risk per unit): +5 and +30 minutes (5-minute bars of the
    fill session), the fill session's close, and the close 1 and 3 sessions later."""
    out: dict[str, dict] = {}
    if fill_px <= 0:
        return out
    day = ist_day(fill_ts)

    def put(name: str, px: float) -> None:
        px *= ratio
        out[name] = {"bps": round(d * (px / fill_px - 1) * 1e4, 2), "r": round(d * (px - fill_px) / risk_ps, 4) if risk_ps > 0 else None}

    if bars5 is not None and len(bars5):
        for name, h in (("5m", 300), ("30m", 1800)):
            tgt = fill_ts + h
            best = None
            for b in bars5:
                end = float(b[0]) + 300
                if ist_day(b[0]) != day or end <= fill_ts or end > tgt + 1:
                    continue
                best = b
            if best is not None and float(best[0]) + 300 >= tgt - 150:
                put(name, float(best[4]))
    if daily is not None and len(daily):
        days = (daily[:, 0] // 86400).astype(np.int64)
        same = np.nonzero(days == day)[0]
        if len(same) and _minute(fill_ts) < 15 * 60 + 30:
            put("close", float(daily[same[-1], 4]))
        after = np.nonzero(days > day)[0]
        if len(after) >= 1:
            put("1d", float(daily[after[0], 4]))
        if len(after) >= 3:
            put("3d", float(daily[after[2], 4]))
    return out


def summarize_decay(rows: list[dict], lab: dict | None = None) -> list[dict]:
    """Per agent and book: mean signal / execution / charges / net R, the CIO's forecast against the outcome, the lab's
    expectancy against live, and the mean markout curve."""
    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        groups[(r["agent"], r["book"])].append(r)
    out = []
    labs = (lab or {}).get("agents") or {}
    for (agent, book), items in groups.items():
        def m(k: str):
            v = [x[k] for x in items if x.get(k) is not None and math.isfinite(x[k])]
            return round(float(np.mean(v)), 4) if v else None
        fc = [x for x in items if x.get("forecast") is not None]
        bias = round(float(np.mean([x["net_r"] - x["forecast"] for x in fc])), 4) if fc else None
        mk = {}
        for h in HORIZONS:
            v = [x["mk"][h]["r"] for x in items if (x.get("mk") or {}).get(h) and x["mk"][h].get("r") is not None]
            b = [x["mk"][h]["bps"] for x in items if (x.get("mk") or {}).get(h)]
            mk[h] = {"r": round(float(np.mean(v)), 4) if v else None, "bps": round(float(np.mean(b)), 2) if b else None, "n": len(b)}
        ct = clustered_t([x["net_r"] for x in items], [x.get("day") for x in items])
        la = labs.get(agent) or {}
        lab_r = la.get("avg_r")
        net = m("net_r")
        out.append({"agent": agent, "book": book, "n": len(items), "sessions": ct["groups"], "signal_r": m("signal_r"),
                    "exec_r": m("exec_r"), "charges_r": m("charges_r"), "net_r": net, "t": shown_t(ct),
                    "forecast_r": m("forecast"), "forecast_bias": bias, "lab_r": lab_r,
                    "lab_gap": round(net - float(lab_r), 4) if net is not None and lab_r is not None else None,
                    "lab_n": la.get("n"), "markouts": mk})
    return sorted(out, key=lambda x: (x["book"] != "live", -x["n"]))
