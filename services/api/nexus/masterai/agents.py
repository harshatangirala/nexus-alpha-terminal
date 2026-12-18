"""Agents (pods) of the Master AI fund. Each one turns live data into trade proposals with a probability and a payoff.

* 13 strategy-library agents (nexus/strategies/library.py): the same entry functions the quant desk replays, run here
  on the F&O stock universe (5-minute bars from the live board, daily bars from the history cache).
* 10 fund agents: futures time-series momentum, futures open-interest buildup, cointegrated pairs in futures, cash-futures
  carry arbitrage, index iron condors on the volatility risk premium, long straddles when implied volatility is cheap
  against a GARCH forecast, a Colab-trained model's signals, and (added 2026-12-16) three relative-value desks: index calendar
  spreads against cost of carry, put-call-futures parity (conversions and reversals), and a market-neutral residual
  reversal basket in stock futures.

Agents only propose. The CIO sizes (Kelly on the calibrated probability), the risk manager can veto, and the engine
fills the orders on paper. ``scan`` runs in a worker thread on a snapshot (ScanCtx); it must not touch live objects.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from ..sessions import IST
from ..strategies import sim as S
from ..strategies.frame import Frame
from ..strategies.library import LIBRARY, Spec
from . import quantlib as Q
from .costs import breakdown
from .history import HistoryStore

YEAR_S = 365.0 * 86400.0
SIDE_KEYS = ("ltp", "chg", "iv", "oi", "oic", "vol", "bid", "ask", "delta", "gamma", "theta", "vega", "sid", "pc", "bq", "aq")
INDEX_KEY, VIX_KEY = "dhan:IDX_I:13", "dhan:IDX_I:21"


# ------------------------------------------------------------------ data passed to agents
@dataclass
class LegSpec:
    inst: dict
    side: str                 # buy | sell
    units: int                # quantity per size unit (1 share, or one lot)
    ref: float
    bid: float | None = None
    ask: float | None = None
    src: str = ""


@dataclass
class Proposal:
    agent: str
    sym: str
    structure: str
    direction: int
    legs: list[LegSpec]
    unit_risk: float          # rupees at risk per size unit (stop distance, or the structure's max loss)
    b: float                  # payoff ratio: expected win / expected loss, in R
    thesis: str
    plan: dict
    p_raw: float | None = None
    features: dict = field(default_factory=dict)
    max_n: int = 10**9
    sizing: str = "risk"      # risk | notional
    unit_notional: float = 0.0
    notional_budget: float | None = None
    priority: float = 0.0
    tag: str = ""


@dataclass
class ScanCtx:
    now: float
    minute: int
    today: int
    today_t: int
    session: bool
    stocks: dict
    unds: dict
    idx: dict
    chains: dict
    hist: HistoryStore
    vol: dict
    regime: dict
    r: float
    held: dict
    traded_today: set
    month_start: bool
    signals: dict | None
    params: dict
    open_trades: list = field(default_factory=list)
    _cache: dict = field(default_factory=dict)

    def is_held(self, agent: str, sym: str) -> bool:
        return sym in self.held.get(agent, set())


# ------------------------------------------------------------------ instruments
def eq_inst(s: dict, product: str) -> dict:
    return {"key": s["key"], "sym": s["sym"], "kind": "EQ", "product": product, "lot": 1, "und": s["sym"], "index": False,
            "spot_key": s["key"]}


def fut_inst(u: dict, f: dict) -> dict:
    return {"key": f["key"], "sym": f["sym"], "kind": "FUT", "product": "FUT", "lot": int(f["lot"]), "und": u["sym"],
            "expiry": f["exp"], "index": u["kind"] == "I", "spot_key": u["spot_key"]}


def opt_inst(u: dict, exp: str, strike: float, right: str, sid: str) -> dict:
    d = date.fromisoformat(exp)
    k = int(strike) if float(strike).is_integer() else strike
    return {"key": f"dhan:{u['exch']}_FNO:{sid}", "sym": f"{u['sym']} {d.day:02d}{d.strftime('%b').upper()} {k} {right}",
            "kind": right, "product": "OPT", "lot": int(u["lot"]), "und": u["sym"], "expiry": exp, "strike": float(strike),
            "index": u["kind"] == "I", "spot_key": u["spot_key"], "right": right}


def side_dict(lst) -> dict | None:
    return dict(zip(SIDE_KEYS, lst)) if lst else None


def opt_ref(s: dict | None) -> tuple[float | None, float | None, float | None]:
    """(reference price, bid, ask) of one chain side: traded LTP, else a sane bid/ask mid."""
    if not s:
        return None, None, None
    b, a = s.get("bid"), s.get("ask")
    quote_ok = bool(b and a and a >= b and a <= b * 1.5 + 0.5)
    if s.get("ltp") and (s.get("vol") or 0) > 0:
        return float(s["ltp"]), (b if quote_ok else None), (a if quote_ok else None)
    if quote_ok:
        return (a + b) / 2, b, a
    return None, None, None


def years_to(exp_ts: float, now: float) -> float:
    return max(exp_ts - now, 0.0) / YEAR_S


def regime_feats(ctx: ScanCtx) -> dict:
    g = ctx.regime
    return {"mkt_up": 1.0 if g.get("market_up") else 0.0, "vix": g.get("vix"), "nifty_r20": g.get("nifty_r20")}


def stock_feats(s: dict) -> dict:
    c = s.get("ctx") or {}
    return {"atr_pct": c.get("atr_pct"), "r20d": c.get("r20d"), "rsi_d": c.get("rsi_d")}


def today_bar(s: dict, ctx: ScanCtx) -> tuple | None:
    """Today's (o, h, l, c, v) from the live row, if it has traded today."""
    if not s.get("ts") or not s.get("last") or not s.get("op"):
        return None
    if datetime.fromtimestamp(s["ts"], timezone.utc).astimezone(IST).date().toordinal() != ctx.today:
        return None
    return (s["op"], s.get("hi") or s["last"], s.get("lo") or s["last"], s["last"], float(s.get("vol") or 0.0))


def daily_frames(ctx: ScanCtx) -> dict[str, Frame]:
    """Daily frames of the F&O stocks with today's live bar, built once per scan."""
    if "daily" in ctx._cache:
        return ctx._cache["daily"]
    out = {}
    for k, s in ctx.stocks.items():
        a = ctx.hist.with_today(k, today_bar(s, ctx), ctx.today_t)
        if a is None or len(a) < 60:
            continue
        out[k] = Frame(k, a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], False, s["sym"], s.get("ind") or "")
    ctx._cache["daily"] = out
    return out


def intraday_frames(ctx: ScanCtx) -> dict[str, Frame]:
    """5-minute frames (completed bars only, 09:15-15:30 IST) from the live board's bar history."""
    if "intra" in ctx._cache:
        return ctx._cache["intra"]
    out = {}
    for k, s in ctx.stocks.items():
        b5 = s.get("b5")
        if not b5:
            continue
        rows = [b for b in b5 if b[0] + 300 <= ctx.now]
        if len(rows) < 20:
            continue
        a = np.asarray(rows, float)
        fr = Frame(k, a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], True, s["sym"], s.get("ind") or "")
        keep = (fr.minute >= 9 * 60 + 15) & (fr.minute < 15 * 60 + 30)
        out[k] = fr if keep.all() else fr.subset(keep)
    ctx._cache["intra"] = out
    return out


