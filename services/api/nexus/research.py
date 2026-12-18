"""Research analytics on daily candles: technical snapshot and screener metrics.

All values are computed locally with the tested reference indicators (``indicators.py``).
Signals are descriptive labels (e.g. "above 200-day SMA"), never recommendations.
Conventions: docs/QUANT_METHODS.md, "Technicals and screener".
"""
from __future__ import annotations

import math
from typing import Sequence

from .contracts import Candle
from .indicators import atr, bollinger, ema, macd, rsi, sma


def _last(series: Sequence[float | None]) -> float | None:
    return series[-1] if series and series[-1] is not None else None


def realized_vol(closes: Sequence[float], n: int = 20) -> float | None:
    """Annualised close-to-close volatility of the last n daily log returns (sample std, ddof=1, sqrt(252))."""
    if len(closes) < n + 1:
        return None
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - n, len(closes))]
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / (n - 1)
    return math.sqrt(var) * math.sqrt(252)


def period_return(closes: Sequence[float], n: int) -> float | None:
    return (closes[-1] / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] else None


def technical_snapshot(candles: Sequence[Candle]) -> dict:
    """Latest values of the standard indicator set plus descriptive state labels."""
    c = [x.c for x in candles]
    h = [x.h for x in candles]
    lo = [x.l for x in candles]
    if len(c) < 2:
        return {"bars": len(c), "values": {}, "states": []}
    last = c[-1]
    mid, up, dn = bollinger(c, 20, 2.0)
    _line, _sig, hist = macd(c)
    a14 = _last(atr(h, lo, c, 14))
    window = c[-252:]
    hi52, lo52 = max(h[-252:]), min(lo[-252:])
    values = {
        "close": last,
        "rsi_14": _last(rsi(c, 14)),
        "sma_20": _last(sma(c, 20)), "sma_50": _last(sma(c, 50)), "sma_200": _last(sma(c, 200)),
        "ema_20": _last(ema(c, 20)), "ema_50": _last(ema(c, 50)),
        "macd_hist": _last(hist),
        "bb_pct_b": ((last - dn[-1]) / (up[-1] - dn[-1])) if up[-1] is not None and up[-1] != dn[-1] else None,
        "atr_14": a14, "atr_pct": (a14 / last * 100) if a14 else None,
        "ret_20d": period_return(c, 20), "ret_60d": period_return(c, 60), "ret_250d": period_return(c, 250),
        "vol_20d": realized_vol(c, 20),
        "high_52w": hi52, "low_52w": lo52, "dist_52w_high_pct": (last / hi52 - 1) * 100 if hi52 else None,
        "window_bars": len(window),
    }
    states: list[str] = []
    for n in (50, 200):
        s = values[f"sma_{n}"]
        if s is not None:
            states.append(f"{'above' if last > s else 'below'} {n}-day SMA")
    if values["sma_50"] is not None and values["sma_200"] is not None:
        states.append("50-day SMA above 200-day SMA" if values["sma_50"] > values["sma_200"] else "50-day SMA below 200-day SMA")
    r = values["rsi_14"]
    if r is not None:
        states.append("RSI(14) at or above 70" if r >= 70 else "RSI(14) at or below 30" if r <= 30 else "RSI(14) between 30 and 70")
    return {"bars": len(c), "values": values, "states": states}


SCREEN_FIELDS = ("last", "change_pct", "volume", "ret_20d", "ret_60d", "vol_20d", "rsi_14", "dist_52w_high_pct",
                 "above_sma_50", "above_sma_200")


