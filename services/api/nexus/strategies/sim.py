"""Exit rules shared by replay and live trading, the historical replay, and trade statistics.

Replay rules (conservative on purpose):
* A signal on the close of bar i fills at the OPEN of bar i+1 (intraday: only if bar i+1 is in the same session).
* A bar that touches both the stop and the target counts as a stop. An open beyond the stop fills at the open.
* Slippage per side from ``fees_in.SLIPPAGE_BPS`` (+``STOP_EXTRA_BPS`` on stop exits), fees from the dated
  Indian schedule. Intraday positions are closed on the bar that starts 15:10 IST at its close (15:15).
* Each trade risks ``risk_frac`` of a fixed capital; replay statistics are per trade (portfolio limits on
  concurrent positions are applied live, not in replay).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .. import fees_in
from .frame import Frame
from .library import Entry, Spec

EOD_BAR_MIN = 15 * 60 + 10          # bar starting 15:10 closes 15:15: intraday square-off
NOMINAL_RISK = 0.05                 # R unit for rebalance holdings (no stop): 5% of notional


@dataclass
class Position:
    side: int
    entry_px: float
    stop: float
    target: float | None
    max_bars: int | None
    trail_atr: float | None
    exit_rule: str | None
    qty: int
    risk_ps: float                  # initial risk per share
    bars_held: int = 0


def size(capital: float, risk_frac: float, entry: float, stop: float, intraday: bool, mult: float = 1.0) -> int:
    risk_ps = abs(entry - stop)
    if risk_ps <= 0 or entry <= 0:
        return 0
    qty = math.floor(capital * risk_frac * mult / risk_ps)
    cap = capital * (0.5 if intraday else 0.25) / entry      # notional cap per position
    return max(0, min(qty, math.floor(cap)))


def fill_px(px: float, side: int, opening: bool, segment: str, stop_exit: bool = False) -> float:
    """Price after slippage: buying pays up, selling gets less. ``opening`` = the order opens the position."""
    bps = fees_in.SLIPPAGE_BPS[segment] + (fees_in.STOP_EXTRA_BPS if stop_exit else 0.0)
    buy = (side > 0) == opening
    return px * (1 + bps / 1e4) if buy else px * (1 - bps / 1e4)


def trade_costs(side: int, qty: int, entry: float, exit_: float, segment: str) -> float:
    if qty <= 0:
        return 0.0
    if side > 0:
        return fees_in.fees("buy", qty, entry, segment) + fees_in.fees("sell", qty, exit_, segment)
    return fees_in.fees("sell", qty, entry, segment) + fees_in.fees("buy", qty, exit_, segment)


def check_bar(p: Position, o: float, h: float, l: float, first_bar: bool) -> tuple[float, str] | None:
    """Stop/target on one bar. The entry bar skips the gap test (the position opened at that open)."""
    s = p.side
    if not first_bar:
        if (o - p.stop) * s <= 0:
            return o, "stop (gap)"
        if p.target is not None and (o - p.target) * s >= 0:
            return o, "target (gap)"
    if (l if s > 0 else h) * s <= p.stop * s:
        return p.stop, "stop"
    if p.target is not None and (h if s > 0 else l) * s >= p.target * s:
        return p.target, "target"
    return None


def after_close(p: Position, fr: Frame, j: int) -> tuple[float, str] | None:
    """Close-of-bar rules: special exit, trailing stop update, time exit, intraday square-off."""
    c = fr.c[j]
    if p.exit_rule == "close_above_sma5":
        s5 = fr.ind("sma:5")[j]
        if math.isfinite(s5) and c > s5:
            return c, "rule: close above 5-day average"
    if p.trail_atr:
        atr = fr.ind("atr:14")[j]
        if math.isfinite(atr):
            p.stop = max(p.stop, c - p.trail_atr * atr) if p.side > 0 else min(p.stop, c + p.trail_atr * atr)
    p.bars_held += 1
    if p.max_bars and p.bars_held >= p.max_bars:
        return c, "time"
    if fr.intraday and (fr.minute[j] >= EOD_BAR_MIN or j + 1 >= len(fr) or fr.day[j + 1] != fr.day[j]):
        return c, "end of day"
    return None


@dataclass
class TradeRec:
    key: str
    symbol: str
    side: int
    entry_t: int
    exit_t: int
    entry_px: float
    exit_px: float
    qty: int
    fees: float
    net: float
    r: float
    bps: float
    reason: str
    exit_reason: str
    context: str = ""
    features: dict = field(default_factory=dict)
    xr: float | None = None         # R in excess of the market over the same days (swing: long-only books earn beta)


def _close(spec: Spec, fr: Frame, p: Position, i_entry: int, j: int, px: float, why: str, reason: str, ctx: str,
           feats: dict, mkt_ret=None) -> TradeRec:
    exit_px = fill_px(px, p.side, opening=False, segment=spec.segment, stop_exit=why.startswith("stop"))
    gross = (exit_px - p.entry_px) * p.side * p.qty
    fees = trade_costs(p.side, p.qty, p.entry_px, exit_px, spec.segment)
    net = gross - fees
    risk = p.risk_ps * p.qty
    rec = TradeRec(fr.key, fr.symbol, p.side, int(fr.t[i_entry]), int(fr.t[j]), p.entry_px, exit_px, p.qty, fees, net,
                   net / risk if risk > 0 else 0.0, 1e4 * net / (p.entry_px * p.qty), reason, why, ctx, feats)
    if mkt_ret is not None and risk > 0:
        m = mkt_ret(int(fr.t[max(0, i_entry - 1)]), int(fr.t[j]))
        if m is not None and math.isfinite(m):
            rec.xr = (net - p.side * m * p.entry_px * p.qty) / risk
    return rec


def replay_event(spec: Spec, frames: dict[str, Frame], ctx_of_day, capital: float = 1_000_000.0, mkt_ret=None) -> list[TradeRec]:
    out: list[TradeRec] = []
    for fr in frames.values():
        n = len(fr)
        i, traded_day = max(spec.warmup, 1), -1
        while i < n - 1:
            if spec.window and not (spec.window[0] <= fr.minute[i] <= spec.window[1]):
                i += 1
                continue
            if fr.intraday and (fr.day[i] == traded_day or fr.day[i + 1] != fr.day[i]):
                i += 1
                continue
            if not fr.intraday and fr.recent_split(i, spec.warmup):     # indicators span a possible split: no signal
                i += 1
                continue
            ctx = ctx_of_day(int(fr.day[i]))
            e: Entry | None = spec.fn(fr, i, ctx)
            if e is None or (e.side < 0 and not spec.allow_short):
                i += 1
                continue
            entry = fill_px(fr.o[i + 1], e.side, opening=True, segment=spec.segment)
            if (entry - e.stop) * e.side <= 0:                  # opened beyond the stop: no trade
                i += 1
                continue
            qty = size(capital, spec.risk_frac, entry, e.stop, fr.intraday)
            if qty <= 0:
                i += 1
                continue
            p = Position(e.side, entry, e.stop, e.target, e.max_bars, e.trail_atr, e.exit_rule, qty, abs(entry - e.stop))
            traded_day = int(fr.day[i])
            j, rec = i + 1, None
            while j < n:
                hit = check_bar(p, fr.o[j], fr.h[j], fr.l[j], first_bar=(j == i + 1))
                if hit is None:
                    hit = after_close(p, fr, j)
                if hit is not None:
                    rec = _close(spec, fr, p, i + 1, j, hit[0], hit[1], e.reason, ctx.get("label", ""), e.features, mkt_ret)
                    break
                j += 1
            if rec is None:                                     # still open at the end of the data: mark to last close
                rec = _close(spec, fr, p, i + 1, n - 1, fr.c[n - 1], "open (marked)", e.reason, ctx.get("label", ""), e.features, mkt_ret)
            out.append(rec)
            i = j + 1
    return sorted(out, key=lambda r: r.entry_t)


def rebalance_days(days: np.ndarray, months: np.ndarray) -> list[int]:
    """Indices of the first session of each new month (decisions are taken on that close)."""
    return [k for k in range(1, len(days)) if months[k] != months[k - 1]]


def replay_rebalance(spec: Spec, frames: dict[str, Frame], ctx_of_day, capital: float = 1_000_000.0, mkt_ret=None) -> list[TradeRec]:
    days = sorted({int(d) for f in frames.values() for d in f.day})
    if not days:
        return []
    pos_of = {k: {int(d): i for i, d in enumerate(f.day)} for k, f in frames.items()}
    import datetime as _dt
    months = np.array([_dt.date.fromordinal(d).year * 12 + _dt.date.fromordinal(d).month for d in days])
    out: list[TradeRec] = []
    held: dict[str, tuple[int, float, int, int]] = {}        # key -> (qty, entry_px, entry_idx, frame idx)
    for k_day in rebalance_days(np.array(days), months):
        d = days[k_day]
        if k_day + 1 >= len(days):
            break
        nxt = days[k_day + 1]
        idx = {k: m[d] for k, m in pos_of.items() if d in m and m[d] >= spec.warmup}
        if len(idx) < 5:
            continue
        ctx = ctx_of_day(d)
        targets = set(spec.fn({k: frames[k] for k in idx}, idx, ctx))
        for k in list(held):
            if k not in targets and nxt in pos_of[k]:
                qty, epx, ei, _ = held.pop(k)
                fr, j = frames[k], pos_of[k][nxt]
                p = Position(1, epx, 0.0, None, None, None, None, qty, epx * NOMINAL_RISK)
                out.append(_close(spec, fr, p, ei, j, fr.o[j], "rebalance", "monthly rebalance", ctx.get("label", ""), {}, mkt_ret))
        slots = max(1, spec.max_positions)
        for k in targets:
            if k in held or nxt not in pos_of[k]:
                continue
            fr, j = frames[k], pos_of[k][nxt]
            entry = fill_px(fr.o[j], 1, opening=True, segment=spec.segment)
            qty = math.floor(capital / slots / entry)
            if qty > 0:
                held[k] = (qty, entry, j, j)
    for k, (qty, epx, ei, _) in held.items():                  # still held: mark at the last close
        fr = frames[k]
        p = Position(1, epx, 0.0, None, None, None, None, qty, epx * NOMINAL_RISK)
        out.append(_close(spec, fr, p, ei, len(fr) - 1, fr.c[-1], "open (marked)", "monthly rebalance", "", {}, mkt_ret))
    return sorted(out, key=lambda r: r.entry_t)


def summarize(rs: list[float], pnl: list[float], wins: int, n_strategies: int, capital: float, exit_days: list[int] | None = None,
              clusters: list | None = None) -> dict:
    """Trade statistics with a multiple-testing hurdle.

    ``clusters`` (one label per trade, e.g. its entry session) switches the t-stat to cluster-robust errors: trades
    opened on the same session share the market's move, so treating them as independent overstates the evidence
    (the lab replays up to 218 stocks a day; its 5,080 VWAP_REV trades come from 40 sessions). The verdict uses the
    clustered t when given; the per-trade t is kept as ``t_naive``. The hurdle is the larger of Harvey-Liu-Zhu's 3.0
    and the Bonferroni bound over ``n_strategies``."""
    from ..masterai.evidence import clustered_t, hlz_hurdle

    n = len(rs)
    if n == 0:
        return {"n": 0, "verdict": "NO TRADES"}
    r = np.asarray(rs, float)
    mean, sd = float(r.mean()), float(r.std(ddof=1)) if n > 1 else 0.0
    t_naive = mean / sd * math.sqrt(n) if sd > 0 else 0.0
    groups = n
    t = t_naive
    if clusters is not None and n > 1:
        c = clustered_t(r, clusters)
        t, groups = c["t"], c["groups"]
    hurdle = hlz_hurdle(n_strategies)
    gains, losses = sum(x for x in pnl if x > 0), -sum(x for x in pnl if x < 0)
    eq = np.cumsum(pnl)
    dd = float((np.maximum.accumulate(np.r_[0.0, eq]) - np.r_[0.0, eq]).max())
    if n < 20:
        verdict = "WARMING UP"
    elif mean > 0 and t >= hurdle:
        verdict = "WORKING"
    elif mean > 0 and t >= 1.0:
        verdict = "PROMISING"
    elif mean > 0:
        verdict = "UNPROVEN"
    else:
        verdict = "NOT WORKING"
    return {"n": n, "win_rate": wins / n, "avg_r": mean, "sd_r": sd, "t": t, "t_naive": t_naive, "groups": groups,
            "t_basis": "clustered by entry session" if clusters is not None else "per trade", "hurdle_t": hurdle,
            "n_trials": int(n_strategies),
            "net_pnl": float(sum(pnl)), "avg_pnl": float(np.mean(pnl)), "profit_factor": (gains / losses) if losses > 0 else None,
            "max_dd": dd, "max_dd_pct": 100 * dd / capital, "return_pct": 100 * float(sum(pnl)) / capital, "verdict": verdict}


def session_of(t: int) -> int:
    """IST session (day ordinal) of an epoch time: the cluster label for trades opened the same day."""
    return (int(t) + 19800) // 86400


def summarize_trades(trades: list[TradeRec], n_strategies: int, capital: float, excess: bool = False,
                     cluster: bool = True) -> dict:
    """``excess``: judge on R above the market (swing books); the raw average is kept alongside. ``cluster``: t-stat
    clustered by entry session (default)."""
    rs = [t.xr if (excess and t.xr is not None) else t.r for t in trades]
    out = summarize(rs, [t.net for t in trades], sum(1 for t in trades if t.net > 0), n_strategies, capital,
                    clusters=[session_of(t.entry_t) for t in trades] if cluster else None)
    if excess and trades:
        out["avg_raw_r"] = float(np.mean([t.r for t in trades]))
        out["measure"] = "excess R over NIFTY for the same days"
    return out
