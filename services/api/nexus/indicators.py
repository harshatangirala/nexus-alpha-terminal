"""Reference technical-indicator implementations (pure Python).

Conventions are documented in docs/QUANT_METHODS.md and mirrored in
apps/web/src/lib/indicators.ts. Outputs align with the input index; positions
without enough history are ``None`` (never 0).
"""
from __future__ import annotations

import math
from typing import Sequence

Series = list[float | None]


def sma(values: Sequence[float], n: int) -> Series:
    if n <= 0:
        raise ValueError("n must be positive")
    out: Series = [None] * len(values)
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= n:
            acc -= values[i - n]
        if i >= n - 1:
            out[i] = acc / n
    return out


def ema(values: Sequence[float], n: int) -> Series:
    """EMA with alpha = 2/(n+1), seeded with the SMA of the first n values."""
    if n <= 0:
        raise ValueError("n must be positive")
    out: Series = [None] * len(values)
    if len(values) < n:
        return out
    alpha = 2.0 / (n + 1)
    prev = sum(values[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(values)):
        prev = alpha * values[i] + (1 - alpha) * prev
        out[i] = prev
    return out


def rsi(values: Sequence[float], n: int = 14) -> Series:
    """Wilder RSI. First averages are simple means of the first n changes."""
    out: Series = [None] * len(values)
    if len(values) <= n:
        return out
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, len(values))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n

    def value(g: float, l: float) -> float:
        if l == 0.0:
            return 100.0 if g > 0 else 50.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[n] = value(ag, al)
    for i in range(n + 1, len(values)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = value(ag, al)
    return out


def macd(values: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[Series, Series, Series]:
    ef, es = ema(values, fast), ema(values, slow)
    line: Series = [f - s if f is not None and s is not None else None for f, s in zip(ef, es)]
    start = next((i for i, v in enumerate(line) if v is not None), None)
    sig: Series = [None] * len(values)
    if start is not None:
        tail = ema([v for v in line[start:] if v is not None], signal)
        sig[start:] = tail
    hist: Series = [m - s if m is not None and s is not None else None for m, s in zip(line, sig)]
    return line, sig, hist


def bollinger(values: Sequence[float], n: int = 20, k: float = 2.0) -> tuple[Series, Series, Series]:
    """Middle = SMA(n); bands use the population standard deviation (ddof=0)."""
    mid = sma(values, n)
    up: Series = [None] * len(values)
    lo: Series = [None] * len(values)
    for i in range(n - 1, len(values)):
        window = values[i - n + 1:i + 1]
        m = mid[i]
        sd = math.sqrt(sum((x - m) ** 2 for x in window) / n)  # type: ignore[operator]
        up[i], lo[i] = m + k * sd, m - k * sd  # type: ignore[operator]
    return mid, up, lo


def atr(high: Sequence[float], low: Sequence[float], close: Sequence[float], n: int = 14) -> Series:
    """Wilder ATR over true range; first value is the simple mean of the first n TRs."""
    tr = [high[0] - low[0]] + [max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
                               for i in range(1, len(close))]
    out: Series = [None] * len(close)
    if len(tr) < n:
        return out
    prev = sum(tr[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(tr)):
        prev = (prev * (n - 1) + tr[i]) / n
        out[i] = prev
    return out