# ------------------------------------------------------------------ base class
class Agent:
    id = ""
    name = ""
    family = ""
    style = ""                # intraday | swing | options | arb | ml
    instruments = ""
    thesis = ""
    source = ""
    hull = ""                 # textbook chapters the method uses
    schedule = "eod"          # bar5 | eod | times | every
    times: tuple[int, ...] = ()
    every_s = 300
    window: tuple[int, int] | None = None
    max_open = 4

    def meta(self) -> dict:
        return {"id": self.id, "name": self.name, "family": self.family, "style": self.style, "instruments": self.instruments,
                "thesis": self.thesis, "source": self.source, "hull": self.hull, "schedule": self.schedule,
                "times": list(self.times), "window": self.window, "max_open": self.max_open}

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        return []

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        """End-of-day review of an open trade (swing agents). May update trade['plan'] in place."""
        return None


# ------------------------------------------------------------------ strategy-library agents
class LibraryIntraday(Agent):
    style = "intraday"
    schedule = "bar5"

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        self.id, self.name, self.family = spec.id, spec.name, spec.family
        self.thesis, self.source = spec.thesis, spec.source
        self.instruments = "F&O stocks, intraday (MIS), long and short"
        self.window = spec.window
        self.max_open = spec.max_positions
        self.hull = "-"

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        for k, fr in intraday_frames(ctx).items():
            s = ctx.stocks[k]
            if (self.id, s["sym"]) in ctx.traded_today or not len(fr) or fr.day[-1] != ctx.today:
                continue
            i = len(fr) - 1
            if i < 1 or (self.spec.window and not self.spec.window[0] <= fr.minute[i] <= self.spec.window[1]):
                continue
            if fr.t[i] + 300 < ctx.now - 330:          # only the bar that just closed
                continue
            e = self.spec.fn(fr, i, ctx.regime)
            if e is None or (e.side < 0 and not self.spec.allow_short):
                continue
            ref = s.get("last")
            if not ref or (ref - e.stop) * e.side <= 0 or (e.target is not None and (e.target - ref) * e.side <= 0):
                continue
            risk = abs(ref - e.stop)
            b = abs(e.target - ref) / risk if e.target is not None else 1.0
            plan = {"stop": e.stop, "target": e.target, "eod": True, "risk_ps": risk}
            if e.max_bars:
                plan["time_exit"] = ctx.now + e.max_bars * 300
            out.append(Proposal(self.id, s["sym"], "EQ_MIS", e.side,
                                [LegSpec(eq_inst(s, "MIS"), "buy" if e.side > 0 else "sell", 1, ref, src="live")],
                                risk, b, e.reason, plan,
                                features={**e.features, **stock_feats(s), **regime_feats(ctx)},
                                priority=abs(e.features.get("vol_ratio", 1.0) or 1.0)))
        return out


class LibrarySwing(Agent):
    style = "swing"
    schedule = "eod"

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        self.id, self.name, self.family = spec.id, spec.name, spec.family
        self.thesis, self.source = spec.thesis, spec.source
        self.instruments = "F&O stocks, delivery (CNC), long only"
        self.max_open = spec.max_positions
        self.hull = "-"

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        for k, fr in daily_frames(ctx).items():
            s = ctx.stocks[k]
            if ctx.is_held(self.id, s["sym"]) or len(fr) <= self.spec.warmup or fr.day[-1] != ctx.today:
                continue
            i = len(fr) - 1
            if fr.recent_split(i, self.spec.warmup):
                continue
            e = self.spec.fn(fr, i, ctx.regime)
            if e is None or e.side < 0:
                continue
            ref = s["last"]
            if (ref - e.stop) <= 0:
                continue
            risk = ref - e.stop
            b = (e.target - ref) / risk if e.target is not None else 1.5
            plan = {"stop": e.stop, "target": e.target, "max_bars": e.max_bars, "trail_atr": e.trail_atr,
                    "exit_rule": e.exit_rule, "risk_ps": risk, "entry_day": ctx.today, "bars_held": 0}
            out.append(Proposal(self.id, s["sym"], "EQ_CNC", 1, [LegSpec(eq_inst(s, "CNC"), "buy", 1, ref, src="live")],
                                risk, max(b, 0.3), e.reason, plan, features={**e.features, **stock_feats(s), **regime_feats(ctx)}))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        if plan.get("entry_day") == ctx.today or plan.get("last_eod") == ctx.today:
            return None
        key = trade["legs"][0]["key"]
        fr = daily_frames(ctx).get(key)
        if fr is None or not len(fr) or fr.day[-1] != ctx.today:
            return None
        lg = trade["legs"][0]
        p = S.Position(1, lg["avg"], plan.get("stop") or 0.0, plan.get("target"), plan.get("max_bars"), plan.get("trail_atr"),
                       plan.get("exit_rule"), abs(lg["qty"]), plan.get("risk_ps") or 0.0, int(plan.get("bars_held") or 0))
        hit = S.after_close(p, fr, len(fr) - 1)
        plan["stop"], plan["bars_held"], plan["last_eod"] = p.stop, p.bars_held, ctx.today
        return hit[1] if hit else None


class LibraryRebalance(Agent):
    style = "swing"
    schedule = "eod"

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        self.id, self.name, self.family = spec.id, spec.name, spec.family
        self.thesis, self.source = spec.thesis, spec.source
        self.instruments = "F&O stocks, delivery (CNC) basket, monthly"
        self.max_open = spec.max_positions
        self.hull = "ch 3.5 (the basket's beta can be hedged with NIFTY futures)"

    def targets(self, ctx: ScanCtx) -> list[str] | None:
        if "rb_" + self.id in ctx._cache:
            return ctx._cache["rb_" + self.id]
        frames = {k: f for k, f in daily_frames(ctx).items() if len(f) > self.spec.warmup and f.day[-1] == ctx.today}
        if len(frames) < 5:
            return None
        idx = {k: len(f) - 1 for k, f in frames.items()}
        out = [ctx.stocks[k]["sym"] for k in self.spec.fn(frames, idx, ctx.regime)]
        ctx._cache["rb_" + self.id] = out
        return out

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        if not ctx.month_start:
            return []
        want = self.targets(ctx)
        if want is None:
            return []
        by_sym = {s["sym"]: s for s in ctx.stocks.values()}
        out = []
        for sym in want:
            if ctx.is_held(self.id, sym) or sym not in by_sym:
                continue
            s = by_sym[sym]
            ref = s["last"]
            out.append(Proposal(self.id, sym, "EQ_CNC", 1, [LegSpec(eq_inst(s, "CNC"), "buy", 1, ref, src="live")],
                                ref * S.NOMINAL_RISK, 1.0, f"Monthly rebalance: {self.name} holds {sym} this month", {"rebalance": True},
                                features={**stock_feats(s), **regime_feats(ctx)}, sizing="notional", unit_notional=ref,
                                notional_budget=None))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        if not ctx.month_start:
            return None
        want = self.targets(ctx)
        if want is not None and trade["sym"] not in want:
            return "monthly rebalance"
        return None


# ------------------------------------------------------------------ fund agents
def _near_fut(u: dict, min_dte: float = 3.0) -> dict | None:
    """Nearest futures contract with a live price and at least min_dte days to expiry (else the next month)."""
    for f in u.get("futs") or []:
        if f.get("last") and (f.get("dte_days") or 0.0) >= min_dte:
            return f
    return None


def _atr_pct(s: dict) -> float | None:
    return (s.get("ctx") or {}).get("atr_pct")


