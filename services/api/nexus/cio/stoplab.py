"""Stop and invalidation analysis (idea #28), with knowable-time pivots (#6) and trend-state analogs (#10).

For one stock and side, candidate stops are compared on the stock's own daily history:

* 1, 1.5, 2, 2.5 and 3 x ATR(14); 2%, 3%, 5% and 8%;
* the last CONFIRMED swing low (a low with three higher lows on each side: it is only knowable three sessions later,
  so a backtest that uses it earlier is looking ahead), less 0.1 ATR;
* the 20-session low, less 0.1 ATR.

Every past session (optionally only sessions in the same trend state as today: close vs 50-day vs 200-day average) is
an entry at the close; the trade exits at the stop (at the open when the market gaps through it), at a target of
``r_mult`` x the stop distance, or at the close after ``hold`` sessions. Fills pay the lab's slippage schedule (stops pay
extra) and the contract-note charges for the share count a fixed rupee risk buys. Overlapping windows are reported with
an effective sample size n / hold. These are base rates on one stock's past, not a forecast.
"""
from __future__ import annotations

import math

import numpy as np

from .. import fees_in
from ..strategies.sim import fill_px

ATR_N = 14
PIVOT = 3


def _atr(h, l, c, n=ATR_N) -> np.ndarray:
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    out = np.full(len(c), np.nan)
    if len(tr) < n:
        return out
    a = float(np.mean(tr[:n]))
    out[n] = a
    for i in range(n + 1, len(c)):
        a = (a * (n - 1) + tr[i - 1]) / n
        out[i] = a
    return out


