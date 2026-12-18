"""Performance and tail-risk metrics for the fund, its agents and research results (2026-12-17).

Pure numpy: no broker, network or clock. Per-period returns in, plain floats out; None where a metric is undefined
(never a filler number). Conventions: periods_per_year 252 for daily data; the risk-free rate is 0 unless given (the
fund's returns are judged as excess over cash only where stated).

  sharpe, sortino, calmar, omega, ulcer, tail_ratio, drawdowns     classic tear-sheet statistics
  information_ratio, treynor                                        relative to a benchmark (NIFTY)
  cornish_fisher_var, hist_var_es                                    tail risk with fat tails and skew
  min_track_record (MinTRL), min_backtest_length (MinBTL)            how much evidence a Sharpe ratio needs
  sign_flip_pvalue                                                    Monte Carlo test that the mean exceeds 0
  tearsheet                                                           all of the above in one dict
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from . import evidence as E

_N = NormalDist()


def _a(x) -> np.ndarray:
    a = np.asarray(x, float).ravel()
    return a[np.isfinite(a)]


def sharpe(r, periods: int = 252, rf: float = 0.0) -> float | None:
    a = _a(r) - rf / periods
    if len(a) < 3 or a.std(ddof=1) <= 0:
        return None
    return float(a.mean() / a.std(ddof=1) * math.sqrt(periods))


def sortino(r, periods: int = 252, target: float = 0.0) -> float | None:
    """Mean excess over target divided by downside deviation sqrt(mean(min(r - target, 0)^2)) (Sortino & Price 1994)."""
    a = _a(r)
    if len(a) < 3:
        return None
    dd = math.sqrt(float(np.mean(np.minimum(a - target, 0.0) ** 2)))
    return None if dd <= 0 else float((a.mean() - target) / dd * math.sqrt(periods))


def drawdowns(equity) -> dict | None:
    """Maximum drawdown of an equity curve (levels, not returns), where it happened, and the recovery."""
    e = _a(equity)
    if len(e) < 2 or (e <= 0).any():
        return None
    peak = np.maximum.accumulate(e)
    dd = 1.0 - e / peak
    t = int(dd.argmax())
    p = int(np.argmax(e[:t + 1] == peak[t])) if t else 0
    rec = next((i for i in range(t, len(e)) if e[i] >= peak[t]), None)
    longest, cur = 0, 0
    for x in dd:
        cur = cur + 1 if x > 0 else 0
        longest = max(longest, cur)
    return {"max_dd": float(dd[t]), "peak_i": p, "trough_i": t, "recovery_i": rec,
            "recovery_periods": None if rec is None else rec - t, "underwater_now": float(dd[-1]),
            "longest_underwater": longest, "ulcer": float(math.sqrt(np.mean((100 * dd) ** 2)))}


def equity_from_returns(r) -> np.ndarray:
    return np.cumprod(1.0 + _a(r))


def calmar(r, periods: int = 252) -> float | None:
    """Annualised compound return / maximum drawdown."""
    a = _a(r)
    if len(a) < 20:
        return None
    eq = equity_from_returns(a)
    d = drawdowns(np.r_[1.0, eq])
    if not d or d["max_dd"] <= 0:
        return None
    cagr = float(eq[-1] ** (periods / len(a)) - 1)
    return cagr / d["max_dd"]


def omega(r, threshold: float = 0.0) -> float | None:
    """Gains above the threshold over losses below it (Keating & Shadwick 2002): uses the whole distribution."""
    a = _a(r)
    lo = float(np.sum(np.maximum(threshold - a, 0.0)))
    return None if len(a) < 3 or lo <= 0 else float(np.sum(np.maximum(a - threshold, 0.0)) / lo)


def tail_ratio(r) -> float | None:
    """|95th percentile| / |5th percentile|: above 1 the right tail is fatter than the left."""
    a = _a(r)
    if len(a) < 20:
        return None
    lo = abs(float(np.percentile(a, 5)))
    return None if lo <= 0 else abs(float(np.percentile(a, 95))) / lo


def information_ratio(r, bench, periods: int = 252) -> dict | None:
    a, b = np.asarray(r, float), np.asarray(bench, float)
    ok = np.isfinite(a) & np.isfinite(b)
    act = a[ok] - b[ok]
    if len(act) < 3 or act.std(ddof=1) <= 0:
        return None
    te = float(act.std(ddof=1) * math.sqrt(periods))
    return {"ir": float(act.mean() * periods / te), "tracking_error": te, "active_mean_ann": float(act.mean() * periods)}


def treynor(r, bench, periods: int = 252, rf: float = 0.0) -> float | None:
    """Annual excess return per unit of beta. Undefined (None) when beta is near zero: a market-neutral book has no
    meaningful Treynor ratio."""
    ba = E.beta_alpha(np.asarray(r, float) - rf / periods, np.asarray(bench, float) - rf / periods)
    if not ba or abs(ba["beta"]) < 0.1:
        return None
    return float((np.nanmean(np.asarray(r, float)) - rf / periods) * periods / ba["beta"])


def cornish_fisher_var(r, level: float = 0.99) -> dict | None:
    """One-period VaR and the normal VaR for comparison, as positive losses in return units. The Cornish-Fisher
    expansion bends the normal quantile by the sample skewness S and excess kurtosis K:
    z_cf = z + (z^2-1)S/6 + (z^3-3z)K/24 - (2z^3-5z)S^2/36 (Favre & Galeano 2002)."""
    a = _a(r)
    if len(a) < 30:
        return None
    mu, sd = float(a.mean()), float(a.std(ddof=1))
    _sr, s, k, _n = E.moments(a)
    k -= 3.0
    z = _N.inv_cdf(1 - level)
    zcf = z + (z * z - 1) * s / 6 + (z ** 3 - 3 * z) * k / 24 - (2 * z ** 3 - 5 * z) * s * s / 36
    return {"var": float(-(mu + zcf * sd)), "var_normal": float(-(mu + z * sd)), "skew": s, "excess_kurt": k, "z_cf": zcf}


def hist_var_es(r, level: float = 0.99) -> dict | None:
    a = np.sort(_a(r))
    if len(a) < 30:
        return None
    k = max(int(math.floor((1 - level) * len(a))), 1)
    return {"var": float(-np.quantile(a, 1 - level)), "es": float(-a[:k].mean())}


def min_track_record(r, sr_star: float = 0.0, conf: float = 0.95) -> float | None:
    """Minimum track record length in periods for the observed Sharpe ratio to exceed sr_star (per period) with the
    given confidence (Bailey & Lopez de Prado 2012): 1 + (1 - g3*SR + (g4-1)/4*SR^2) * (z / (SR - SR*))^2.
    None when the observed Sharpe ratio is not above sr_star (no amount of the same record would prove it)."""
    sr, g3, g4, n = E.moments(r)
    if n < 3 or sr <= sr_star:
        return None
    z = _N.inv_cdf(conf)
    return float(1 + (1 - g3 * sr + (g4 - 1) / 4 * sr * sr) * (z / (sr - sr_star)) ** 2)


def min_backtest_length(n_trials: int, sr_ann: float = 1.0) -> float | None:
    """Years of data below which the best of n_trials zero-edge strategies is expected to show an annualised Sharpe
    ratio of at least sr_ann (Bailey, Borwein, Lopez de Prado & Zhu 2014): E[max]^2 / sr_ann^2 with unit variance."""
    if n_trials < 2 or sr_ann <= 0:
        return None
    return float(E.expected_max_sr(n_trials, 1.0) ** 2 / sr_ann ** 2)


def sign_flip_pvalue(r, n_perm: int = 5000, seed: int = 0) -> float | None:
    """One-sided Monte Carlo p-value for mean > 0 by random sign flips (exact under a symmetric null with independent
    periods; autocorrelated returns make it too optimistic, so it complements, not replaces, the Newey-West t)."""
    a = _a(r)
    if len(a) < 10:
        return None
    rng = np.random.default_rng(seed)
    obs = float(a.mean())
    flips = rng.choice((-1.0, 1.0), size=(n_perm, len(a)))
    sims = (flips * a).mean(axis=1)
    return float((1 + np.sum(sims >= obs)) / (n_perm + 1))


def _r(x, d=4):
    return None if x is None or not math.isfinite(x) else round(float(x), d)


def tearsheet(r, bench=None, periods: int = 252, n_trials: int = 1, equity=None) -> dict:
    """Every metric above for one return series (per period), optionally against a benchmark series of equal length."""
    a = _a(r)
    out: dict = {"n": int(len(a))}
    if len(a) < 3:
        return out
    eq = _a(equity) if equity is not None else np.r_[1.0, equity_from_returns(a)]
    d = drawdowns(eq) or {}
    sr, sk, ku, n = E.moments(a)
    out.update({
        "mean_ann": _r(float(a.mean()) * periods), "vol_ann": _r(float(a.std(ddof=1)) * math.sqrt(periods)),
        "sharpe": _r(sharpe(a, periods)), "sortino": _r(sortino(a, periods)), "calmar": _r(calmar(a, periods)),
        "omega": _r(omega(a)), "tail_ratio": _r(tail_ratio(a)), "skew": _r(sk), "kurt": _r(ku),
        "max_dd": _r(d.get("max_dd")), "ulcer": _r(d.get("ulcer")), "underwater_now": _r(d.get("underwater_now")),
        "recovery_periods": d.get("recovery_periods"), "longest_underwater": d.get("longest_underwater"),
        "psr": _r(E.psr(sr, n, sk, ku, 0.0)), "dsr": _r(E.deflated_sharpe(a, n_trials)["dsr"]) if n_trials > 1 else None,
        "min_trl": _r(min_track_record(a), 1), "sign_flip_p": _r(sign_flip_pvalue(a)),
        "nw_t": _r(E.newey_west_t(a, 5)["t"]), "var99_cf": cornish_fisher_var(a), "var99_hist": hist_var_es(a)})
    if bench is not None:
        b = np.asarray(bench, float)[-len(a):] if len(bench) >= len(a) else None
        if b is not None:
            ba = E.beta_alpha(a, b) or {}
            ir = information_ratio(a, b, periods) or {}
            out.update({"beta": _r(ba.get("beta")), "alpha_ann": _r((ba.get("alpha") or 0) * periods) if ba else None,
                        "alpha_t": _r(ba.get("alpha_t")), "ir": _r(ir.get("ir")), "tracking_error": _r(ir.get("tracking_error")),
                        "treynor": _r(treynor(a, b, periods))})
    return out
