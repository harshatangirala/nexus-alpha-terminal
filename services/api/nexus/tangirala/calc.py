"""Pure calculations for the Tangirala board (unit-tested in tests/test_tangirala.py).

Bars are tuples (t, o, h, l, c, v) with t = bar start, UTC epoch seconds.
"""
from __future__ import annotations

import math
from typing import Sequence

Bar = tuple  # (t, o, h, l, c, v)

# Cumulative share of a normal NSE cash-market day's volume traded by N minutes after 09:15 (piecewise linear).
# Approximation of the familiar U-shape (heavy open and close); used only to time-adjust relative volume.
_VOL_CURVE = ((0, 0.0), (15, 0.11), (30, 0.17), (60, 0.27), (120, 0.42), (180, 0.55), (240, 0.67),
              (300, 0.79), (345, 0.89), (375, 1.0))
SESSION_MIN = 375


def cum_volume_share(minutes: float) -> float:
    if minutes <= 0:
        return 0.0
    if minutes >= SESSION_MIN:
        return 1.0
    for (m0, f0), (m1, f1) in zip(_VOL_CURVE, _VOL_CURVE[1:]):
        if minutes <= m1:
            return f0 + (f1 - f0) * (minutes - m0) / (m1 - m0)
    return 1.0


def ema_series(xs: Sequence[float], n: int) -> list[float]:
    if not xs:
        return []
    a = 2.0 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(out[-1] + a * (x - out[-1]))
    return out


def rsi(closes: Sequence[float], n: int = 14) -> float | None:
    """Wilder RSI of the last value. Needs n+1 closes."""
    if len(closes) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def split_cut(closes: Sequence[float]) -> int:
    """Index of the first bar after the most recent price-basis break (split/bonus-like jump, unadjusted data).

    A one-day ratio below 0.6 or above 1.67 is treated as a basis change: levels before it are not comparable.
    """
    cut = 0
    for i in range(1, len(closes)):
        a, b = closes[i - 1], closes[i]
        if a > 0 and b > 0 and (b / a < 0.6 or b / a > 1.67):
            cut = i
    return cut


def daily_context(bars: Sequence[Bar]) -> dict | None:
    """Context from completed daily bars (oldest first, today's bar excluded by the caller)."""
    bars = [b for b in bars if b[4] and b[4] > 0]
    if len(bars) < 2:
        return None
    closes = [b[4] for b in bars]
    cut = split_cut(closes)
    use = bars[cut:] if len(bars) - cut >= 2 else bars[-2:]
    c = [b[4] for b in use]
    last = use[-1]
    yr = use[-250:]
    vols = [b[5] or 0.0 for b in use[-20:]]
    trs = []
    for i in range(1, len(use)):
        h, low, pc = use[i][2], use[i][3], use[i - 1][4]
        trs.append(max(h - low, abs(h - pc), abs(low - pc)))
    atr = None
    if len(trs) >= 14:
        atr = sum(trs[:14]) / 14
        for tr in trs[14:]:
            atr = (atr * 13 + tr) / 14
    def sma(n: int) -> float | None:
        return sum(c[-n:]) / n if len(c) >= n else None
    def ret(n: int) -> float | None:
        return (c[-1] / c[-1 - n] - 1) * 100 if len(c) > n and c[-1 - n] > 0 else None
    return {
        "date_t": int(last[0]), "pdc": last[4], "pdh": last[2], "pdl": last[3], "pdo": last[1],
        "avg_vol20": (sum(vols) / len(vols)) if vols else None,
        "hi52": max(b[2] for b in yr), "lo52": min(b[3] for b in yr),
        "atr_pct": (atr / last[4] * 100) if atr and last[4] else None,
        "sma20": sma(20), "sma50": sma(50), "sma200": sma(200),
        "rsi_d": rsi(c[-120:], 14), "r5d": ret(5), "r20d": ret(20), "r60d": ret(60),
        "bars": len(use), "basis_break": cut > 0,
    }


def pct(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or not b:
        return None
    return (a / b - 1.0) * 100.0


def sigma_move(ret_pct: float | None, atr_pct: float | None, minutes: float) -> float | None:
    """A move in units of its typical size: ATR%(daily) scaled by sqrt(minutes / session minutes)."""
    if ret_pct is None or not atr_pct:
        return None
    s = atr_pct * math.sqrt(max(minutes, 1.0) / SESSION_MIN)
    return ret_pct / s if s > 0 else None


def rnd(x: float | None, d: int = 2) -> float | None:
    if x is None or x != x or x == math.inf or x == -math.inf:     # None, NaN or infinite -> missing
        return None
    return round(x, d)