class TsMomFut(Agent):
    id, name, family, style = "TSMOM_FUT", "Futures time-series momentum", "trend", "swing"
    instruments = "Stock futures (near month), long and short"
    thesis = ("Assets that have risen over 1-12 months tend to keep rising and fallers keep falling (time-series momentum). "
              "All four look-backs must agree and price must sit on the right side of its 50- and 200-day averages.")
    source = "Moskowitz, Ooi & Pedersen (2012) Time series momentum; Hurst, Ooi & Pedersen (2017) A century of evidence"
    hull = "ch 2-3 (futures mechanics, rolling the hedge)"
    max_open = 4

    def _score(self, c: np.ndarray) -> tuple[float, float] | None:
        if len(c) < 260:
            return None
        rs = [c[-1] / c[-1 - k] - 1 for k in (21, 63, 126, 252)]
        lr = np.diff(np.log(c[-61:]))
        vol = float(lr.std(ddof=1) * math.sqrt(252)) if len(lr) > 10 else 0.0
        if vol <= 0:
            return None
        return float(np.mean(np.sign(rs))), rs[2] / vol

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        cands = []
        for k, fr in daily_frames(ctx).items():
            s = ctx.stocks[k]
            u = ctx.unds.get(s["sym"])
            if u is None or ctx.is_held(self.id, s["sym"]) or fr.day[-1] != ctx.today:
                continue
            sc = self._score(fr.c)
            if sc is None:
                continue
            score, strength = sc
            s50, s200 = fr.ind("sma:50")[-1], fr.ind("sma:200")[-1]
            c = fr.c[-1]
            if score >= 1.0 and c > s50 > s200:
                cands.append((abs(strength), 1, s, u))
            elif score <= -1.0 and c < s50 < s200:
                cands.append((abs(strength), -1, s, u))
        cands.sort(key=lambda x: -x[0])
        out = []
        for strength, side, s, u in cands[:4]:
            f = _near_fut(u, 5.0)
            atr = _atr_pct(s)
            if f is None or not atr:
                continue
            ref = f["last"]
            stop_d = 3.0 * atr / 100 * ref
            plan = {"stop": ref - side * stop_d, "trail_pct": 3.0 * atr, "max_sessions": 20, "entry_day": ctx.today,
                    "roll_exit": True}
            out.append(Proposal(self.id, s["sym"], "FUT", side,
                                [LegSpec(fut_inst(u, f), "buy" if side > 0 else "sell", int(f["lot"]), ref, src="live")],
                                stop_d * f["lot"], 2.0,
                                f"{'Up' if side > 0 else 'Down'}trend on every look-back (1, 3, 6, 12 months); "
                                f"6-month return / volatility {strength:.2f}", plan,
                                features={**stock_feats(s), **regime_feats(ctx), "strength": round(strength, 3)},
                                max_n=3, priority=strength))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        if plan.get("entry_day") == ctx.today or plan.get("last_eod") == ctx.today:
            return None
        plan["last_eod"] = ctx.today
        plan["sessions"] = int(plan.get("sessions") or 0) + 1
        s = next((x for x in ctx.stocks.values() if x["sym"] == trade["sym"]), None)
        fr = daily_frames(ctx).get(s["key"]) if s else None
        if fr is not None:
            sc = self._score(fr.c)
            if sc and sc[0] * trade["side"] <= 0:
                return "trend no longer agrees"
        lg = trade["legs"][0]
        mk = lg.get("mark")
        if mk and plan.get("trail_pct"):
            d = plan["trail_pct"] / 100 * mk
            plan["stop"] = max(plan["stop"], mk - d) if trade["side"] > 0 else min(plan["stop"], mk + d)
        if plan["sessions"] >= plan.get("max_sessions", 20):
            return "time"
        return None


class FutOI(Agent):
    id, name, family, style = "FUT_OI", "Futures open-interest buildup", "momentum", "swing"
    instruments = "Stock futures (near month), long and short"
    thesis = ("A strong price move on rising open interest (long or short buildup) means new positions are being opened "
              "in that direction; the agent follows it for a few sessions with an ATR stop.")
    source = "Bessembinder & Seguin (1993) volume, OI and volatility; NSE participant-OI practice"
    hull = "ch 2.6 (open interest)"
    max_open = 4

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        cands = []
        for u in ctx.unds.values():
            if u["kind"] != "S" or ctx.is_held(self.id, u["sym"]):
                continue
            f = _near_fut(u, 3.0)
            s = ctx.stocks.get(u["spot_key"])
            if f is None or s is None:
                continue
            d = f.get("d") or {}
            bu, oic, chg = d.get("bu"), d.get("oic"), d.get("chg")
            hi, lo, last = f.get("hi"), f.get("lo"), f.get("last")
            if bu not in (1, 2) or oic is None or chg is None or not hi or not lo or hi <= lo:
                continue
            pos = (last - lo) / (hi - lo)
            if bu == 1 and chg >= 1.5 and oic >= 5 and pos >= 0.75:
                cands.append((chg * oic, 1, u, f, s))
            elif bu == 2 and chg <= -1.5 and oic >= 5 and pos <= 0.25:
                cands.append((-chg * oic, -1, u, f, s))
        cands.sort(key=lambda x: -x[0])
        out = []
        for score, side, u, f, s in cands[:2]:
            atr = _atr_pct(s)
            if not atr:
                continue
            ref = f["last"]
            d = f.get("d") or {}
            stop_d = 1.5 * atr / 100 * ref
            plan = {"stop": ref - side * stop_d, "target": ref + side * 2 * stop_d, "max_sessions": 3, "entry_day": ctx.today,
                    "roll_exit": True}
            out.append(Proposal(self.id, u["sym"], "FUT", side,
                                [LegSpec(fut_inst(u, f), "buy" if side > 0 else "sell", int(f["lot"]), ref, src="live")],
                                stop_d * f["lot"], 2.0,
                                f"{'Long' if side > 0 else 'Short'} buildup: price {d.get('chg'):+.1f}%, OI {d.get('oic'):+.1f}% "
                                f"vs the previous session, closing in the {'top' if side > 0 else 'bottom'} quarter of the range",
                                plan, features={**stock_feats(s), **regime_feats(ctx), "oic": d.get("oic"), "chg": d.get("chg")},
                                max_n=2, priority=score))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        if plan.get("entry_day") == ctx.today or plan.get("last_eod") == ctx.today:
            return None
        plan["last_eod"] = ctx.today
        plan["sessions"] = int(plan.get("sessions") or 0) + 1
        return "time" if plan["sessions"] >= plan.get("max_sessions", 3) else None