def screen_matrix(closes: "np.ndarray", highs: "np.ndarray", n: int = 14) -> dict[str, "np.ndarray"]:
    """Vectorised :func:`screen_row` for many instruments at once (full-catalog screener).

    ``closes``/``highs``: shape (instruments, T), each row right-aligned (most recent bar last) and
    left-padded with NaN where an instrument has fewer bars. Same conventions as the reference
    indicators; ``tests/test_backfill.py`` checks it against ``screen_row`` on the same series.
    Returns arrays with NaN where a metric is not computable.
    """
    import numpy as np

    c = np.asarray(closes, dtype=float)
    k, t = c.shape
    bars = np.sum(~np.isnan(c), axis=1)
    last = c[:, -1]

    def back(i: int) -> np.ndarray:
        return c[:, -1 - i] if t > i else np.full(k, np.nan)

    with np.errstate(invalid="ignore", divide="ignore"):
        ret20 = np.where(bars > 20, (last / back(20) - 1) * 100, np.nan)
        ret60 = np.where(bars > 60, (last / back(60) - 1) * 100, np.nan)
        lr = np.log(c[:, -20:] / c[:, -21:-1]) if t >= 21 else np.full((k, 20), np.nan)
        vol20 = np.where(bars >= 21, np.std(lr, axis=1, ddof=1) * math.sqrt(252), np.nan)
        sma50 = np.where(bars >= 50, np.mean(c[:, -50:], axis=1) if t >= 50 else np.nan, np.nan)
        sma200 = np.where(bars >= 200, np.mean(c[:, -200:], axis=1) if t >= 200 else np.nan, np.nan)
        hh = np.asarray(highs, dtype=float)[:, -252:]
        hi52 = np.max(np.where(np.isnan(hh), -np.inf, hh), axis=1)      # all-NaN rows -> -inf -> NaN below
        dist52 = np.where(hi52 > 0, (last / hi52 - 1) * 100, np.nan)
    # Wilder RSI with per-row start positions: first averages are simple means of the first n changes.
    d = np.diff(c, axis=1)
    seen = np.zeros(k, dtype=int)
    sg, sl = np.zeros(k), np.zeros(k)
    for j in range(d.shape[1]):
        x = d[:, j]
        ok = ~np.isnan(x)
        g, lo = np.where(ok, np.maximum(x, 0.0), 0.0), np.where(ok, np.maximum(-x, 0.0), 0.0)
        seen = seen + ok
        warm = ok & (seen <= n)
        sg, sl = np.where(warm, sg + g, sg), np.where(warm, sl + lo, sl)
        first = ok & (seen == n)
        sg, sl = np.where(first, sg / n, sg), np.where(first, sl / n, sl)
        later = ok & (seen > n)
        sg, sl = np.where(later, (sg * (n - 1) + g) / n, sg), np.where(later, (sl * (n - 1) + lo) / n, sl)
    with np.errstate(invalid="ignore", divide="ignore"):
        rsi_v = np.where(sl == 0, np.where(sg > 0, 100.0, 50.0), 100.0 - 100.0 / (1.0 + sg / sl))
    rsi_v = np.where(seen >= n, rsi_v, np.nan)
    return {"bars": bars, "last": last, "ret_20d": ret20, "ret_60d": ret60, "vol_20d": vol20, "rsi_14": rsi_v,
            "dist_52w_high_pct": dist52, "sma_50": sma50, "sma_200": sma200}


def screen_row(candles: Sequence[Candle]) -> dict:
    snap = technical_snapshot(candles)
    v = snap["values"]
    if not v:
        return {}
    last = v["close"]
    return {"ret_20d": v["ret_20d"], "ret_60d": v["ret_60d"], "vol_20d": v["vol_20d"], "rsi_14": v["rsi_14"],
            "dist_52w_high_pct": v["dist_52w_high_pct"],
            "above_sma_50": None if v["sma_50"] is None else last > v["sma_50"],
            "above_sma_200": None if v["sma_200"] is None else last > v["sma_200"], "bars": snap["bars"]}


