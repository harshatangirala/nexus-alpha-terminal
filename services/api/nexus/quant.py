"""Quant Research Lab: correlation, PCA, betas and pairwise cointegration with false-discovery control.

* Log returns on dates common to all series.
* PCA on the correlation matrix (standardised returns); loadings sign-normalised so the largest is positive.
* Engle-Granger cointegration (statsmodels ``coint``) on log prices for every pair; p-values adjusted with
  Benjamini-Hochberg (statsmodels ``multipletests``) because many pairs are tested at once.
  Hedge ratio by OLS of log p1 on log p2; half-life from an AR(1) fit of the spread.
Descriptive statistics only: cointegration in-sample does not imply a tradable relationship.
"""
from __future__ import annotations

import math
from itertools import combinations

import numpy as np

from .risk import align

MAX_SERIES = 12


def quant_report(closes: dict[str, tuple[list[str], list[float]]], labels: dict[str, str], bench: str | None = None,
                 alpha: float = 0.05) -> dict:
    from statsmodels.stats.multitest import multipletests
    from statsmodels.tsa.stattools import coint

    dates, px_all, all_keys = align(closes)
    sel = [i for i, k in enumerate(all_keys) if k != bench]          # the benchmark only feeds betas
    keys = [all_keys[i] for i in sel]
    if len(keys) < 2 or len(dates) < 60:
        return {"available": False, "note": "Need at least two instruments with 60 common daily closes"}
    lp_all = np.log(px_all)
    lp = lp_all[:, sel]
    r = np.diff(lp, axis=0)
    corr = np.corrcoef(r, rowvar=False)
    w, vecs = np.linalg.eigh(corr)
    order = np.argsort(w)[::-1]
    w, vecs = w[order], vecs[:, order]
    pcs = []
    for i in range(min(3, len(keys))):
        vec = vecs[:, i] * (1 if vecs[np.argmax(np.abs(vecs[:, i])), i] > 0 else -1)
        pcs.append({"pc": i + 1, "explained": float(w[i] / w.sum()), "loadings": {labels[k]: round(float(x), 4) for k, x in zip(keys, vec)}})
    out: dict = {"available": True, "from": dates[0], "to": dates[-1], "days": len(dates),
                 "symbols": [labels[k] for k in keys], "corr": np.round(corr, 4).tolist(), "pca": pcs,
                 "vol_ann": {labels[k]: float(np.std(r[:, i], ddof=1) * math.sqrt(252)) for i, k in enumerate(keys)}}
    if bench and bench in all_keys:
        rb = np.diff(lp_all[:, all_keys.index(bench)])
        vb = np.var(rb, ddof=1)
        out["betas"] = {labels[k]: float(np.cov(r[:, i], rb, ddof=1)[0, 1] / vb) for i, k in enumerate(keys)}
        out["benchmark"] = labels[bench]
    pairs = []
    for i, j in combinations(range(len(keys)), 2):
        stat, p, _crit = coint(lp[:, i], lp[:, j])
        X = np.column_stack([np.ones(len(dates)), lp[:, j]])
        beta = np.linalg.lstsq(X, lp[:, i], rcond=None)[0]
        spread = lp[:, i] - X @ beta
        ds, lag = np.diff(spread), spread[:-1] - spread[:-1].mean()
        b_ar = float(np.dot(lag, ds) / np.dot(lag, lag)) if np.dot(lag, lag) else 0.0
        half = float(-math.log(2) / math.log(1 + b_ar)) if -1 < b_ar < 0 else None
        pairs.append({"a": labels[keys[i]], "b": labels[keys[j]], "stat": float(stat), "p": float(p),
                      "hedge_ratio": float(beta[1]), "half_life_days": half, "corr": float(corr[i, j])})
    if pairs:
        reject, p_adj, _s, _b = multipletests([x["p"] for x in pairs], alpha=alpha, method="fdr_bh")
        for x, rj, pa in zip(pairs, reject, p_adj):
            x["p_adj"], x["significant"] = float(pa), bool(rj)
    out["pairs"] = sorted(pairs, key=lambda x: x["p"])
    out["method"] = (f"Engle-Granger on log prices, Benjamini-Hochberg FDR at {alpha:.0%} across {len(pairs)} pairs; "
                     "in-sample, descriptive only")
    return out