class PairsFut(Agent):
    id, name, family, style = "PAIRS_FUT", "Cointegrated pairs (futures)", "stat_arb", "swing"
    instruments = "Two stock futures in the same industry: long the cheap leg, short the rich one"
    thesis = ("Stocks in the same industry that are cointegrated drift apart and come back. Enter when the spread is 2 "
              "standard deviations out, exit near the mean, stop at 3.5.")
    source = "Gatev, Goetzmann & Rouwenhorst (2006); Engle & Granger (1987); Vidyamurthy (2004)"
    hull = "ch 3 (hedge ratio by regression), ch 23 (correlation estimates)"
    max_open = 3

    def pairs(self, ctx: ScanCtx) -> list[dict]:
        if "pairs" in ctx._cache:
            return ctx._cache["pairs"]
        by_ind: dict[str, list] = {}
        for k, s in ctx.stocks.items():
            if s["sym"] in ctx.unds and s.get("ind"):
                c = ctx.hist.closes(k)
                if c is not None and len(c) >= 260 and np.all(c[-260:] > 0):
                    by_ind.setdefault(s["ind"], []).append((s, np.log(c[-250:])))
        found = []
        for ind, members in by_ind.items():
            members = members[:12]
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    (sy, ly), (sx, lx) = members[i], members[j]
                    if len(ly) != len(lx):
                        continue
                    ry, rx = np.diff(ly), np.diff(lx)
                    if np.corrcoef(ry, rx)[0, 1] < 0.6:
                        continue
                    eg = Q.engle_granger(ly, lx)
                    if not eg or eg["adf_p"] is None or eg["adf_p"] > 0.05 or not eg["half_life"] or not 2 <= eg["half_life"] <= 25:
                        continue
                    if not 0.3 <= eg["b"] <= 3.0:
                        continue
                    e60 = eg["resid"][-60:]
                    found.append({"y": sy["sym"], "x": sx["sym"], "yk": sy["key"], "xk": sx["key"], "a": eg["a"], "b": eg["b"],
                                  "mu": float(e60.mean()), "sd": float(e60.std(ddof=1)), "hl": eg["half_life"], "p": eg["adf_p"],
                                  "ind": ind})
        found.sort(key=lambda d: d["p"])
        ctx._cache["pairs"] = found[:20]
        return ctx._cache["pairs"]

    @staticmethod
    def z(pr: dict, py: float, px: float) -> float | None:
        if py <= 0 or px <= 0 or pr["sd"] <= 0:
            return None
        return (math.log(py) - pr["a"] - pr["b"] * math.log(px) - pr["mu"]) / pr["sd"]

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        busy = ctx.held.get(self.id, set())
        for pr in self.pairs(ctx):
            tag = f"{pr['y']}/{pr['x']}"
            if tag in busy or pr["y"] in busy or pr["x"] in busy:
                continue
            uy, ux = ctx.unds.get(pr["y"]), ctx.unds.get(pr["x"])
            sy, sx = ctx.stocks.get(pr["yk"]), ctx.stocks.get(pr["xk"])
            if not (uy and ux and sy and sx and sy.get("last") and sx.get("last")):
                continue
            z = self.z(pr, sy["last"], sx["last"])
            if z is None or not 2.0 <= abs(z) <= 3.0:
                continue
            fy, fx = _near_fut(uy, 5.0), _near_fut(ux, 5.0)
            if fy is None or fx is None:
                continue
            ny_val = fy["last"] * fy["lot"]
            best = None
            for ny in (1, 2, 3):
                nx = round(pr["b"] * ny * ny_val / (fx["last"] * fx["lot"]))
                if nx < 1:
                    continue
                err = abs(nx * fx["last"] * fx["lot"] / (pr["b"] * ny * ny_val) - 1)
                if best is None or err < best[2]:
                    best = (ny, nx, err)
            if best is None or best[2] > 0.25:
                continue
            ny, nx, err = best
            side = -1 if z > 0 else 1                           # z > 0: Y rich -> short Y, long X
            notional = ny * ny_val
            risk = notional * 1.5 * pr["sd"]
            plan = {"pair": pr, "z_in": z, "z_exit": 0.5, "z_stop": 3.5, "max_sessions": int(min(20, max(5, 2 * pr["hl"]))),
                    "entry_day": ctx.today, "roll_exit": True}
            legs = [LegSpec(fut_inst(uy, fy), "buy" if side > 0 else "sell", ny * int(fy["lot"]), fy["last"], src="live"),
                    LegSpec(fut_inst(ux, fx), "sell" if side > 0 else "buy", nx * int(fx["lot"]), fx["last"], src="live")]
            out.append(Proposal(self.id, tag, "PAIR", side, legs, risk, 1.0,
                                f"{pr['y']} vs {pr['x']} ({pr['ind']}): spread z {z:+.2f}, hedge ratio {pr['b']:.2f}, "
                                f"half-life {pr['hl']:.1f} days, ADF p {pr['p']:.3f}; lots {ny}:{nx} ({100 * err:.0f}% mismatch)",
                                plan, features={**regime_feats(ctx), "z": z, "hl": pr["hl"]}, max_n=1, priority=abs(z), tag=tag))
        return out[:2]

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        pr = plan.get("pair") or {}
        sy, sx = ctx.stocks.get(pr.get("yk")), ctx.stocks.get(pr.get("xk"))
        if not (sy and sx and sy.get("last") and sx.get("last")):
            return None
        z = self.z(pr, sy["last"], sx["last"])
        if z is None:
            return None
        plan["z_now"] = round(z, 3)
        if abs(z) <= plan.get("z_exit", 0.5) or z * plan.get("z_in", z) < 0:
            return "spread back to the mean"
        if abs(z) >= plan.get("z_stop", 3.5):
            return "stop: spread kept widening"
        if plan.get("entry_day") != ctx.today and plan.get("last_eod") != ctx.today and ctx.minute >= 15 * 60 + 15:
            plan["last_eod"] = ctx.today
            plan["sessions"] = int(plan.get("sessions") or 0) + 1
            if plan["sessions"] >= plan.get("max_sessions", 10):
                return "time"
        return None


class CarryArb(Agent):
    id, name, family, style = "CARRY_ARB", "Cash-futures carry arbitrage", "carry", "arb"
    instruments = "Buy the stock (CNC) and sell its near-month future; hold to convergence"
    thesis = ("A future must converge to the stock at expiry. When it trades above fair value S*exp((r-q)T) by more than "
              "every charge on both legs, buying the stock and selling the future locks in the difference.")
    source = "Cost-of-carry arbitrage; Hull ch 5"
    hull = "ch 5.4-5.6 (forward price, cost of carry, index arbitrage)"
    schedule = "every"
    every_s = 300
    window = (10 * 60, 14 * 60 + 30)
    max_open = 2

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        q = ctx.params.get("q_stock", 0.0)
        for u in ctx.unds.values():
            if u["kind"] != "S" or ctx.is_held(self.id, u["sym"]):
                continue
            s = ctx.stocks.get(u["spot_key"])
            f = _near_fut(u, 5.0)
            if f is None or s is None or not s.get("last") or ctx.now - (s.get("ts") or 0) > 60 or ctx.now - (f.get("ts") or 0) > 60:
                continue
            T = years_to(f["exp_ts"], ctx.now)
            if not 5 / 365 <= T <= 40 / 365:
                continue
            S_, F_, lot = s["last"], f["last"], int(f["lot"])
            fair = Q.fair_futures(S_, ctx.r, q, T)
            from .costs import breakdown
            notional = S_ * lot
            costs = (breakdown("buy", lot, S_, "delivery")["total"] + breakdown("sell", lot, F_, "delivery")["total"]
                     + breakdown("sell", lot, F_, "futures")["total"] + breakdown("buy", lot, F_, "futures")["total"]
                     + notional * (3 + 3 + 1 + 1) / 1e4)
            edge = (F_ - fair) * lot - costs
            if edge < max(1500.0, 0.0015 * notional):
                continue
            carry = Q.implied_carry(F_, S_, T) or 0.0
            unit_risk = 0.01 * notional
            plan = {"carry_exit": True, "fair_basis": fair - S_, "edge_in": edge, "expiry_exit": True,
                    "arb_edge_r": round(edge / unit_risk, 4)}
            out.append(Proposal(self.id, u["sym"], "CARRY", 1,
                                [LegSpec(eq_inst(s, "CNC"), "buy", lot, S_, src="live"),
                                 LegSpec(fut_inst(u, f), "sell", lot, F_, src="live")],
                                unit_risk, max(edge / unit_risk, 0.1),
                                f"Future {F_:.2f} vs fair {fair:.2f} (spot {S_:.2f}, {T * 365:.0f} days, carry {100 * carry:.1f}% a year vs "
                                f"{100 * ctx.r:.1f}% funding): locks about Rs {edge:,.0f} a lot after all charges", plan,
                                p_raw=0.9, features={**regime_feats(ctx), "carry": carry}, max_n=2, priority=edge / notional))
        return sorted(out, key=lambda p: -p.priority)[:2]

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        legs = {lg["inst"]["kind"]: lg for lg in trade["legs"]}
        eq, fu = legs.get("EQ"), legs.get("FUT")
        if not eq or not fu or not eq.get("mark") or not fu.get("mark"):
            return None
        basis = fu["mark"] - eq["mark"]
        if basis <= 0.2 * max(trade["plan"].get("fair_basis") or 0.0, 0.0):
            return "basis converged"
        return None


