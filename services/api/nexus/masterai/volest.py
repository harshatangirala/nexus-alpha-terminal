"""Volatility from daily OHLC bars and its forecast (2026-12-17). Pure numpy.

Close-to-close volatility wastes the high, the low and the open. With daily bars only (what the fund has for 2010-2026):
  parkinson        range-based, assumes no drift and no overnight gap (Parkinson 1980)
  garman_klass     adds open and close, still no gap (Garman & Klass 1980)
  rogers_satchell  allows a drift (Rogers & Satchell 1991)
  yang_zhang       allows drift AND the overnight gap; the estimator to use on NSE stocks, whose opening auction gaps
                   are large (Yang & Zhang 2000)
  har_rv           next-day variance from daily, weekly and monthly averages of a daily variance proxy (Corsi 2009).
                   Corsi uses intraday realised variance; with daily bars the per-day Garman-Klass variance is the proxy.
All return DAILY volatility (or variance where named); multiply by sqrt(252) for a year.
"""
from __future__ import annotations

import math

import numpy as np


def _ohlc(o, h, l, c):
    o, h, l, c = (np.asarray(x, float) for x in (o, h, l, c))
    ok = np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & (o > 0) & (h > 0) & (l > 0) & (c > 0)
    return o, h, l, c, ok


def parkinson(h, l) -> float | None:
    h, l = np.asarray(h, float), np.asarray(l, float)
    ok = np.isfinite(h) & np.isfinite(l) & (h > 0) & (l > 0)
    if ok.sum() < 2:
        return None
    x = np.log(h[ok] / l[ok]) ** 2
    return float(math.sqrt(x.mean() / (4 * math.log(2))))


def gk_daily_var(o, h, l, c) -> np.ndarray:
    """Per-day Garman-Klass variance (NaN where a bar is incomplete)."""
    o, h, l, c, ok = _ohlc(o, h, l, c)
    out = np.full(len(o), np.nan)
    hl, co = np.log(h[ok] / l[ok]), np.log(c[ok] / o[ok])
    out[ok] = 0.5 * hl ** 2 - (2 * math.log(2) - 1) * co ** 2
    return out


def garman_klass(o, h, l, c) -> float | None:
    v = gk_daily_var(o, h, l, c)
    v = v[np.isfinite(v)]
    return None if len(v) < 2 else float(math.sqrt(max(v.mean(), 0.0)))


def rogers_satchell(o, h, l, c) -> float | None:
    o, h, l, c, ok = _ohlc(o, h, l, c)
    if ok.sum() < 2:
        return None
    o, h, l, c = o[ok], h[ok], l[ok], c[ok]
    x = np.log(h / c) * np.log(h / o) + np.log(l / c) * np.log(l / o)
    return float(math.sqrt(max(x.mean(), 0.0)))


def yang_zhang(o, h, l, c) -> float | None:
    """sigma^2 = var(overnight) + k var(open-to-close) + (1-k) RS, k = 0.34 / (1.34 + (n+1)/(n-1)). Needs n >= 3 bars;
    the first bar only supplies a previous close."""
    o, h, l, c, ok = _ohlc(o, h, l, c)
    ok2 = ok[1:] & ok[:-1]
    n = int(ok2.sum())
    if n < 3:
        return None
    on = np.log(o[1:][ok2] / c[:-1][ok2])
    oc = np.log(c[1:][ok2] / o[1:][ok2])
    hh, ll, oo, cc = h[1:][ok2], l[1:][ok2], o[1:][ok2], c[1:][ok2]
    rs = np.log(hh / cc) * np.log(hh / oo) + np.log(ll / cc) * np.log(ll / oo)
    k = 0.34 / (1.34 + (n + 1) / (n - 1))
    v = on.var(ddof=1) + k * oc.var(ddof=1) + (1 - k) * rs.mean()
    return float(math.sqrt(max(v, 0.0)))


def close_to_close(c) -> float | None:
    c = np.asarray(c, float)
    r = np.diff(np.log(c[np.isfinite(c) & (c > 0)]))
    return None if len(r) < 2 else float(r.std(ddof=1))


def har_rv(rv, horizon: int = 1) -> dict | None:
    """Fit RV(t+1) = b0 + bd RV(t) + bw mean(RV t-4..t) + bm mean(RV t-21..t) by OLS on a daily variance series and
    forecast the next ``horizon`` days' average variance. Needs about 100 days. Returns daily volatility."""
    v = np.asarray(rv, float)
    v = v[np.isfinite(v)]
    v = np.maximum(v, 0.0)
    if len(v) < 100:
        return None
    d = v
    w = np.convolve(v, np.ones(5) / 5, mode="full")[:len(v)]
    m = np.convolve(v, np.ones(22) / 22, mode="full")[:len(v)]
    idx = np.arange(21, len(v) - 1)
    X = np.column_stack([np.ones(len(idx)), d[idx], w[idx], m[idx]])
    y = v[idx + 1]
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    fit = X @ beta
    ss = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float(((y - fit) ** 2).sum()) / ss if ss > 0 else 0.0
    x = np.array([1.0, d[-1], w[-1], m[-1]])
    path, hist = [], list(v[-22:])
    for _ in range(max(1, horizon)):
        nxt = max(float(np.dot(beta, [1.0, hist[-1], np.mean(hist[-5:]), np.mean(hist[-22:])])), 0.0)
        path.append(nxt)
        hist.append(nxt)
    var_next = max(float(x @ beta), 0.0)
    return {"b": [float(b) for b in beta], "r2": r2, "n": int(len(idx)), "vol_next": math.sqrt(var_next),
            "vol_horizon": math.sqrt(float(np.mean(path))), "horizon": int(horizon)}


def ohlc_vols(a: np.ndarray, window: int = 20) -> dict:
    """All estimators on the last ``window`` bars of a [t, o, h, l, c, v] array, annualised, plus HAR-RV on the whole."""
    if a is None or len(a) < window + 1:
        return {}
    o, h, l, c = a[:, 1], a[:, 2], a[:, 3], a[:, 4]
    s = slice(-window - 1, None)
    k = math.sqrt(252)
    out = {"cc": close_to_close(c[s]), "parkinson": parkinson(h[s][1:], l[s][1:]),
           "gk": garman_klass(o[s][1:], h[s][1:], l[s][1:], c[s][1:]),
           "rs": rogers_satchell(o[s][1:], h[s][1:], l[s][1:], c[s][1:]), "yz": yang_zhang(o[s], h[s], l[s], c[s])}
    out = {key: (None if v is None else round(v * k, 4)) for key, v in out.items()}
    har = har_rv(gk_daily_var(o, h, l, c)[-750:], horizon=10)
    out["har"] = None if not har else {"vol_next": round(har["vol_next"] * k, 4), "vol_10d": round(har["vol_horizon"] * k, 4),
                                       "r2": round(har["r2"], 3), "n": har["n"]}
    out["window"] = window
    return out
