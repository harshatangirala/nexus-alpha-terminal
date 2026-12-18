"""Meta-labeling model: P(a proposed trade ends with a positive net P&L | agent family, side, market, stock state).

Lopez de Prado's meta-labeling: the primary agent decides direction; a second model learns when to trust it. Here it is
an L2-regularised logistic regression (Newton / IRLS in numpy: no extra dependencies, coefficients readable in the UI),
trained on the backtest lab's trades plus the fund's closed paper trades. It is used only if, on the most recent 30% of
trades held out in time order, it beats the base rate (lower Brier score and AUC >= 0.53). Otherwise it reports that it
has no skill and the CIO ignores it. Heavier models (LightGBM, temporal CNN) run on Colab (notebooks/MASTER_AI_Colab.py).
"""
from __future__ import annotations

import math

import numpy as np

FAMILIES = ("momentum", "mean_reversion", "breakout", "trend", "defensive", "rotation", "volatility", "carry", "stat_arb", "ml")
FEATURES = ("bias", "side", *[f"fam_{f}" for f in FAMILIES], "mkt_up", "vix", "nifty_r20", "atr_pct", "r20d", "rsi_d", "p_raw", "log_b")


def _num(x, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def vectorize(family: str, side: int, f: dict, p_raw: float | None, b: float | None) -> np.ndarray:
    x = [1.0, float(side)]
    x += [1.0 if family == fam else 0.0 for fam in FAMILIES]
    vix = f.get("vix")
    x += [_num(f.get("mkt_up"), 0.5), (_num(vix, 15.0) / 15.0 - 1.0), _num(f.get("nifty_r20")) / 5.0,
          (_num(f.get("atr_pct"), 2.0) / 2.0 - 1.0), _num(f.get("r20d")) / 10.0, (_num(f.get("rsi_d"), 50.0) - 50.0) / 20.0,
          (_num(p_raw, 0.5) - 0.5) * 4.0, math.log(max(_num(b, 1.0), 0.05))]
    return np.asarray(x, float)


def fit_logistic(X: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 50) -> np.ndarray:
    """Newton-Raphson for L2-penalised logistic regression (bias not penalised)."""
    n, k = X.shape
    w = np.zeros(k)
    reg = np.full(k, l2)
    reg[0] = 0.0
    for _ in range(iters):
        z = np.clip(X @ w, -30, 30)
        p = 1.0 / (1.0 + np.exp(-z))
        g = X.T @ (p - y) + reg * w
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(reg) + 1e-9 * np.eye(k)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(X @ w, -30, 30)))


def auc(y: np.ndarray, s: np.ndarray) -> float | None:
    """Area under the ROC curve via the rank-sum (Mann-Whitney) statistic, ties averaged."""
    pos, neg = int(y.sum()), int(len(y) - y.sum())
    if pos == 0 or neg == 0:
        return None
    order = np.argsort(s, kind="mergesort")
    ranks = np.empty(len(s))
    ss = s[order]
    i = 0
    while i < len(ss):
        j = i
        while j + 1 < len(ss) and ss[j + 1] == ss[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return float((ranks[y == 1].sum() - pos * (pos + 1) / 2) / (pos * neg))


def brier(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((p - y) ** 2))


def reliability(y: np.ndarray, p: np.ndarray, bins: int = 8) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for i in range(bins):
        m = (p >= edges[i]) & (p < edges[i + 1] if i < bins - 1 else p <= edges[i + 1])
        if m.sum():
            out.append({"lo": float(edges[i]), "hi": float(edges[i + 1]), "n": int(m.sum()), "pred": float(p[m].mean()),
                        "real": float(y[m].mean())})
    return out


def train(rows: list[dict], min_n: int = 200) -> dict:
    """rows: {t (time), family, side, features, p_raw, b, win} in any order. Returns the model card."""
    rows = sorted((r for r in rows if r.get("t") is not None), key=lambda r: r["t"])
    n = len(rows)
    card = {"n": n, "features": list(FEATURES), "enabled": False, "reason": None}
    if n < min_n:
        card["reason"] = f"needs at least {min_n} labelled trades (has {n})"
        return card
    X = np.vstack([vectorize(r["family"], r["side"], r.get("features") or {}, r.get("p_raw"), r.get("b")) for r in rows])
    y = np.asarray([1.0 if r["win"] else 0.0 for r in rows])
    cut = int(n * 0.7)
    w = fit_logistic(X[:cut], y[:cut])
    p_te = predict(w, X[cut:])
    y_te = y[cut:]
    base = float(y[:cut].mean())
    b_model, b_base = brier(y_te, p_te), brier(y_te, np.full(len(y_te), base))
    a = auc(y_te, p_te)
    card.update({"train_n": cut, "test_n": n - cut, "base_rate": base, "test_rate": float(y_te.mean()),
                 "brier": b_model, "brier_base": b_base, "auc": a, "reliability": reliability(y_te, p_te)})
    ok = a is not None and a >= 0.53 and b_model < b_base * 0.99
    w_all = fit_logistic(X, y)
    card["coef"] = {f: round(float(c), 4) for f, c in zip(FEATURES, w_all)}
    card["w"] = [float(c) for c in w_all]
    card["enabled"] = bool(ok)
    card["reason"] = ("beats the base rate out of sample" if ok else
                      f"no skill out of sample (AUC {a if a is None else round(a, 3)}, Brier {b_model:.4f} vs base {b_base:.4f})")
    return card


def score(card: dict | None, family: str, side: int, features: dict, p_raw: float | None, b: float | None) -> float | None:
    if not card or not card.get("enabled") or not card.get("w"):
        return None
    w = np.asarray(card["w"], float)
    x = vectorize(family, side, features, p_raw, b)
    if len(w) != len(x):
        return None
    return float(predict(w, x[None, :])[0])