def _chain_for(ctx: ScanCtx, sym: str, lo_days: float, hi_days: float, max_age: float = 240.0):
    u = ctx.unds.get(sym)
    if u is None:
        return None
    for exp in u.get("expiries") or []:
        ch = ctx.chains.get((sym, exp))
        if not ch or ctx.now - ch["ts"] > max_age:
            continue
        from ..tangirala.derivs import expiry_ts
        dte = (expiry_ts(exp) - ctx.now) / 86400
        if lo_days <= dte <= hi_days:
            return u, exp, ch, dte
    return None


def _spot(ctx: ScanCtx, u: dict, ch: dict) -> float | None:
    r = ctx.idx.get(u["spot_key"]) or ctx.stocks.get(u["spot_key"])
    if r and r.get("last") and ctx.now - (r.get("ts") or 0) < 120:
        return float(r["last"])
    return (ch.get("sum") or {}).get("spot")


class VrpCondor(Agent):
    id, name, family, style = "VRP_CONDOR", "Index iron condor (volatility risk premium)", "volatility", "options"
    instruments = "NIFTY / BANKNIFTY weekly or monthly options: short strangle with long wings; delta-hedged with futures"
    thesis = ("Index implied volatility usually exceeds the volatility that follows (a premium for insurance). Sell it when "
              "at-the-money IV is at least 10% above the GARCH(1,1) forecast for the same horizon, with defined risk.")
    source = "Carr & Wu (2009) variance risk premia; Bakshi & Kapadia (2003); Hull ch 12, 19, 23"
    hull = "ch 12 (spreads, condors), ch 19 (delta hedging), ch 23 (GARCH forecast)"
    schedule = "times"
    times = (10 * 60 + 5, 11 * 60 + 35, 13 * 60 + 35)
    max_open = 2
    UNDS = ("NIFTY", "BANKNIFTY")

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        vix = ctx.idx.get(VIX_KEY) or {}
        if (vix.get("chg") or 0.0) > 8.0:
            return out
        for sym in self.UNDS:
            if ctx.is_held(self.id, sym):
                continue
            got = _chain_for(ctx, sym, 1.5, 10.0)
            vf = (ctx.vol.get(sym) or {}).get("garch")
            if got is None or not vf:
                continue
            u, exp, ch, dte = got
            spot = _spot(ctx, u, ch)
            iv = (ch.get("sum") or {}).get("atm_iv")
            if not spot or not iv:
                continue
            T = dte / 365.0
            gv = Q.garch_term_vol(vf, max(dte * 252 / 365, 1.0))
            if not gv or (iv / 100) / gv < 1.10:
                continue
            rows = [(k, side_dict(c), side_dict(p)) for k, c, p in ch["rows"]]
            em = spot * iv / 100 * math.sqrt(T)
            steps = sorted({k for k, _c, _p in rows})
            step = float(np.median(np.diff(steps))) if len(steps) > 3 else spot * 0.005
            wing = max(round(0.5 * em / step), 2) * step

            def pick(right: str, target: float, above: bool):
                best = None
                for k, c, p in rows:
                    sd = c if right == "CE" else p
                    ref, b, a = opt_ref(sd)
                    if ref is None or b is None or a is None or not sd.get("sid"):
                        continue
                    if (above and k >= target) or (not above and k <= target):
                        dist = abs(k - target)
                        if best is None or dist < best[0]:
                            best = (dist, k, sd, ref, b, a)
                return best

            sc, sp = pick("CE", spot + em, True), pick("PE", spot - em, False)
            if not sc or not sp:
                continue
            lc, lp = pick("CE", sc[1] + wing, True), pick("PE", sp[1] - wing, False)
            if not lc or not lp or lc[1] <= sc[1] or lp[1] >= sp[1]:
                continue
            credit = sc[4] + sp[4] - lc[5] - lp[5]                   # sell at the bid, buy at the ask
            width = max(lc[1] - sc[1], sp[1] - lp[1])
            if credit <= 0 or credit < 0.20 * width:
                continue
            lot = int(u["lot"])
            max_loss = (width - credit) * lot
            ivs = [x for x in (sc[2].get("iv"), sp[2].get("iv")) if x]
            sig = (sum(ivs) / len(ivs) / 100) if ivs else iv / 100
            p_win = Q.prob_between(spot, sp[1] - credit, sc[1] + credit, T, sig, ctx.r, ctx.params.get("q_index", 0.0))
            legs = [LegSpec(opt_inst(u, exp, sc[1], "CE", sc[2]["sid"]), "sell", lot, sc[3], sc[4], sc[5], "chain"),
                    LegSpec(opt_inst(u, exp, sp[1], "PE", sp[2]["sid"]), "sell", lot, sp[3], sp[4], sp[5], "chain"),
                    LegSpec(opt_inst(u, exp, lc[1], "CE", lc[2]["sid"]), "buy", lot, lc[3], lc[4], lc[5], "chain"),
                    LegSpec(opt_inst(u, exp, lp[1], "PE", lp[2]["sid"]), "buy", lot, lp[3], lp[4], lp[5], "chain")]
            plan = {"credit": credit, "width": width, "take_frac": 0.5, "stop_mult": 1.5, "expiry_exit_min": 14 * 60 + 30,
                    "hedge": "delta", "iv_in": iv, "garch_in": round(100 * gv, 2)}
            out.append(Proposal(self.id, sym, "IRON_CONDOR", -1, legs, max_loss, credit / (width - credit),
                                f"{sym} {exp}: ATM IV {iv:.1f}% vs GARCH {100 * gv:.1f}% for {dte:.1f} days (ratio {(iv / 100) / gv:.2f}). "
                                f"Short {sp[1]:g}P/{sc[1]:g}C (+/-1 expected move), wings {lp[1]:g}/{lc[1]:g}; credit {credit:.2f} on "
                                f"width {width:g}; P(expiry inside breakevens) {100 * p_win:.0f}% at implied vol",
                                plan, p_raw=p_win, features={**regime_feats(ctx), "iv_ratio": (iv / 100) / gv, "dte": dte},
                                max_n=10, priority=(iv / 100) / gv))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        return None


class LongVol(Agent):
    id, name, family, style = "LONG_VOL", "Long straddle when IV is cheap", "volatility", "options"
    instruments = "NIFTY / BANKNIFTY at-the-money straddle (buy call + put)"
    thesis = ("When implied volatility is well below the GARCH forecast, options are cheap relative to the moves expected. "
              "Buy the at-the-money straddle if the forecast probability of moving past the breakevens is high enough.")
    source = "Goyal & Saretto (2009) IV vs historical volatility; Hull ch 12, 23"
    hull = "ch 12.3 (straddles), ch 23 (GARCH term structure)"
    schedule = "times"
    times = (10 * 60 + 15, 13 * 60 + 45)
    max_open = 2
    UNDS = ("NIFTY", "BANKNIFTY")

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        for sym in self.UNDS:
            if ctx.is_held(self.id, sym):
                continue
            got = _chain_for(ctx, sym, 6.0, 35.0)
            vf = (ctx.vol.get(sym) or {}).get("garch")
            if got is None or not vf:
                continue
            u, exp, ch, dte = got
            spot = _spot(ctx, u, ch)
            iv = (ch.get("sum") or {}).get("atm_iv")
            if not spot or not iv:
                continue
            gv = Q.garch_term_vol(vf, max(dte * 252 / 365, 1.0))
            if not gv or (iv / 100) / gv > 0.85:
                continue
            rows = [(k, side_dict(c), side_dict(p)) for k, c, p in ch["rows"]]
            k_atm = min(rows, key=lambda r: abs(r[0] - spot))[0]
            row = next(r for r in rows if r[0] == k_atm)
            cr, cb, ca = opt_ref(row[1])
            pr, pb, pa = opt_ref(row[2])
            if not (cr and pr and ca and pa and row[1].get("sid") and row[2].get("sid")):
                continue
            prem = ca + pa
            T = dte / 365.0
            p_move = 1.0 - Q.prob_between(spot, k_atm - prem, k_atm + prem, T, gv)
            lot = int(u["lot"])
            legs = [LegSpec(opt_inst(u, exp, k_atm, "CE", row[1]["sid"]), "buy", lot, cr, cb, ca, "chain"),
                    LegSpec(opt_inst(u, exp, k_atm, "PE", row[2]["sid"]), "buy", lot, pr, pb, pa, "chain")]
            plan = {"debit": prem, "take_gain": 0.40, "stop_loss": 0.40, "exit_dte": 3.0}
            out.append(Proposal(self.id, sym, "STRADDLE", 1, legs, 0.40 * prem * lot, 1.0,
                                f"{sym} {exp}: ATM IV {iv:.1f}% vs GARCH {100 * gv:.1f}% (ratio {(iv / 100) / gv:.2f}); straddle "
                                f"{k_atm:g} costs {prem:.2f}; GARCH probability of finishing beyond the breakevens {100 * p_move:.0f}%",
                                plan, p_raw=p_move, features={**regime_feats(ctx), "iv_ratio": (iv / 100) / gv, "dte": dte},
                                max_n=4, priority=gv / (iv / 100)))
        return out


