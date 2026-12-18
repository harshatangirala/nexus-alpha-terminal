"""Evidence statistics: can a backtest or a live record be told apart from luck?

Every function states what it assumes and whether this fund's Indian data meets the assumption.

* ``clustered_t``: mean and t-stat with cluster-robust (Liang-Zeger CR1) standard errors. Trades opened on the same
  session share the market's move; the lab replays up to 218 stocks per day, so a per-trade t that treats them as
  independent overstates the evidence (Petersen 2009). Assumes clusters are independent of each other: true enough for
  intraday trades clustered by session; swing trades that overlap several sessions should be clustered by week.
* ``newey_west_t``: t-stat of a mean with Newey-West (1987) HAC errors, Bartlett kernel. For daily P&L series whose
  holding periods overlap (lags = holding period).
* ``psr`` / ``deflated_sharpe``: Probabilistic and Deflated Sharpe ratio (Bailey & Lopez de Prado 2012, 2014). PSR
  corrects the Sharpe ratio for sample length, skewness and kurtosis; DSR also raises the bar to the Sharpe ratio the
  best of N independent trials would show by luck. Assumes the trials' Sharpe ratios are roughly normal around zero
  and the returns are stationary; ``n_trials`` must count every variant ever tried, not only those kept.
* ``pbo_cscv``: probability of backtest overfitting by combinatorially symmetric cross-validation (Bailey, Borwein,
  Lopez de Prado & Zhu 2017). Needs a matrix of returns (time x variants) with the same dates for every variant.
* ``hlz_hurdle``: the t-stat a new strategy must clear given how many were tried: max(3.0, Bonferroni). Harvey, Liu &
  Zhu (2016) argue t > 3.0 for a newly discovered factor.
* ``auc_ci``: Hanley & McNeil (1982) standard error of an AUC. Assumes independent test rows; trades on the same day
  are not, so the interval is optimistic (too narrow) for clustered data.
* ``beta_alpha``: OLS alpha and beta of a daily return series on the market, Newey-West t for alpha. Single-factor
  (CAPM) only: India has no free point-in-time size/value/quality factor returns in this repo.
* ``promotion_boundary`` / ``always_valid_pass``: an always-valid one-sided test for "mean R > 0" that may be checked
  after every trade without inflating false promotions (Robbins' normal mixture; Howard, Ramdas, McAuliffe & Sekhon
  2021). Assumes R is roughly sub-Gaussian with scale ``sd`` (R is clipped to [-3, 5] before testing). The licence
  ladder looks at a record every session; a fixed-n test peeked at that often promotes no-edge agents most of the time.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

_N = NormalDist()
EULER_GAMMA = 0.5772156649015329


def _clean(x) -> np.ndarray:
    a = np.asarray(x, float)
    return a[np.isfinite(a)]


# ------------------------------------------------------------------ t-statistics that respect dependence
def clustered_t(values, clusters) -> dict:
    """Mean of ``values`` and its t-stat with errors clustered on ``clusters`` (any hashable labels, same length).
    CR1 small-sample factor G/(G-1). Returns {mean, t, t_naive, n, groups}."""
    v = np.asarray(values, float)
    labels = list(clusters)                       # tuples stay tuples (np.asarray would turn them into rows)
    if len(labels) != len(v):
        raise ValueError("values and clusters differ in length")
    ok = np.isfinite(v)
    c = [lab for lab, keep in zip(labels, ok) if keep]
    v = v[ok]
    n = len(v)
    if n < 2:
        return {"mean": float(v.mean()) if n else 0.0, "t": 0.0, "t_naive": 0.0, "n": n, "groups": n}
    mean = float(v.mean())
    sd = float(v.std(ddof=1))
    t_naive = mean / sd * math.sqrt(n) if sd > 0 else 0.0
    e = v - mean
    sums: dict = {}
    for ci, ei in zip(c, e):
        sums[ci] = sums.get(ci, 0.0) + ei
    g = len(sums)
    if g < 2:
        return {"mean": mean, "t": 0.0, "t_naive": t_naive, "n": n, "groups": g}
    var = (g / (g - 1)) * sum(s * s for s in sums.values()) / (n * n)
    t = mean / math.sqrt(var) if var > 0 else 0.0
    return {"mean": mean, "t": float(t), "t_naive": float(t_naive), "n": n, "groups": g}


def newey_west_t(x, lags: int) -> dict:
    """Mean and HAC t-stat (Bartlett weights 1 - l/(L+1))."""
    a = _clean(x)
    n = len(a)
    if n < 3:
        return {"mean": float(a.mean()) if n else 0.0, "t": 0.0, "n": n, "lags": lags}
    mean = float(a.mean())
    e = a - mean
    lags = max(0, min(int(lags), n - 1))
    s = float(e @ e) / n
    for lag in range(1, lags + 1):
        s += 2 * (1 - lag / (lags + 1)) * float(e[lag:] @ e[:-lag]) / n
    se = math.sqrt(max(s, 0.0) / n)
    return {"mean": mean, "t": mean / se if se > 0 else 0.0, "n": n, "lags": lags}


# ------------------------------------------------------------------ Sharpe-ratio evidence
def moments(x) -> tuple[float, float, float, int]:
    """(Sharpe ratio per period, skewness, kurtosis (normal = 3), n)."""
    a = _clean(x)
    n = len(a)
    if n < 3:
        return 0.0, 0.0, 3.0, n
    m, sd = float(a.mean()), float(a.std(ddof=1))
    if sd <= 0:
        return 0.0, 0.0, 3.0, n
    z = (a - m) / a.std(ddof=0)
    return m / sd, float((z ** 3).mean()), float((z ** 4).mean()), n


def psr(sr: float, n: int, skew: float, kurt: float, sr_ref: float = 0.0) -> float:
    """P(true per-period Sharpe > sr_ref) given the observed one (Bailey & Lopez de Prado 2012, eq. 7)."""
    if n < 3:
        return 0.5
    den = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if den <= 0:
        return 0.5
    return _N.cdf((sr - sr_ref) * math.sqrt(n - 1) / math.sqrt(den))


def expected_max_sr(n_trials: int, var_sr: float) -> float:
    """Expected maximum of n_trials Sharpe ratios that are N(0, var_sr) by luck (False Strategy Theorem)."""
    if n_trials <= 1 or var_sr <= 0:
        return 0.0
    a = _N.inv_cdf(1 - 1 / n_trials)
    b = _N.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(var_sr) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)


def deflated_sharpe(returns, n_trials: int, var_sr: float | None = None) -> dict:
    """DSR = PSR against the luck benchmark E[max SR of n_trials]. ``var_sr`` = variance of the trials' per-period
    Sharpe ratios; when unknown it defaults to 1/(n-1), the sampling variance of a zero-mean Sharpe ratio."""
    sr, sk, ku, n = moments(returns)
    if var_sr is None:
        var_sr = 1.0 / max(n - 1, 1)
    sr0 = expected_max_sr(n_trials, var_sr)
    return {"sr": sr, "skew": sk, "kurt": ku, "n": n, "n_trials": int(n_trials), "sr0": sr0,
            "psr": psr(sr, n, sk, ku, 0.0), "dsr": psr(sr, n, sk, ku, sr0)}


def pbo_cscv(M, s: int = 16, max_combos: int = 5000, seed: int = 0) -> dict | None:
    """Probability of backtest overfitting. ``M``: T x N returns (rows = periods, columns = variants). Splits rows into
    ``s`` blocks; for each half/half combination picks the best in-sample variant by Sharpe ratio and records its
    out-of-sample rank. PBO = share of combinations where that pick ranks below the out-of-sample median."""
    from itertools import combinations

    X = np.asarray(M, float)
    if X.ndim != 2 or X.shape[1] < 2 or X.shape[0] < 2 * s:
        return None
    X = np.where(np.isfinite(X), X, 0.0)
    t, n = X.shape
    s -= s % 2
    blocks = np.array_split(np.arange(t), s)
    combos = list(combinations(range(s), s // 2))
    rng = np.random.default_rng(seed)
    if len(combos) > max_combos:
        combos = [combos[i] for i in rng.choice(len(combos), max_combos, replace=False)]

    def sharpe(rows: np.ndarray) -> np.ndarray:
        a = X[rows]
        sd = a.std(axis=0, ddof=1)
        return np.where(sd > 0, a.mean(axis=0) / np.where(sd > 0, sd, 1.0), 0.0)

    logits, degr = [], []
    for c in combos:
        ins = np.concatenate([blocks[i] for i in c])
        oos = np.concatenate([blocks[i] for i in range(s) if i not in c])
        si, so = sharpe(ins), sharpe(oos)
        best = int(np.argmax(si))
        rank = (np.argsort(np.argsort(so))[best] + 1) / (n + 1)          # relative OOS rank in (0, 1)
        logits.append(math.log(rank / (1 - rank)))
        degr.append((float(si[best]), float(so[best])))
    lg = np.asarray(logits)
    return {"pbo": float((lg <= 0).mean()), "combos": len(combos), "variants": int(n), "periods": int(t),
            "median_logit": float(np.median(lg)), "is_vs_oos_sr": degr[:200]}


def hlz_hurdle(n_trials: int, alpha: float = 0.05) -> float:
    """t-stat hurdle: the larger of Harvey-Liu-Zhu's 3.0 and the two-sided Bonferroni bound for n_trials."""
    bonf = _N.inv_cdf(1 - alpha / (2 * max(1, int(n_trials))))
    return max(3.0, bonf)


