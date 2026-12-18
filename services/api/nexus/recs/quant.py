"""Pure maths of the recommendation desk (no I/O): barrier probabilities, sizing, option structure P&L and POP.

Conventions: prices in rupees; sigma is DAILY log-return volatility unless named *_ann; option legs follow
masterai.quantlib.payoff_at_expiry: {"right": "CE"|"PE"|"FUT", "strike": K, "side": +1 long / -1 short, "units": 1}.
Net premium per unit: positive = credit received, negative = debit paid.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

SQ252 = math.sqrt(252.0)


def ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ====================================================================== barrier probabilities
def p_up_first(s: float, up: float, dn: float, sigma: float, drift: float = 0.0) -> float | None:
    """P(log price touches ln(up) before ln(dn)), Brownian motion with daily drift ``drift`` and vol ``sigma``,
    no time limit. Driftless: ln(s/dn) / ln(up/dn)."""
    if not (s > 0 and up > s > dn > 0 and sigma > 0):
        return None
    a, b = math.log(s / dn), math.log(up / s)
    k = 2.0 * drift / (sigma * sigma)
    if abs(k * (a + b)) < 1e-9:
        return a / (a + b)
    # scale function s(x) = exp(-k x): P(+b before -a) = (1 - e^{k a}) / (e^{-k b} - e^{k a})
    num = 1.0 - math.exp(k * a)
    den = math.exp(-k * b) - math.exp(k * a)
    return min(1.0, max(0.0, num / den)) if den != 0 else None


def p_touch(s: float, level: float, sigma: float, h: float) -> float | None:
    """P(driftless log price touches ``level`` within h days) = 2 * (1 - N(|ln(level/s)| / (sigma sqrt h)))."""
    if not (s > 0 and level > 0 and sigma > 0 and h > 0):
        return None
    return min(1.0, 2.0 * (1.0 - ncdf(abs(math.log(level / s)) / (sigma * math.sqrt(h)))))


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None, float | None]:
    """Wilson score interval of a hit rate: (p, lo, hi)."""
    if n <= 0:
        return None, None, None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, max(0.0, c - w), min(1.0, c + w)


def expected_r(p: float, rr: float) -> float:
    """Expected result in R (risk units) of a bet that wins rr R with probability p and loses 1 R otherwise."""
    return p * rr - (1 - p)


def kelly(p: float, rr: float) -> float:
    return max(0.0, p - (1 - p) / rr) if rr > 0 else 0.0


# ====================================================================== sizing
def size_position(capital: float, risk_pct: float, entry: float, stop: float, max_pos_pct: float, lot: int = 1,
                  margin_rate: float = 1.0) -> dict:
    """Quantity so that a stop-out loses ``risk_pct`` % of capital, capped so the position's capital use
    (notional x margin_rate) stays within ``max_pos_pct`` % of capital. Rounded down to whole lots."""
    per_unit = abs(entry - stop)
    lot = max(1, int(lot))
    if not (capital > 0 and entry > 0 and per_unit > 0):
        return {"qty": 0, "lots": 0, "risk": 0.0, "notional": 0.0, "capital_used": 0.0, "capped": False}
    q_risk = capital * risk_pct / 100.0 / per_unit
    q_cap = capital * max_pos_pct / 100.0 / (entry * max(margin_rate, 1e-9))
    q = min(q_risk, q_cap)
    lots = int(q // lot)
    qty = lots * lot
    return {"qty": qty, "lots": lots, "risk": qty * per_unit, "notional": qty * entry, "capital_used": qty * entry * margin_rate,
            "capped": q_cap < q_risk}


# ====================================================================== options
def payoff(legs: list[dict], s: np.ndarray | float) -> np.ndarray:
    s = np.asarray(s, dtype=float)
    out = np.zeros_like(s)
    for lg in legs:
        u = lg["side"] * lg.get("units", 1)
        if lg["right"] == "CE":
            out = out + u * np.maximum(s - lg["strike"], 0.0)
        elif lg["right"] == "PE":
            out = out + u * np.maximum(lg["strike"] - s, 0.0)
        else:
            out = out + u * (s - lg["strike"])
    return out


def pnl_at_expiry(legs: list[dict], prem: float, s: np.ndarray | float) -> np.ndarray:
    """Per-unit P&L at expiry: payoff + net premium (credit > 0)."""
    return payoff(legs, s) + prem


def max_profit_loss(legs: list[dict], prem: float, spot: float) -> tuple[float | None, float | None]:
    """(max profit, max loss as a positive number) per unit at expiry; None when unbounded."""
    ks = sorted({lg["strike"] for lg in legs if lg["right"] in ("CE", "PE")}) or [spot]
    grid = np.array([1e-6] + ks + [ks[-1] * 4.0])
    v = pnl_at_expiry(legs, prem, grid)
    slope_hi = float(pnl_at_expiry(legs, prem, ks[-1] * 8.0) - v[-1])
    mp = None if slope_hi > 1e-9 else float(v.max())
    ml = None if slope_hi < -1e-9 else float(max(0.0, -v.min()))
    return mp, ml


def breakevens(legs: list[dict], prem: float, spot: float) -> list[float]:
    ks = sorted({lg["strike"] for lg in legs if lg["right"] in ("CE", "PE")}) or [spot]
    lo, hi = min(ks[0], spot) * 0.5, max(ks[-1], spot) * 1.5
    x = np.linspace(lo, hi, 4001)
    y = pnl_at_expiry(legs, prem, x)
    out = []
    sgn = np.sign(y)
    for i in np.nonzero(sgn[:-1] * sgn[1:] < 0)[0]:
        out.append(float(x[i] - y[i] * (x[i + 1] - x[i]) / (y[i + 1] - y[i])))
    return [round(b, 2) for b in out]


def lognormal_grid(spot: float, sigma_ann: float, t_years: float, r: float = 0.0, n: int = 801) -> tuple[np.ndarray, np.ndarray]:
    """S_T sample points (equal-probability quantiles of the risk-neutral lognormal) for expectation integrals."""
    v = sigma_ann * math.sqrt(max(t_years, 1e-6))
    z = _zq(n)
    return spot * np.exp((r - 0.5 * sigma_ann * sigma_ann) * t_years + v * z), np.full(n, 1.0 / n)


@lru_cache(maxsize=4)
def _zq(n: int) -> np.ndarray:
    from statistics import NormalDist
    nd = NormalDist()
    return np.array([nd.inv_cdf((i + 0.5) / n) for i in range(n)])


def pop_lognormal(legs: list[dict], prem: float, spot: float, sigma_ann: float, t_years: float) -> tuple[float | None, float | None]:
    """(probability of profit, expected P&L per unit) under a driftless lognormal with the given implied vol."""
    if not (spot > 0 and sigma_ann > 0 and t_years > 0):
        return None, None
    s, w = lognormal_grid(spot, sigma_ann, t_years)
    v = pnl_at_expiry(legs, prem, s)
    return float(w[v > 0].sum()), float((w * v).sum())


def pop_empirical(legs: list[dict], prem: float, spot: float, log_rets: np.ndarray) -> tuple[float | None, float | None, int]:
    """(probability of profit, expected P&L per unit, n) applying historical h-day log returns of the underlying."""
    r = np.asarray(log_rets, float)
    r = r[np.isfinite(r)]
    if len(r) < 30:
        return None, None, len(r)
    v = pnl_at_expiry(legs, prem, spot * np.exp(r))
    return float((v > 0).mean()), float(v.mean()), len(r)


def hday_log_returns(closes: np.ndarray, h: int, scale: float = 1.0) -> np.ndarray:
    """Overlapping h-session log returns, de-meaned and scaled (scale = target vol / historical vol)."""
    c = np.asarray(closes, float)
    c = c[np.isfinite(c) & (c > 0)]
    h = max(1, int(h))
    if len(c) <= h + 20:
        return np.array([])
    r = np.log(c[h:] / c[:-h])
    return (r - r.mean()) * scale


def var_es_hist(pnl: np.ndarray, level: float = 0.99) -> tuple[float | None, float | None]:
    """Historical VaR and expected shortfall (positive numbers = losses) of a P&L sample."""
    x = np.asarray(pnl, float)
    x = x[np.isfinite(x)]
    if len(x) < 50:
        return None, None
    q = np.quantile(x, 1 - level)
    tail = x[x <= q]
    return float(-q), float(-tail.mean()) if len(tail) else float(-q)