def _fresh_futs(u: dict, now: float, max_age: float, min_dte: float) -> list[dict]:
    return [f for f in u.get("futs") or [] if f.get("last") and now - (f.get("ts") or 0) <= max_age
            and (f.get("dte_days") or 0.0) >= min_dte]


def _fut_cost_lot(lot: int, prices: list[float], slip_bp: float = 1.0) -> float:
    """Charges to open AND close one lot of each futures leg at the given prices, plus slip_bp a side."""
    tot = 0.0
    for px in prices:
        tot += breakdown("buy", lot, px, "futures")["total"] + breakdown("sell", lot, px, "futures")["total"]
        tot += 2 * px * lot * slip_bp / 1e4
    return tot


class CalSpread(Agent):
    id, name, family, style = "CAL_SPREAD", "Index futures calendar spread", "relative_value", "arb"
    instruments = "NIFTY / BANKNIFTY near-month vs next-month futures (long one, short the other)"
    thesis = ("The next-month future should sit above the near month by the carry for the extra time, F2 = F1 x "
              "exp((r - q)(T2 - T1)). When the spread strays from that by more than the uncertainty in carry plus every "
              "charge on four fills, sell the rich month, buy the cheap one, and exit when the spread is back near fair. "
              "Relative value, not a riskless arbitrage: the fair carry is a model.")
    source = "Cost-of-carry calendar spreads; Hull ch 5.4-5.6; roll-period spread dynamics in index futures"
    hull = "ch 5 (forward prices across maturities)"
    schedule = "every"
    every_s = 300
    window = (10 * 60, 14 * 60 + 45)
    max_open = 2
    UNDS = ("NIFTY", "BANKNIFTY")
    MIN_EDGE = 0.0002                   # 2 bp of the near future left after the carry band and all charges

    def measure(self, u: dict, ctx: ScanCtx) -> dict | None:
        futs = _fresh_futs(u, ctx.now, 30.0, 2.0)
        if len(futs) < 2:
            return None
        f1, f2 = futs[0], futs[1]
        t1, t2 = years_to(f1["exp_ts"], ctx.now), years_to(f2["exp_ts"], ctx.now)
        mp = Q.calendar_mispricing(f1["last"], f2["last"], ctx.r, ctx.params.get("q_index", 0.0), t1, t2)
        return {**mp, "f1": f1, "f2": f2, "t1": t1, "t2": t2}

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        for sym in self.UNDS:
            u = ctx.unds.get(sym)
            if u is None or ctx.is_held(self.id, sym):
                continue
            g = self.measure(u, ctx)
            if g is None:
                continue
            f1, f2, m, tol = g["f1"], g["f2"], g["m"], g["tol"]
            lot = int(f1["lot"])
            cost_pts = _fut_cost_lot(lot, [f1["last"], f2["last"]]) / lot
            if abs(m) - tol - cost_pts < self.MIN_EDGE * f1["last"]:
                continue
            side = -1 if m > 0 else 1                     # +1 = long the spread (buy next, sell near)
            unit_risk = (abs(m) + cost_pts) * lot
            b = max((0.75 * abs(m) - cost_pts) / (abs(m) + cost_pts), 0.05)
            plan = {"m_in": m, "tol": tol, "k1": f1["key"], "k2": f2["key"], "exit_frac": 0.25, "stop_mult": 2.0,
                    "max_sessions": 10, "entry_day": ctx.today, "expiry_exit_min": 14 * 60 + 30}
            legs = [LegSpec(fut_inst(u, f2), "buy" if side > 0 else "sell", lot, f2["last"], src="live"),
                    LegSpec(fut_inst(u, f1), "sell" if side > 0 else "buy", lot, f1["last"], src="live")]
            out.append(Proposal(self.id, sym, "CAL_SPREAD", side, legs, unit_risk, b,
                                f"{sym} next-month future {f2['last']:.1f} vs carry value {g['fair2']:.1f} from the near month "
                                f"{f1['last']:.1f}: {'rich' if m > 0 else 'cheap'} by {abs(m):.1f} points (carry band {tol:.1f}, "
                                f"charges {cost_pts:.1f}); {'sell' if m > 0 else 'buy'} the spread", plan,
                                features={**regime_feats(ctx), "mispricing_bp": round(1e4 * m / f1["last"], 2)},
                                max_n=2, priority=(abs(m) - tol - cost_pts) / f1["last"]))
        return out

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        u = ctx.unds.get(trade["sym"])
        if u is None:
            return None
        by_key = {f["key"]: f for f in u.get("futs") or []}
        f1, f2 = by_key.get(plan.get("k1")), by_key.get(plan.get("k2"))
        if not f1 or not f2 or not f1.get("last") or not f2.get("last"):
            return None
        mp = Q.calendar_mispricing(f1["last"], f2["last"], ctx.r, ctx.params.get("q_index", 0.0),
                                   years_to(f1["exp_ts"], ctx.now), years_to(f2["exp_ts"], ctx.now))
        m, m_in = mp["m"], plan.get("m_in") or 0.0
        plan["m_now"] = round(m, 2)
        if m_in and (m * m_in <= 0 or abs(m) <= plan.get("exit_frac", 0.25) * abs(m_in)):
            return "spread back to fair carry"
        if m_in and m * m_in > 0 and abs(m) >= plan.get("stop_mult", 2.0) * abs(m_in):
            return "stop: spread kept moving away from fair"
        if plan.get("entry_day") != ctx.today and plan.get("last_eod") != ctx.today and ctx.minute >= 15 * 60 + 10:
            plan["last_eod"] = ctx.today
            plan["sessions"] = int(plan.get("sessions") or 0) + 1
            if plan["sessions"] >= plan.get("max_sessions", 10):
                return "time"
        return None


def _quote_ok(s: dict | None) -> bool:
    if not s:
        return False
    b, a = s.get("bid"), s.get("ask")
    return bool(b and a and b > 0 and a >= b and a <= b * 1.25 + 1.0 and s.get("sid"))


