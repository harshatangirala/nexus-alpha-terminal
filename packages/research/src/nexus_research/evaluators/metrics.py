"""Forecast and trading metrics with explicit conventions."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats as sst


# --------------------------------------------------------------------------- classification / probabilities
def auc(y, score) -> float:
    """ROC-AUC by the Mann-Whitney statistic (ties get average ranks)."""
    y = np.asarray(y).astype(bool)
    s = np.asarray(score, float)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos == 0 or nneg == 0:
        return float("nan")
    r = sst.rankdata(s)
    return float((r[y].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def brier(y, p) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(np.mean((p - y) ** 2))


def brier_skill(y, p, reference_rate: float) -> float:
    """1 - Brier(model) / Brier(constant reference). The reference rate must come from training data."""
    ref = brier(y, np.full(len(np.asarray(y)), reference_rate))
    return float(1 - brier(y, p) / ref) if ref > 0 else float("nan")


def log_loss_multiclass(y_idx, probs, eps: float = 1e-12) -> float:
    P = np.clip(np.asarray(probs, float), eps, 1)
    P = P / P.sum(1, keepdims=True)
    y = np.asarray(y_idx, int)
    return float(-np.mean(np.log(P[np.arange(len(y)), y])))


def ece(y, p, n_bins: int = 10) -> float:
    """Expected calibration error for binary probabilities (equal-width bins)."""
    y, p = np.asarray(y, float), np.asarray(p, float)
    bins = np.minimum((p * n_bins).astype(int), n_bins - 1)
    total = 0.0
    for b in range(n_bins):
        m = bins == b
        if m.any():
            total += m.mean() * abs(p[m].mean() - y[m].mean())
    return float(total)


def macro_f1(y, yhat, labels) -> float:
    y, yhat = np.asarray(y), np.asarray(yhat)
    f1s = []
    for c in labels:
        tp = np.sum((yhat == c) & (y == c))
        fp = np.sum((yhat == c) & (y != c))
        fn = np.sum((yhat != c) & (y == c))
        f1s.append(0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn))
    return float(np.mean(f1s))


def shuffled_null_macro_f1(y, yhat, groups, labels, n_perm: int = 200, seed: int = 0) -> tuple[float, float]:
    """Mean and SD of macro-F1 when labels are permuted within groups (e.g. calendar months). Keeps each
    model's own class shares: skill = macro_f1 - null mean (the v3 convention)."""
    y, yhat, groups = np.asarray(y), np.asarray(yhat), np.asarray(groups)
    rng = np.random.default_rng(seed)
    idx_by_g = [np.where(groups == g)[0] for g in np.unique(groups)]
    vals = np.empty(n_perm)
    for k in range(n_perm):
        yp = y.copy()
        for ix in idx_by_g:
            yp[ix] = y[rng.permutation(ix)]
        vals[k] = macro_f1(yp, yhat, labels)
    return float(vals.mean()), float(vals.std(ddof=1))


# --------------------------------------------------------------------------- regression / volatility
def r2(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    sst_ = np.sum((y - y.mean()) ** 2)
    return float(1 - np.sum((y - yhat) ** 2) / sst_) if sst_ > 0 else float("nan")


def qlike(realised_var, forecast_var) -> float:
    """QLIKE loss on variances (Patton 2011): mean(s/h - log(s/h) - 1); 0 is perfect."""
    s, h = np.asarray(realised_var, float), np.asarray(forecast_var, float)
    q = s / h
    return float(np.mean(q - np.log(q) - 1))


def qlike_rows(realised_var, forecast_var) -> np.ndarray:
    s, h = np.asarray(realised_var, float), np.asarray(forecast_var, float)
    q = s / h
    return q - np.log(q) - 1


# --------------------------------------------------------------------------- cross-sectional signals
def cross_sectional_ic(df: pd.DataFrame, date_col: str, score_col: str, target_col: str, method: str = "spearman",
                       min_names: int = 5) -> pd.Series:
    """Per-date information coefficient between a score and the realised target across instruments."""
    def one(g: pd.DataFrame) -> float:
        g = g[[score_col, target_col]].dropna()
        if len(g) < min_names or g[score_col].nunique() < 2 or g[target_col].nunique() < 2:
            return np.nan
        if method == "spearman":
            return float(sst.spearmanr(g[score_col], g[target_col]).statistic)
        return float(np.corrcoef(g[score_col], g[target_col])[0, 1])
    return df.groupby(date_col, sort=True)[[score_col, target_col]].apply(one).dropna()


# --------------------------------------------------------------------------- portfolio returns
def annualised_return(returns, periods_per_year: float) -> float:
    r = np.asarray(returns, float)
    growth = np.prod(1 + r)
    return float(growth ** (periods_per_year / len(r)) - 1) if len(r) and growth > 0 else float("nan")


def sortino(returns, periods_per_year: float, target: float = 0.0) -> float:
    r = np.asarray(returns, float) - target
    dd = math.sqrt(np.mean(np.minimum(r, 0) ** 2))
    return float(r.mean() / dd * math.sqrt(periods_per_year)) if dd > 0 else float("nan")


def max_drawdown(returns) -> float:
    eq = np.cumprod(1 + np.asarray(returns, float))
    peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    return float(np.min(eq / peak - 1)) if len(eq) else 0.0


def expected_shortfall(returns, alpha: float = 0.05) -> float:
    r = np.sort(np.asarray(returns, float))
    k = max(1, int(math.floor(alpha * len(r))))
    return float(r[:k].mean())


def turnover(weights: pd.DataFrame) -> pd.Series:
    """One-way turnover per rebalance: 0.5 * sum |w_t - w_{t-1}| (first row counts the initial build)."""
    w = weights.fillna(0.0)
    d = w.diff()
    if len(w):
        d.iloc[0] = w.iloc[0]                       # initial build from cash
    return 0.5 * d.abs().sum(axis=1)