def _sma(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    if len(c) >= n:
        cs = np.cumsum(np.insert(c, 0, 0.0))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def confirmed_pivots(x: np.ndarray, k: int = PIVOT, low: bool = True) -> np.ndarray:
    """known[i] = the most recent pivot level that was CONFIRMED by session i (pivot j needs j + k <= i), else NaN."""
    n = len(x)
    known = np.full(n, np.nan)
    last = np.nan
    piv = np.full(n, np.nan)
    for j in range(k, n - k):
        w = x[j - k:j + k + 1]
        if (low and x[j] == w.min()) or (not low and x[j] == w.max()):
            piv[j] = x[j]
    for i in range(n):
        j = i - k
        if j >= 0 and np.isfinite(piv[j]):
            last = piv[j]
        known[i] = last
    return known


def trend_state(c: np.ndarray) -> np.ndarray:
    s50, s200 = _sma(c, 50), _sma(c, 200)
    st = np.full(len(c), -1)
    ok = np.isfinite(s50) & np.isfinite(s200)
    st[ok] = (c[ok] > s50[ok]).astype(int) * 2 + (s50[ok] > s200[ok]).astype(int)
    return st


STATE_LABEL = {3: "close > 50-day > 200-day (uptrend)", 2: "close > 50-day, 50-day < 200-day (recovering)",
               1: "close < 50-day, 50-day > 200-day (pullback in uptrend)", 0: "close < 50-day < 200-day (downtrend)"}


def candidates(side: int, c, h, l, atr, piv_lo, piv_hi, i: int) -> list[tuple[str, float | None]]:
    a = atr[i]
    out: list[tuple[str, float | None]] = []
    for m in (1.0, 1.5, 2.0, 2.5, 3.0):
        out.append((f"{m:g} x ATR", c[i] - side * m * a if math.isfinite(a) else None))
    for p in (0.02, 0.03, 0.05, 0.08):
        out.append((f"{100 * p:g}%", c[i] * (1 - side * p)))
    piv = piv_lo[i] if side > 0 else piv_hi[i]
    out.append(("Confirmed swing " + ("low" if side > 0 else "high"),
                piv - side * 0.1 * a if math.isfinite(piv) and math.isfinite(a) else None))
    if i >= 19:
        ext = float(np.min(l[i - 19:i + 1])) if side > 0 else float(np.max(h[i - 19:i + 1]))
        out.append(("20-session " + ("low" if side > 0 else "high"), ext - side * 0.1 * a if math.isfinite(a) else None))
    else:
        out.append(("20-session " + ("low" if side > 0 else "high"), None))
    return out


def stop_lab(daily: np.ndarray, *, side: int = 1, r_mult: float = 2.0, hold: int = 20, budget: float = 10_000.0,
             condition: str = "all", segment: str = "delivery", max_dist: float = 0.25) -> dict:
    """Compare candidate stops. ``daily`` rows: t, o, h, l, c, v (oldest first)."""
    a = np.asarray(daily, float)
    a = a[np.isfinite(a[:, 4]) & (a[:, 4] > 0)]
    if len(a) < 120:
        return {"error": f"only {len(a)} daily bars: at least 120 are needed"}
    o, h, l, c = a[:, 1], a[:, 2], a[:, 3], a[:, 4]
    atr = _atr(h, l, c)
    piv_lo, piv_hi = confirmed_pivots(l, low=True), confirmed_pivots(h, low=False)
    st = trend_state(c)
    last = len(c) - 1
    names = [n for n, _ in candidates(side, c, h, l, atr, piv_lo, piv_hi, last)]
    today = []
    for name, stop in candidates(side, c, h, l, atr, piv_lo, piv_hi, last):
        if stop is None or (c[last] - stop) * side <= 0:
            today.append({"name": name, "stop": None})
            continue
        dist = abs(c[last] - stop)
        qty = int(budget // dist)
        today.append({"name": name, "stop": round(float(stop), 2), "dist_pct": round(100 * dist / c[last], 2),
                      "dist_atr": round(dist / atr[last], 2) if math.isfinite(atr[last]) and atr[last] > 0 else None,
                      "qty": qty, "notional": round(qty * float(c[last]), 0), "target": round(float(c[last] + side * r_mult * dist), 2)})
    warm = 200 if condition == "trend" else 60
    want = st[last] if condition == "trend" else None
    res = {n: {"r": [], "gap": [], "how": {"target": 0, "stop": 0, "time": 0}, "bars": []} for n in names}
    for i in range(warm, last):
        if want is not None and st[i] != want:
            continue
        if not math.isfinite(atr[i]) or atr[i] <= 0:
            continue
        for name, stop in candidates(side, c, h, l, atr, piv_lo, piv_hi, i):
            if stop is None or (c[i] - stop) * side <= 0 or abs(c[i] - stop) > max_dist * c[i]:
                continue
            if i + 1 > last:
                continue
            dist = abs(c[i] - stop)
            tgt = c[i] + side * r_mult * dist
            entry = fill_px(c[i], side, True, segment)
            exit_px, how, gap = None, None, 0.0
            end = min(i + hold, last)
            if i + hold > last:
                continue                                   # the window runs past the data: not a finished sample
            for j in range(i + 1, end + 1):
                if (o[j] - stop) * side <= 0:
                    exit_px, how = fill_px(o[j], side, False, segment, stop_exit=True), "stop"
                    gap = (stop - o[j]) * side / dist
                    break
                if (o[j] - tgt) * side >= 0:
                    exit_px, how = o[j], "target"
                    break
                if ((l[j] if side > 0 else h[j]) - stop) * side <= 0:
                    exit_px, how = fill_px(stop, side, False, segment, stop_exit=True), "stop"
                    break
                if ((h[j] if side > 0 else l[j]) - tgt) * side >= 0:
                    exit_px, how = tgt, "target"
                    break
                if j == end:
                    exit_px, how = fill_px(c[j], side, False, segment), "time"
            qty = max(1, int(budget // dist))
            fees = fees_in.fees("buy" if side > 0 else "sell", qty, entry, segment) + \
                fees_in.fees("sell" if side > 0 else "buy", qty, exit_px, segment)
            r = ((exit_px - entry) * side * qty - fees) / (qty * dist)
            d = res[name]
            d["r"].append(r)
            d["how"][how] += 1
            d["bars"].append(j - i)
            if how == "stop":
                d["gap"].append(gap)
    rows = []
    for name in names:
        d = res[name]
        rs = np.array(d["r"])
        n = len(rs)
        if n < 10:
            rows.append({"name": name, "n": n, "note": "fewer than 10 finished samples"})
            continue
        n_eff = max(n / hold, 1.0)
        mean, sd = float(rs.mean()), float(rs.std(ddof=1))
        half = 1.96 * sd / math.sqrt(n_eff)
        stops = d["how"]["stop"]
        rows.append({"name": name, "n": n, "n_eff": round(n_eff, 1), "mean_r": round(mean, 4), "ci": [round(mean - half, 4), round(mean + half, 4)],
                     "p_target": round(d["how"]["target"] / n, 3), "p_stop": round(stops / n, 3), "p_time": round(d["how"]["time"] / n, 3),
                     "gap_rate": round(sum(1 for g in d["gap"] if g > 0) / stops, 3) if stops else 0.0,
                     "gap_extra_r": round(float(np.mean([g for g in d["gap"] if g > 0])), 3) if any(g > 0 for g in d["gap"]) else 0.0,
                     "tail5_r": round(float(np.percentile(rs, 5)), 3), "avg_bars": round(float(np.mean(d["bars"])), 1),
                     "inr_per_trade": round(mean * budget, 0)})
    ok = [x for x in rows if x.get("n_eff") and x["n_eff"] >= 20 and x["tail5_r"] >= -1.6]
    best = max(ok, key=lambda x: x["mean_r"], default=None)
    return {"side": side, "r_mult": r_mult, "hold": hold, "budget": budget, "condition": condition,
            "state_today": STATE_LABEL.get(int(st[last]), "not enough history for the 200-day average"),
            "close": round(float(c[last]), 2), "atr": round(float(atr[last]), 2) if math.isfinite(atr[last]) else None,
            "sessions": len(c), "today": today, "rows": rows, "best": best["name"] if best else None,
            "best_rule": "highest mean R after costs among stops with an effective sample of 20+ and a 5% tail no worse than -1.6R",
            "note": "Base rates on this stock's own history (entries at every qualifying close, overlapping windows): not a forecast."}