class ParityArb(Agent):
    id, name, family, style = "PARITY_ARB", "Put-call-futures parity (conversion / reversal)", "arbitrage", "arb"
    instruments = "Index monthly options and the same-expiry future: buy future + buy put + sell call, or the reverse"
    thesis = ("A call minus a put at the same strike and expiry must equal the future minus the strike, discounted: "
              "C - P = (F - K) e^(-rT). When the quotes of all three legs, crossed at the bid and the ask, break that by more "
              "than every charge to open and to close before settlement, the difference is locked until expiry. Uses only "
              "option-chain snapshots under 25 seconds old taken while the index moved under 3 bp since; such gaps are rare "
              "and the agent is expected to trade seldom.")
    source = "Stoll (1969) put-call parity; Kamara & Miller (1995) parity violations; Hull ch 11.4 and 18"
    hull = "ch 11.4 (put-call parity), ch 18 (options on futures)"
    schedule = "every"
    every_s = 20
    window = (9 * 60 + 30, 14 * 60 + 30)
    max_open = 2
    UNDS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")
    MAX_CHAIN_AGE = 25.0
    MAX_SPOT_MOVE = 0.0003
    MIN_LOT_INR = 500.0
    MIN_FRAC = 0.0003                    # of the future's lot notional

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        out = []
        for sym in self.UNDS:
            u = ctx.unds.get(sym)
            if u is None or ctx.is_held(self.id, sym):
                continue
            for f in _fresh_futs(u, ctx.now, 15.0, 1.0):
                ch = ctx.chains.get((sym, f["exp"]))
                if not ch or ch.get("closed") or ctx.now - ch["ts"] > self.MAX_CHAIN_AGE:
                    continue
                snap = (ch.get("sum") or {}).get("spot")
                r_now = ctx.idx.get(u["spot_key"]) or {}
                now_spot = r_now.get("last") if ctx.now - (r_now.get("ts") or 0) < 30 else None
                if not snap or not now_spot or abs(now_spot / snap - 1) > self.MAX_SPOT_MOVE:
                    continue                                  # the chain no longer describes the market
                p = self._best(ctx, u, f, ch, snap, now_spot)
                if p is not None:
                    out.append(p)
        return sorted(out, key=lambda p: -p.priority)[:1]

    def _best(self, ctx: ScanCtx, u: dict, f: dict, ch: dict, spot: float, now_spot: float | None = None) -> Proposal | None:
        T = years_to(f["exp_ts"], ctx.now)
        lot = int(f["lot"])
        F_live = float(f["last"])
        # one consistent snapshot (review 2026-12-17): the options are from the chain, the future is live. Pricing them
        # together turns any index move since the snapshot (up to MAX_SPOT_MOVE, ~8 NIFTY points, ~Rs 590 a lot) into a
        # fake lock. The lock is computed against the future as it stood at the snapshot; the option quotes the legs fill
        # at are re-marked to the live future by their Black-76 deltas (the synthetic moves by exactly e^(-rT) dF).
        F = F_live * spot / now_spot if now_spot else F_live
        f_bid, f_ask = F * (1 - 1e-4), F * (1 + 1e-4)
        best = None
        for k, c, p in ch["rows"]:
            if abs(k / spot - 1) > 0.03:
                continue
            cs, ps = side_dict(c), side_dict(p)
            if not (_quote_ok(cs) and _quote_ok(ps)):
                continue
            conv, rev = Q.parity_locks(cs["bid"], cs["ask"], ps["bid"], ps["ask"], k, f_bid, f_ask, ctx.r, T)
            for kind, lock in (("conversion", conv), ("reversal", rev)):
                if lock <= 0:
                    continue
                c_px = cs["bid"] if kind == "conversion" else cs["ask"]
                p_px = ps["ask"] if kind == "conversion" else ps["bid"]
                exit_c, exit_p = max(F - k, 0.0), max(k - F, 0.0)          # near expiry the options trade near intrinsic
                charges = (_fut_cost_lot(lot, [F], 0.0)
                           + breakdown("sell" if kind == "conversion" else "buy", lot, c_px, "options")["total"]
                           + breakdown("buy" if kind == "conversion" else "sell", lot, p_px, "options")["total"]
                           + breakdown("buy" if kind == "conversion" else "sell", lot, max(exit_c, 0.05), "options")["total"]
                           + breakdown("sell" if kind == "conversion" else "buy", lot, max(exit_p, 0.05), "options")["total"])
                slip = lot * (F * 1e-4 + (exit_c + exit_p) * 15e-4)          # closing slippage (opening already crosses)
                net = lock * lot - charges - slip
                if net >= max(self.MIN_LOT_INR, self.MIN_FRAC * F * lot) and (best is None or net > best[0]):
                    best = (net, kind, k, cs, ps, lock, charges + slip)
        if best is None:
            return None
        net, kind, k, cs, ps, lock, cost = best
        conv = kind == "conversion"
        unit_risk = 0.002 * F * lot
        iv = ((cs.get("iv") or ps.get("iv") or 0.0) or 0.0) / 100.0
        dc, dp = Q.synthetic_shift(F, F_live, k, T, ctx.r, iv)
        cb, ca = round(cs["bid"] + dc, 2), round(cs["ask"] + dc, 2)
        pb, pa = round(ps["bid"] + dp, 2), round(ps["ask"] + dp, 2)
        legs = [LegSpec(fut_inst(u, f), "buy" if conv else "sell", lot, F_live, src="live"),
                LegSpec(opt_inst(u, f["exp"], k, "PE", ps["sid"]), "buy" if conv else "sell", lot,
                        pa if conv else pb, pb, pa, "chain"),
                LegSpec(opt_inst(u, f["exp"], k, "CE", cs["sid"]), "sell" if conv else "buy", lot,
                        cb if conv else ca, cb, ca, "chain")]
        plan = {"kind": kind, "k": k, "lock_pts": round(lock, 2), "net_lot": round(net, 2), "cost_lot": round(cost, 2),
                "arb_edge_r": round(net / unit_risk, 4), "expiry_exit_min": 14 * 60 + 30, "hedged": True,
                "chain_age_s": round(ctx.now - ch["ts"], 1), "fill_at_quotes": True, "fut_snap": round(F, 2),
                "fut_live": F_live, "remark": [round(dc, 2), round(dp, 2)]}
        return Proposal(self.id, u["sym"], "PARITY", 1 if conv else -1, legs, unit_risk, max(net / unit_risk, 0.1),
                        f"{u['sym']} {f['exp']} {k:g}: {kind} locks {lock:.2f} points before charges (call {cs['bid']}/{cs['ask']}, "
                        f"put {ps['bid']}/{ps['ask']}, future {F:.1f}); Rs {net:,.0f} a lot after charges to open and close "
                        f"(chain {ctx.now - ch['ts']:.0f} s old)", plan, p_raw=0.95,
                        features={**regime_feats(ctx), "lock_bp": round(1e4 * lock / F, 2)}, max_n=2, priority=net / (F * lot))


