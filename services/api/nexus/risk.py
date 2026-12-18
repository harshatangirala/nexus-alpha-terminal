"""Portfolio risk on daily data: historical and parametric VaR / ES, contributions, beta, drawdown, stresses.

Assumptions (also returned with every result): current position values held constant over the window,
simple daily returns on dates where every instrument has a close, 1-day horizon, parametric VaR assumes
zero-mean normal P&L. Stress scenarios are hypothetical shocks, not forecasts.
"""
from __future__ import annotations

import math

import numpy as np

Z = {95: 1.6448536269514722, 99: 2.3263478740408408}


def align(series: dict[str, tuple[list[str], list[float]]]) -> tuple[list[str], np.ndarray, list[str]]:
    """Inner-join closes on common dates -> (dates, matrix T x N, keys)."""
    keys = [k for k, (d, _c) in series.items() if d]
    if not keys:
        return [], np.empty((0, 0)), []
    common = set(series[keys[0]][0])
    for k in keys[1:]:
        common &= set(series[k][0])
    dates = sorted(common)
    idx = {k: dict(zip(*series[k])) for k in keys}
    return dates, np.array([[idx[k][d] for k in keys] for d in dates], dtype=float), keys


def var_es(pnl: np.ndarray, level: int) -> tuple[float, float]:
    """Historical VaR and expected shortfall as positive losses."""
    q = np.percentile(pnl, 100 - level)
    tail = pnl[pnl <= q]
    return float(-q), float(-tail.mean()) if tail.size else float(-q)


def portfolio_risk(values: dict[str, float], closes: dict[str, tuple[list[str], list[float]]],
                   bench: tuple[list[str], list[float]] | None = None, meta: dict[str, dict] | None = None) -> dict:
    meta = meta or {}
    dates, px, keys = align({k: closes[k] for k in values if k in closes})
    if len(dates) < 30:
        return {"available": False, "note": "Need at least 30 common daily closes for every position"}
    v = np.array([values[k] for k in keys])
    total = float(v.sum())
    r = px[1:] / px[:-1] - 1                                   # simple daily returns, T-1 x N
    pnl = r @ v
    out: dict = {"available": True, "days": int(len(pnl)), "from": dates[1], "to": dates[-1], "value": total}
    for lvl in (95, 99):
        h_var, h_es = var_es(pnl, lvl)
        out[f"hist_var_{lvl}"], out[f"hist_es_{lvl}"] = h_var, h_es
    cov = np.cov(r, rowvar=False, ddof=1) if len(keys) > 1 else np.array([[np.var(r[:, 0], ddof=1)]])
    sigma = float(math.sqrt(max(v @ cov @ v, 0.0)))
    out["sigma_1d"] = sigma
    for lvl in (95, 99):
        out[f"param_var_{lvl}"] = Z[lvl] * sigma
    contrib = (v * (cov @ v)) / sigma if sigma else np.zeros(len(keys))
    out["contributions"] = [{"key": k, "value": float(v[i]), "weight": float(v[i] / total) if total else None,
                             "vol_ann": float(np.std(r[:, i], ddof=1) * math.sqrt(252)),
                             "risk_share": float(contrib[i] / sigma) if sigma else None, **meta.get(k, {})}
                            for i, k in enumerate(keys)]
    path = np.concatenate([[total], total + np.cumsum(pnl)])
    peak = np.maximum.accumulate(path)
    out["max_drawdown_pct"] = float(((path - peak) / peak).min() * 100)
    out["worst_day"] = {"date": dates[1 + int(np.argmin(pnl))], "pnl": float(pnl.min())}
    betas = {}
    if bench and bench[0]:
        bmap = dict(zip(*bench))
        common = [i for i, d in enumerate(dates[1:], start=1) if d in bmap and dates[i - 1] in bmap]
        if len(common) >= 30:
            rb = np.array([bmap[dates[i]] / bmap[dates[i - 1]] - 1 for i in common])
            rp = pnl[[i - 1 for i in common]] / total
            out["beta"] = float(np.cov(rp, rb, ddof=1)[0, 1] / np.var(rb, ddof=1))
            for j, k in enumerate(keys):
                betas[k] = float(np.cov(r[[i - 1 for i in common], j], rb, ddof=1)[0, 1] / np.var(rb, ddof=1))
    scenarios = [{"name": "Equities -10% (beta-scaled)", "pnl": float(sum(-0.10 * betas.get(k, 1.0) * v[i] for i, k in enumerate(keys)))},
                 {"name": "INR -5% vs USD (USD assets gain in INR)",
                  "pnl": float(sum(0.05 * v[i] for i, k in enumerate(keys) if meta.get(k, {}).get("currency") == "USD"))},
                 {"name": "Worst historical day repeated", "pnl": float(pnl.min())}]
    sectors: dict[str, float] = {}
    for i, k in enumerate(keys):
        s = meta.get(k, {}).get("sector") or "Other"
        sectors[s] = sectors.get(s, 0.0) + float(v[i])
    if sectors:
        top = max(sectors, key=sectors.get)
        scenarios.append({"name": f"Largest sector ({top}) -15%", "pnl": -0.15 * sectors[top]})
    out["scenarios"] = scenarios
    out["assumptions"] = ("1-day horizon; current values held constant; simple returns on common dates; "
                          "parametric VaR = z x sigma (zero-mean normal); stresses are hypothetical, not forecasts")
    return out