# ------------------------------------------------------------------ classifiers and alpha
def auc_ci(auc: float, n_pos: int, n_neg: int, level: float = 0.95) -> dict | None:
    """Hanley-McNeil (1982) standard error and a normal confidence interval for an AUC; z-test against 0.5."""
    if not (0 < auc < 1) or n_pos < 1 or n_neg < 1:
        return None
    q1, q2 = auc / (2 - auc), 2 * auc * auc / (1 + auc)
    var = (auc * (1 - auc) + (n_pos - 1) * (q1 - auc * auc) + (n_neg - 1) * (q2 - auc * auc)) / (n_pos * n_neg)
    se = math.sqrt(max(var, 0.0))
    z = _N.inv_cdf(0.5 + level / 2)
    return {"auc": auc, "se": se, "lo": auc - z * se, "hi": auc + z * se, "z_vs_half": (auc - 0.5) / se if se > 0 else 0.0,
            "n_pos": int(n_pos), "n_neg": int(n_neg)}


def beta_alpha(y, m, lags: int = 5) -> dict | None:
    """OLS y = alpha + beta * m + e on aligned per-period returns; alpha's t uses Newey-West errors."""
    a, b = np.asarray(y, float), np.asarray(m, float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if len(a) < 20 or float(np.var(b)) <= 0:
        return None
    beta = float(np.cov(a, b, ddof=1)[0, 1] / np.var(b, ddof=1))
    resid = a - beta * b
    nw = newey_west_t(resid, lags)
    return {"alpha": nw["mean"], "alpha_t": nw["t"], "beta": beta, "n": int(len(a)),
            "r2": float(np.corrcoef(a, b)[0, 1] ** 2) if np.std(a) > 0 else 0.0}


# ------------------------------------------------------------------ always-valid promotion test
def promotion_boundary(n: float, alpha: float, sd: float, rho: float = 30.0) -> float:
    """Sum of R a record of n trades must exceed for an always-valid test of mean > 0 at level alpha (normal-mixture
    boundary sd * sqrt((n + rho) * log((n + rho) / (rho * alpha^2))), crossing probability <= alpha under the null at
    any stopping time). ``rho`` tunes where the boundary is tightest (about n = rho)."""
    if n <= 0:
        return math.inf
    return sd * math.sqrt((n + rho) * math.log((n + rho) / (rho * alpha * alpha)))


SD_FLOOR = 0.75          # R is noisy: never trust a record whose own spread looks tighter than this
R_CLIP = (-3.0, 5.0)


def always_valid_pass(rs, alpha: float, min_mean: float = 0.0, rho: float = 30.0, clip: tuple | None = R_CLIP) -> dict:
    """Does the record clear the always-valid boundary (and a minimum mean)? Safe to call after every trade.
    ``clip=None`` for values that are already clipped sums (session_record)."""
    a = _clean(rs) if clip is None else np.clip(_clean(rs), *clip)
    n = len(a)
    if n < 2:
        return {"pass": False, "n": n, "sum": float(a.sum()) if n else 0.0, "need": math.inf, "mean": 0.0, "sd": SD_FLOOR}
    sd = max(float(a.std(ddof=1)), SD_FLOOR)
    need = promotion_boundary(n, alpha, sd, rho)
    tot = float(a.sum())
    return {"pass": bool(tot > need and tot / n >= min_mean), "n": n, "sum": tot, "need": need, "mean": tot / n, "sd": sd}


# ------------------------------------------------------------------ the losing side: drift and decay (kill rules)
def always_valid_fail(rs, alpha: float, rho: float = 30.0, clip: tuple | None = R_CLIP) -> dict:
    """Mirror of always_valid_pass for the losing side: has the record shown, at level alpha and at any stopping time,
    that its mean R is below zero? The kill rule for licensed agents (alpha decay / retirement)."""
    a = _clean(rs) if clip is None else np.clip(_clean(rs), *clip)
    n = len(a)
    if n < 2:
        return {"fail": False, "n": n, "sum": float(a.sum()) if n else 0.0, "need": -math.inf, "mean": 0.0, "sd": SD_FLOOR}
    sd = max(float(a.std(ddof=1)), SD_FLOOR)
    need = -promotion_boundary(n, alpha, sd, rho)
    tot = float(a.sum())
    return {"fail": bool(tot < need), "n": n, "sum": tot, "need": need, "mean": tot / n, "sd": sd}


def cusum_down(rs, mu0: float, k: float = 0.5, h: float = 5.0, sd: float | None = None) -> dict:
    """Page's (1954) one-sided CUSUM for a fall in the mean from mu0: S_t = max(0, S_{t-1} + (mu0 - k*sd) - x_t).
    Alarm when S_t > h*sd (k 0.5, h 5: about 900 in-control trades per false alarm, about 10 after a one-sd fall).
    An early-warning display, not a kill rule: its false-alarm rate is per run length, not
    controlled at a fixed level like always_valid_fail."""
    a = np.clip(_clean(rs), *R_CLIP)
    if len(a) < 2:
        return {"s": 0.0, "alarm": False, "alarm_at": None, "n": len(a), "limit": None}
    s_d = max(float(sd) if sd else float(a.std(ddof=1)), SD_FLOOR)
    s, alarm_at, path = 0.0, None, []
    for i, x in enumerate(a):
        s = max(0.0, s + (mu0 - k * s_d) - float(x))
        path.append(s)
        if alarm_at is None and s > h * s_d:
            alarm_at = i
    return {"s": s, "alarm": s > h * s_d, "alarm_at": alarm_at, "n": len(a), "limit": h * s_d, "path": path[-200:]}


def session_sums(rs, sessions) -> list[float]:
    """Sum R by session (in first-seen order): trades on the same day are one bet on that day."""
    out: dict = {}
    for r, s in zip(rs, sessions):
        if r is not None and math.isfinite(r):
            out[s] = out.get(s, 0.0) + float(r)
    return list(out.values())


def session_record(rs, sessions) -> list[float]:
    """Per-session sums of per-trade R clipped to R_CLIP (one outlier trade cannot carry a session). Trades on the
    same day share that day's market move, so the session, not the trade, is the independent unit."""
    if sessions is None or len(sessions) != len(rs):
        raise ValueError("one session label per trade")
    a = [None if r is None or not math.isfinite(r) else float(np.clip(r, *R_CLIP)) for r in rs]
    return session_sums(a, sessions)


def record_pass(rs, sessions, alpha: float, min_mean: float = 0.0, rho: float = 30.0) -> dict:
    """Promotion test: the per-trade always-valid bar AND, when sessions are given, the same bar on session sums
    (clustered trades cannot pass on a count that overstates their independence). Mean is per trade."""
    t = always_valid_pass(rs, alpha, min_mean=min_mean, rho=rho)
    if sessions is None:
        return {**t, "sessions": None}
    s = always_valid_pass(session_record(rs, sessions), alpha, min_mean=-math.inf, rho=rho, clip=None)
    return {**t, "pass": bool(t["pass"] and s["pass"]), "sessions": s["n"], "need_s": s["need"], "sum_s": s["sum"],
            "sd_s": s["sd"]}


def record_fail(rs, sessions, alpha: float, rho: float = 30.0) -> dict:
    """Kill test on session sums when sessions are given (the honest unit), else per trade."""
    if sessions is None:
        return {**always_valid_fail(rs, alpha, rho=rho), "sessions": None}
    s = always_valid_fail(session_record(rs, sessions), alpha, rho=rho, clip=None)
    return {**s, "sessions": s["n"], "trades": len(rs)}