class ResidRev(Agent):
    id, name, family, style = "RESID_REV", "Residual reversal basket (market-neutral)", "stat_arb", "swing"
    instruments = "Stock futures, one lot each: long the 2 largest 5-day residual losers, short the 2 largest winners"
    thesis = ("Over a week, the part of a stock's move not explained by the market or its industry tends to partly reverse: "
              "liquidity providers are paid for absorbing order imbalances. A basket long the biggest residual losers and "
              "short the biggest winners (industry-demeaned, |z| >= 1.5) is close to market- and industry-neutral; it is held "
              "five sessions with a 1R basket stop.")
    source = "Lehmann (1990); Jegadeesh (1990); Da, Liu & Schaumburg (2014) A closer look at the short-term return reversal"
    hull = "ch 3.5 (beta), ch 23 (volatility estimates)"
    max_open = 1
    K, Z_MIN, MAX_LOT_INR, HOLD, RISK_FRAC = 2, 1.5, 800_000.0, 5, 0.015

    def scores(self, ctx: ScanCtx) -> dict | None:
        if "resid" in ctx._cache:
            return ctx._cache["resid"]
        nb = ctx.hist.daily.get(INDEX_KEY) if getattr(ctx.hist, "daily", None) else None
        if nb is None or len(nb) < 70:
            return None
        nt, nc = nb[:, 0], nb[:, 4]
        live = (ctx.idx.get(INDEX_KEY) or {}).get("last")
        if live and nt[-1] < ctx.today_t:
            nt, nc = np.append(nt, ctx.today_t), np.append(nc, live)
        nt, nc = nt[-66:], nc[-66:]
        names, inds, cols = [], [], []
        for k, fr in daily_frames(ctx).items():
            s = ctx.stocks[k]
            if s["sym"] not in ctx.unds or len(fr) < 66:
                continue
            idx = np.searchsorted(fr.t, nt)
            if np.any(idx >= len(fr)) or np.any(fr.t[np.minimum(idx, len(fr) - 1)] != nt):
                continue
            names.append(s["sym"])
            inds.append(s.get("ind") or "")
            cols.append(fr.c[idx])
        if len(names) < 10:
            return None
        res5, sd5 = Q.resid_matrix(np.column_stack(cols), nc)
        ctx._cache["resid"] = Q.resid_scores(names, inds, res5, sd5)
        return ctx._cache["resid"]

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        if ctx.is_held(self.id, self.id):
            return []
        z = self.scores(ctx)
        if not z:
            return []
        futs, notional = {}, {}
        for sym in z:
            u = ctx.unds.get(sym)
            f = _near_fut(u, 8.0) if u else None
            if f is None or ctx.now - (f.get("ts") or 0) > 120:
                continue
            v = f["last"] * int(f["lot"])
            if v <= self.MAX_LOT_INR:
                futs[sym], notional[sym] = (u, f), v
        pick = Q.pick_basket(z, notional, self.K, self.Z_MIN)
        if pick is None:
            return []
        longs, shorts, imb = pick
        legs = []
        for sym in longs + shorts:
            u, f = futs[sym]
            legs.append(LegSpec(fut_inst(u, f), "buy" if sym in longs else "sell", int(f["lot"]), f["last"], src="live"))
        gross = sum(notional[s] for s in longs + shorts)
        zs = {s: round(z[s], 2) for s in longs + shorts}
        plan = {"stop_r": -1.0, "max_sessions": self.HOLD, "entry_day": ctx.today, "roll_exit": True, "z": zs,
                "longs": longs, "shorts": shorts, "imbalance": round(imb, 3)}
        return [Proposal(self.id, self.id, "BASKET", 1, legs, self.RISK_FRAC * gross, 1.0,
                         "Long " + ", ".join(f"{s} (z {zs[s]:+.1f})" for s in longs) + "; short "
                         + ", ".join(f"{s} (z {zs[s]:+.1f})" for s in shorts)
                         + f": 5-day residuals after beta and industry; gross Rs {gross:,.0f}, long/short imbalance {100 * imb:.0f}%",
                         plan, features={**regime_feats(ctx), "z_spread": round(float(np.mean([abs(v) for v in zs.values()])), 3)},
                         max_n=1, priority=float(np.mean([abs(v) for v in zs.values()])))]

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        if plan.get("entry_day") == ctx.today or plan.get("last_eod") == ctx.today:
            return None
        plan["last_eod"] = ctx.today
        plan["sessions"] = int(plan.get("sessions") or 0) + 1
        return "time" if plan["sessions"] >= plan.get("max_sessions", self.HOLD) else None


SIGNAL_SYM = re.compile(r"^[A-Z0-9&\-]{1,20}$")


def read_signals(path: Path, now: float) -> dict | None:
    """Validate the Colab model's signal file (untrusted data: parsed, never executed)."""
    try:
        if not path.exists() or path.stat().st_size > 2_000_000:
            return None
        d = json.loads(path.read_text(encoding="utf-8"))
        gen = datetime.fromisoformat(str(d["generated_at"]).replace("Z", "+00:00")).timestamp()
        hz = int(d.get("horizon_days", 5))
        sig = []
        for x in d.get("signals", [])[:3000]:
            sym, p = str(x.get("sym", "")), float(x.get("p_up"))
            if x.get("liquid") is False:                     # the long-data trainer marks names below its liquidity floor
                continue
            if SIGNAL_SYM.match(sym) and 0.0 <= p <= 1.0:
                sig.append({"sym": sym, "p_up": p, "exp_ret": float(x["exp_ret"]) if x.get("exp_ret") is not None else None})
        oos = d.get("oos") or {}
        return {"generated_at": gen, "age_days": (now - gen) / 86400, "model": str(d.get("model", ""))[:80],
                "horizon_days": max(1, min(hz, 20)), "oos_auc": float(oos["auc"]) if oos.get("auc") is not None else None,
                "oos_n": int(oos.get("n") or 0), "payoff": float(oos["payoff"]) if oos.get("payoff") else None, "signals": sig}
    except Exception:
        return None


class ColabModel(Agent):
    id, name, family, style = "COLAB_NN", "Colab neural / boosted-tree model", "ml", "ml"
    instruments = "F&O stocks, delivery (CNC), long only"
    thesis = ("A model trained on Google Colab (LightGBM + a temporal CNN, walk-forward, purged) writes next-days "
              "probabilities to Google Drive; the agent buys the most confident names when the file is fresh and the model's "
              "out-of-sample AUC beats 0.52.")
    source = "Gu, Kelly & Xiu (2020) Empirical asset pricing via machine learning; Lopez de Prado (2018) purged CV"
    hull = "ch 19.x (machine learning in derivatives and hedging, as a tool, not an oracle)"
    max_open = 5

    def scan(self, ctx: ScanCtx) -> list[Proposal]:
        sg = ctx.signals
        if not sg or sg["age_days"] > 4 or (sg["oos_auc"] or 0) < 0.52:
            return []
        by_sym = {s["sym"]: s for s in ctx.stocks.values()}
        out = []
        # The long-data model scores every listed stock; only F&O names are in ctx.stocks, so filter before the top 10.
        for x in sorted((x for x in sg["signals"] if x["sym"] in by_sym), key=lambda d: -d["p_up"])[:10]:
            s = by_sym.get(x["sym"])
            if s is None or x["p_up"] < 0.55 or ctx.is_held(self.id, x["sym"]) or not s.get("last"):
                continue
            atr = _atr_pct(s)
            if not atr:
                continue
            ref = s["last"]
            risk = 2.5 * atr / 100 * ref
            plan = {"stop": ref - risk, "max_sessions": sg["horizon_days"], "entry_day": ctx.today}
            out.append(Proposal(self.id, x["sym"], "EQ_CNC", 1, [LegSpec(eq_inst(s, "CNC"), "buy", 1, ref, src="live")],
                                risk, sg["payoff"] or 1.0,
                                f"{sg['model']}: P(up over {sg['horizon_days']} days) {100 * x['p_up']:.0f}% "
                                f"(OOS AUC {sg['oos_auc']:.3f} on {sg['oos_n']} predictions)", plan,
                                p_raw=x["p_up"], features={**stock_feats(s), **regime_feats(ctx)}, priority=x["p_up"]))
        return out[:5]

    def manage(self, trade: dict, ctx: ScanCtx) -> str | None:
        plan = trade["plan"]
        if plan.get("entry_day") == ctx.today or plan.get("last_eod") == ctx.today:
            return None
        plan["last_eod"] = ctx.today
        plan["sessions"] = int(plan.get("sessions") or 0) + 1
        return "time" if plan["sessions"] >= plan.get("max_sessions", 5) else None


def build_agents() -> list[Agent]:
    out: list[Agent] = []
    for spec in LIBRARY:
        if spec.bucket == "intraday":
            out.append(LibraryIntraday(spec))
        elif spec.kind == "rebalance":
            out.append(LibraryRebalance(spec))
        else:
            out.append(LibrarySwing(spec))
    out += [TsMomFut(), FutOI(), PairsFut(), CarryArb(), VrpCondor(), LongVol(), ColabModel(), CalSpread(), ParityArb(),
            ResidRev()]
    return out
