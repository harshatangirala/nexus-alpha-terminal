"""Statistical tests for research claims.

* Multiple testing: Holm (1979) step-down FWER, Benjamini-Hochberg (1995) FDR, Benjamini-Yekutieli (2001) FDR under
  dependence, and the Harvey & Liu (2014) Sharpe-ratio haircut built on them.
* Paired block bootstrap (calendar-month blocks, Künsch 1989): the same resampled blocks for both models.
* TOST equivalence (Schuirmann 1987) from an estimate and its standard error.
* Sharpe-ratio inference: Probabilistic Sharpe Ratio (Bailey & López de Prado 2012), expected maximum Sharpe of N
  trials and Deflated Sharpe Ratio (Bailey & López de Prado 2014), Probability of Backtest Overfitting by
  combinatorially symmetric cross-validation (Bailey, Borwein, López de Prado & Zhu 2017).
* Newey-West (1987) t-statistic for autocorrelated series (e.g. daily information coefficients).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Callable

import numpy as np
from scipy import stats as sst

EULER_GAMMA = 0.5772156649015329


# --------------------------------------------------------------------------- multiple testing
def holm(pvals) -> np.ndarray:
    p = np.asarray(pvals, float)
    m = len(p)
    order = np.argsort(p)
    adj = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p[i]))
        adj[i] = running
    return adj


def benjamini_hochberg(pvals) -> np.ndarray:
    p = np.asarray(pvals, float)
    m = len(p)
    order = np.argsort(p)[::-1]
    adj = np.empty(m)
    running = 1.0
    for k, i in enumerate(order):
        rank = m - k
        running = min(running, min(1.0, p[i] * m / rank))
        adj[i] = running
    return adj


def benjamini_hochberg_yekutieli(pvals) -> np.ndarray:
    """BHY (Benjamini & Yekutieli 2001) FDR adjustment, valid under arbitrary dependence between tests:
    BH-adjusted p-values times c(m) = sum_{i<=m} 1/i, capped at 1. Harvey & Liu recommend it for strategy search."""
    p = np.asarray(pvals, float)
    m = len(p)
    if m == 0:
        return p
    c_m = float(np.sum(1.0 / np.arange(1, m + 1)))
    return np.minimum(1.0, benjamini_hochberg(p) * c_m)


@dataclass(frozen=True)
class SharpeHaircut:
    sharpe: float          # annualised Sharpe as reported
    years: float
    n_tests: int
    method: str
    t_stat: float
    p_single: float
    p_adjusted: float
    t_adjusted: float
    sharpe_adjusted: float
    haircut: float         # 1 - adjusted / reported (1.0 = nothing left)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def sharpe_t_stat(sharpe_annual: float, years: float) -> float:
    """Harvey & Liu (2014): t = annualised Sharpe x sqrt(years) for i.i.d. returns."""
    return float(sharpe_annual * math.sqrt(years))


def multiple_test_t_hurdle(n_tests: int, alpha: float = 0.05) -> float:
    """Bonferroni t-statistic hurdle for a two-sided test among ``n_tests`` (200 tests -> 3.66)."""
    return float(sst.norm.ppf(1 - alpha / (2 * max(1, n_tests))))


def haircut_from_pvalue(sharpe_annual: float, years: float, p_adjusted: float) -> tuple[float, float]:
    """Sharpe that would produce ``p_adjusted`` on its own: returns (t_adjusted, sharpe_adjusted)."""
    p = min(1.0, max(p_adjusted, 1e-300))
    t_adj = float(sst.norm.ppf(1 - p / 2))
    return t_adj, float(math.copysign(t_adj / math.sqrt(years), sharpe_annual) if years > 0 else float("nan"))


def sharpe_haircut(sharpe_annual: float, years: float, n_tests: int, method: str = "bhy",
                   other_pvals=None) -> SharpeHaircut:
    """Harvey & Liu (2014/2015) Sharpe-ratio haircut for multiple testing.

    SR -> t = SR*sqrt(years) -> two-sided p -> p adjusted for ``n_tests`` -> t* -> SR* = t*/sqrt(years).

    ``method``: "bonferroni" needs only ``n_tests``. "holm" and "bhy" depend on the other tests' p-values: pass the
    ``n_tests - 1`` others (e.g. from the trial ledger) in ``other_pvals``. Without them, Holm falls back to the
    Bonferroni bound (exact when this strategy is the best of the set) and BHY raises, because its value is not
    determined by the count alone."""
    if years <= 0 or n_tests < 1:
        raise ValueError("years must be > 0 and n_tests >= 1")
    t = sharpe_t_stat(abs(sharpe_annual), years)
    p1 = float(2 * (1 - sst.norm.cdf(t)))
    method = method.lower()
    if method == "bonferroni" or (method == "holm" and other_pvals is None):
        p_adj = min(1.0, p1 * n_tests)
        method = "bonferroni" if method == "bonferroni" else "holm(bonferroni bound)"
    elif method in ("holm", "bhy"):
        if other_pvals is None:
            raise ValueError("BHY needs the other tests' p-values (other_pvals); use bonferroni for a count-only bound")
        others = np.asarray(other_pvals, float)
        if len(others) != n_tests - 1:
            raise ValueError(f"other_pvals must hold n_tests - 1 = {n_tests - 1} p-values, got {len(others)}")
        allp = np.concatenate([[p1], others])
        p_adj = float((holm(allp) if method == "holm" else benjamini_hochberg_yekutieli(allp))[0])
    else:
        raise ValueError("method must be bonferroni, holm or bhy")
    t_adj, sr_adj = haircut_from_pvalue(abs(sharpe_annual), years, p_adj)
    sr_adj = math.copysign(sr_adj, sharpe_annual)
    hc = 1.0 - (sr_adj / sharpe_annual) if sharpe_annual else float("nan")
    return SharpeHaircut(float(sharpe_annual), float(years), int(n_tests), method, t, p1, float(p_adj), t_adj,
                         float(sr_adj), float(hc))


# --------------------------------------------------------------------------- bootstrap
@dataclass(frozen=True)
class BootResult:
    estimate: float
    lo: float
    hi: float
    p_two_sided: float
    draws: int
    se: float

    def as_dict(self) -> dict:
        return {"estimate": self.estimate, "lo": self.lo, "hi": self.hi, "p": self.p_two_sided, "B": self.draws, "se": self.se}


def _p_two_sided(draws: np.ndarray) -> float:
    b = len(draws)
    lower = (1 + np.sum(draws <= 0)) / (b + 1)
    upper = (1 + np.sum(draws >= 0)) / (b + 1)
    return float(min(1.0, 2 * min(lower, upper)))


def paired_block_bootstrap_mean(loss_a, loss_b, blocks, n_boot: int = 5000, seed: int = 0, alpha: float = 0.05) -> BootResult:
    """Difference of mean per-row losses (A - B) with calendar-block resampling. Exact for decomposable metrics
    (Brier, log loss, squared error, QLIKE, cost-adjusted returns). Vectorised via block multinomial weights."""
    la, lb = np.asarray(loss_a, float), np.asarray(loss_b, float)
    _, inv = np.unique(np.asarray(blocks), return_inverse=True)
    nb = inv.max() + 1
    sum_d = np.bincount(inv, weights=la - lb, minlength=nb)
    cnt = np.bincount(inv, minlength=nb).astype(float)
    est = float(sum_d.sum() / cnt.sum())
    rng = np.random.default_rng(seed)
    w = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=n_boot).astype(float)
    draws = (w @ sum_d) / np.maximum(w @ cnt, 1e-12)
    lo, hi = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return BootResult(est, float(lo), float(hi), _p_two_sided(draws), n_boot, float(draws.std(ddof=1)))


def paired_block_bootstrap(metric: Callable[[np.ndarray, np.ndarray], float], y, pred_a, pred_b, blocks,
                           n_boot: int = 2000, seed: int = 0, alpha: float = 0.05) -> BootResult:
    """Difference metric(A) - metric(B) for non-decomposable metrics (AUC, macro-F1, R^2)."""
    y, pa, pb, blocks = (np.asarray(x) for x in (y, pred_a, pred_b, blocks))
    ub, inv = np.unique(blocks, return_inverse=True)
    rows = [np.where(inv == k)[0] for k in range(len(ub))]
    est = metric(y, pa) - metric(y, pb)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_boot)
    for b in range(n_boot):
        pick = np.concatenate([rows[k] for k in rng.integers(0, len(ub), len(ub))])
        draws[b] = metric(y[pick], pa[pick]) - metric(y[pick], pb[pick])
    draws = draws[np.isfinite(draws)]
    lo, hi = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return BootResult(float(est), float(lo), float(hi), _p_two_sided(draws), len(draws), float(draws.std(ddof=1)))


def circular_block_bootstrap_stat(x, stat: Callable[[np.ndarray], float], block: int, n_boot: int = 2000,
                                  seed: int = 0, alpha: float = 0.05) -> BootResult:
    """CI of a statistic of one time series (e.g. Sharpe of daily returns) with circular blocks."""
    x = np.asarray(x, float)
    n = len(x)
    rng = np.random.default_rng(seed)
    nblocks = math.ceil(n / block)
    draws = np.empty(n_boot)
    for b in range(n_boot):
        starts = rng.integers(0, n, nblocks)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()[:n] % n
        draws[b] = stat(x[idx])
    lo, hi = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return BootResult(float(stat(x)), float(lo), float(hi), _p_two_sided(draws), n_boot, float(draws.std(ddof=1)))


# --------------------------------------------------------------------------- equivalence
def tost(estimate: float, se: float, margin: float) -> float:
    """Two one-sided tests: p < alpha means the effect is inside (-margin, +margin)."""
    if se <= 0:
        return 0.0 if abs(estimate) < margin else 1.0
    p_low = 1 - sst.norm.cdf((estimate + margin) / se)
    p_high = 1 - sst.norm.cdf((margin - estimate) / se)
    return float(max(p_low, p_high))


# --------------------------------------------------------------------------- Sharpe-ratio inference
def sharpe(returns, periods_per_year: float | None = None) -> float:
    r = np.asarray(returns, float)
    sd = r.std(ddof=1)
    if sd == 0 or len(r) < 2:
        return float("nan")
    s = r.mean() / sd
    return float(s * math.sqrt(periods_per_year)) if periods_per_year else float(s)


def probabilistic_sharpe_ratio(returns, sr_benchmark: float = 0.0) -> float:
    """PSR: probability that the true per-period Sharpe exceeds ``sr_benchmark`` given skew/kurtosis."""
    r = np.asarray(returns, float)
    n = len(r)
    sr = sharpe(r)
    g3 = float(sst.skew(r, bias=False))
    g4 = float(sst.kurtosis(r, fisher=False, bias=False))
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr * sr))
    return float(sst.norm.cdf((sr - sr_benchmark) * math.sqrt(n - 1) / denom))


def expected_max_sharpe(n_trials: int, var_sharpe: float) -> float:
    """Expected maximum of ``n_trials`` per-period Sharpe estimates with cross-trial variance ``var_sharpe``
    under the null of zero skill (False Strategy Theorem)."""
    if n_trials < 2:
        return 0.0
    z1 = sst.norm.ppf(1 - 1.0 / n_trials)
    z2 = sst.norm.ppf(1 - 1.0 / (n_trials * math.e))
    return float(math.sqrt(var_sharpe) * ((1 - EULER_GAMMA) * z1 + EULER_GAMMA * z2))


def deflated_sharpe_ratio(returns, n_trials: int, var_trial_sharpes: float) -> float:
    """DSR = PSR with the benchmark set to the expected maximum Sharpe of all trials attempted."""
    return probabilistic_sharpe_ratio(returns, expected_max_sharpe(n_trials, var_trial_sharpes))


def pbo_cscv(perf: np.ndarray, n_splits: int = 16, metric: Callable[[np.ndarray], np.ndarray] | None = None) -> dict:
    """Probability of Backtest Overfitting. ``perf``: T x N per-period returns of N configurations. Rows are cut
    into ``n_splits`` contiguous blocks; each half/half combination picks the in-sample best configuration and
    records its out-of-sample relative rank. PBO = share of combinations where that rank is at or below median."""
    M = np.asarray(perf, float)
    T, N = M.shape
    if n_splits % 2 or n_splits < 2:
        raise ValueError("n_splits must be even")
    metric = metric or (lambda X: X.mean(0) / np.where(X.std(0, ddof=1) > 0, X.std(0, ddof=1), np.nan))
    blocks = np.array_split(np.arange(T), n_splits)
    logits, is_best, oos_of_best = [], [], []
    for combo in itertools.combinations(range(n_splits), n_splits // 2):
        ins = np.concatenate([blocks[i] for i in combo])
        oos = np.concatenate([blocks[i] for i in range(n_splits) if i not in combo])
        r_is, r_oos = metric(M[ins]), metric(M[oos])
        best = int(np.nanargmax(r_is))
        rank = float(sst.rankdata(np.nan_to_num(r_oos, nan=-np.inf))[best])   # 1..N, higher = better
        w = rank / (N + 1)
        logits.append(math.log(w / (1 - w)))
        is_best.append(float(r_is[best]))
        oos_of_best.append(float(r_oos[best]))
    lam = np.array(logits)
    slope = float(np.polyfit(is_best, oos_of_best, 1)[0]) if len(set(is_best)) > 1 else float("nan")
    return {"pbo": float(np.mean(lam <= 0)), "n_combinations": len(lam), "logits": lam,
            "median_logit": float(np.median(lam)), "is_oos_slope": slope,
            "prob_oos_loss": float(np.mean(np.array(oos_of_best) < 0))}


def newey_west_tstat(x, lags: int | None = None) -> tuple[float, float]:
    """Mean / HAC standard error with Bartlett weights; returns (t, two-sided normal p)."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 3:
        return float("nan"), float("nan")
    lags = lags if lags is not None else int(math.floor(4 * (n / 100) ** (2 / 9)))
    d = x - x.mean()
    var = d @ d / n
    for l in range(1, lags + 1):
        var += 2 * (1 - l / (lags + 1)) * (d[l:] @ d[:-l]) / n
    t = x.mean() / math.sqrt(max(var, 1e-300) / n)
    return float(t), float(2 * (1 - sst.norm.cdf(abs(t))))