# ----------------------------------------------------------- demo fundamentals
SECTOR_PROFILE = {   # (P/E centre, P/B centre, ROE centre %, D/E centre, dividend yield %)
    "Banks": (14, 2.0, 14, 0.0, 1.0), "Financials": (24, 3.2, 15, 1.8, 0.5), "IT": (26, 7.0, 28, 0.1, 2.4),
    "FMCG": (48, 10.0, 30, 0.2, 1.8), "Energy": (13, 1.6, 12, 0.6, 3.0), "Auto": (24, 4.5, 18, 0.3, 1.2),
    "Pharma": (30, 4.0, 16, 0.2, 0.8), "Metals": (14, 1.8, 13, 0.7, 2.0), "Power": (17, 2.2, 12, 1.4, 2.5),
    "Telecom": (40, 7.0, 15, 1.5, 0.4), "Consumer": (60, 12.0, 20, 0.3, 0.3), "Materials": (35, 3.5, 10, 0.4, 0.6),
    "Capital Goods": (38, 6.0, 16, 0.3, 0.7), "Infrastructure": (30, 3.5, 12, 1.2, 0.5), "Healthcare": (60, 9.0, 15, 0.4, 0.3),
}


def demo_company(symbol: str, sector: str | None, price: float, size_tier: int | None, z) -> dict:
    """Clearly simulated fundamentals for DEMO mode (never presented as company data)."""
    pe0, pb0, roe0, de0, dy0 = SECTOR_PROFILE.get(sector or "", (25, 3.0, 14, 0.5, 1.0))
    j = lambda *p: math.exp(0.25 * z(symbol, "fund", *p))  # noqa: E731
    pe, pb = pe0 * j("pe"), pb0 * j("pb")
    eps = price / pe
    mcap = {5: 1_500_000, 4: 600_000, 3: 300_000, 2: 150_000, 1: 80_000}.get(size_tier or 0, 30_000) * j("mcap")
    promoter = round(max(0.0, min(75.0, 50 + 12 * z(symbol, "promoter"))), 2)
    fii = max(2.0, 18 + 6 * z(symbol, "fii"))
    dii = max(2.0, 16 + 5 * z(symbol, "dii"))
    cap = 95.0 - promoter                       # keep >= 5% public float; holdings always sum to 100
    if fii + dii > cap:
        scale = cap / (fii + dii)
        fii, dii = fii * scale, dii * scale
    fii, dii = round(fii, 2), round(dii, 2)
    return {
        "CO": {"MARKET_CAP": round(mcap, 1), "SECTOR": sector or "Unclassified", "INDUSTRY": f"{sector or 'Unclassified'} (simulated)",
               "EPS": round(eps, 2), "BOOK_VALUE": round(price / pb, 2), "DIVIDEND_YIELD": round(dy0 * j("dy"), 2),
               "EBITDA": round(mcap / pe * 1.6, 0), "FIFTY_TWO_WEEK_HIGH": round(price * (1 + 0.15 * j("hi")), 2),
               "FIFTY_TWO_WEEK_LOW": round(price * (1 - 0.2 * j("lo") / 1.3), 2)},
        "RATIOS": {"PE_RATIO": round(pe, 1), "PB_RATIO": round(pb, 2), "ROE": round(roe0 * j("roe"), 1),
                   "ROCE": round(roe0 * 1.15 * j("roce"), 1), "DEBT_TO_EQUITY": round(de0 * j("de"), 2),
                   "PE_TO_SECTOR_PE": round(pe / pe0, 2), "INDUSTRY_PB_RATIO": pb0, "INDUSTRY_DIVIDEND_YIELD": dy0},
        "SHP": {"REPORTING_PERIOD": "SIMULATED", "PROMOTER_HOLDING": promoter, "FII_HOLDING": fii,
                "DII_HOLDING": dii, "PUBLIC_HOLDING": round(100 - promoter - fii - dii, 2),
                "CHANGE_IN_FII_HOLDING": round(0.6 * z(symbol, "dfii"), 2), "CHANGE_IN_DII_HOLDING": round(0.5 * z(symbol, "ddii"), 2)},
    }
