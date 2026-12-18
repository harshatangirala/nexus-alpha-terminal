"""Backtesting Studio: long/flat rule strategies on daily bars.

No look-ahead by construction: the signal uses data up to the close of day t and the trade fills at the
open of day t+1 (``tests/test_backtest.py`` changes future prices and checks the past does not move).
Costs: commission + slippage in basis points of traded notional, charged on every change of exposure.
Walk-forward: choose parameters on a rolling training window by in-sample Sharpe, apply them to the next
test window, and stitch only the out-of-sample returns. Survivorship and data-adjustment caveats are
returned with every result. Simulated data (DEMO) must never be read as research evidence.
"""
from __future__ import annotations

import math
from itertools import product

import numpy as np

from .indicators import rsi, sma

STRATEGIES = {
    "sma_cross": {"fast": 20, "slow": 100},
    "rsi_reversion": {"n": 14, "low": 30, "high": 55},
    "breakout": {"n": 55, "exit_n": 20},
    "buy_hold": {},
}
GRIDS = {"sma_cross": {"fast": [10, 20, 50], "slow": [100, 150, 200]},
         "rsi_reversion": {"n": [7, 14], "low": [25, 30, 35], "high": [50, 60]},
         "breakout": {"n": [20, 55, 100], "exit_n": [10, 20]}, "buy_hold": {}}


def signals(strategy: str, o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray, p: dict) -> np.ndarray:
    """Target exposure (0 or 1) decided at each close, using data up to that close only."""
    n = len(c)
    s = np.zeros(n)
    if strategy == "buy_hold":
        return np.ones(n)
    if strategy == "sma_cross":
        f, sl = sma(list(c), int(p["fast"])), sma(list(c), int(p["slow"]))
        return np.array([1.0 if a is not None and b is not None and a > b else 0.0 for a, b in zip(f, sl)])
    if strategy == "rsi_reversion":
        rv, state = rsi(list(c), int(p["n"])), 0.0
        for i, x in enumerate(rv):
            if x is not None:
                state = 1.0 if x < p["low"] else 0.0 if x > p["high"] else state
            s[i] = state
        return s
    if strategy == "breakout":
        en, ex, state = int(p["n"]), int(p["exit_n"]), 0.0
        for i in range(n):
            if i >= en and c[i] > h[i - en:i].max():
                state = 1.0
            elif i >= ex and c[i] < lo[i - ex:i].min():
                state = 0.0
            s[i] = state
        return s
    raise ValueError(f"unknown strategy {strategy!r}")


def simulate(o: np.ndarray, c: np.ndarray, target: np.ndarray, cost_bps: float) -> tuple[np.ndarray, np.ndarray]:
    """Daily strategy returns and held exposure. Exposure during day t = target decided at close t-1."""
    held = np.concatenate([[0.0], target[:-1]])
    prev = np.concatenate([[0.0], held[:-1]])
    gap = np.concatenate([[0.0], o[1:] / c[:-1] - 1])
    intraday = c / o - 1
    r = (1 + prev * gap) * (1 + held * intraday) - 1    # overnight on the old exposure, then the day on the new one
    r[0] = 0.0
    r -= np.abs(held - prev) * cost_bps / 1e4
    return r, held


def metrics(r: np.ndarray, held: np.ndarray) -> dict:
    n = len(r)
    eq = np.cumprod(1 + r)
    years = n / 252
    sd = float(np.std(r, ddof=1)) if n > 1 else 0.0
    down = r[r < 0]
    dsd = float(np.sqrt(np.mean(down ** 2))) if down.size else 0.0
    peak = np.maximum.accumulate(eq)
    mdd = float(((eq - peak) / peak).min()) if n else 0.0
    cagr = float(eq[-1] ** (1 / years) - 1) if n and eq[-1] > 0 and years > 0 else None
    return {"total_return": float(eq[-1] - 1) if n else 0.0, "cagr": cagr, "vol": sd * math.sqrt(252),
            "sharpe": float(np.mean(r) / sd * math.sqrt(252)) if sd else None,
            "sortino": float(np.mean(r) / dsd * math.sqrt(252)) if dsd else None, "max_drawdown": mdd,
            "calmar": (cagr / abs(mdd)) if cagr is not None and mdd else None, "exposure": float(np.mean(held)) if n else 0.0,
            "turnover_per_year": float(np.abs(np.diff(held)).sum() / years) if years else 0.0}


def trades(dates: list[str], o: np.ndarray, c: np.ndarray, held: np.ndarray, cost_bps: float) -> list[dict]:
    out, entry = [], None
    for i in range(1, len(held)):
        if held[i] > held[i - 1]:
            entry = i
        elif held[i] < held[i - 1] and entry is not None:
            out.append({"entry": dates[entry], "exit": dates[i], "entry_px": float(o[entry]), "exit_px": float(o[i]),
                        "return": float(o[i] / o[entry] * (1 - cost_bps / 1e4) ** 2 - 1), "days": i - entry})
            entry = None
    if entry is not None:
        out.append({"entry": dates[entry], "exit": None, "entry_px": float(o[entry]), "exit_px": float(c[-1]),
                    "return": float(c[-1] / o[entry] * (1 - cost_bps / 1e4) - 1), "days": len(held) - entry, "open": True})
    return out


def run(dates: list[str], o, h, lo, c, strategy: str, params: dict | None = None, cost_bps: float = 10.0,
        slippage_bps: float = 5.0, walk_forward: bool = False, train: int = 252, test: int = 63) -> dict:
    o, h, lo, c = (np.asarray(x, dtype=float) for x in (o, h, lo, c))
    p = {**STRATEGIES[strategy], **(params or {})}
    tc = cost_bps + slippage_bps
    r, held = simulate(o, c, signals(strategy, o, h, lo, c, p), tc)
    rb, hb = simulate(o, c, np.ones(len(c)), tc)
    res = {"strategy": strategy, "params": p, "cost_bps": cost_bps, "slippage_bps": slippage_bps, "from": dates[0], "to": dates[-1],
           "equity": [{"date": d, "value": float(v)} for d, v in zip(dates, np.cumprod(1 + r))],
           "benchmark": [{"date": d, "value": float(v)} for d, v in zip(dates, np.cumprod(1 + rb))],
           "metrics": metrics(r, held), "benchmark_metrics": metrics(rb, hb), "trades": trades(dates, o, c, held, tc)}
    if walk_forward and GRIDS[strategy] and len(c) >= train + test:
        grid = [dict(zip(GRIDS[strategy], vals)) for vals in product(*GRIDS[strategy].values())]
        grid = [g for g in grid if strategy != "sma_cross" or g["fast"] < g["slow"]]
        sims = {i: simulate(o, c, signals(strategy, o, h, lo, c, {**p, **g}), tc) for i, g in enumerate(grid)}
        oos_r, oos_h, folds = [], [], []
        for start in range(train, len(c) - 1, test):
            tr, te = slice(start - train, start), slice(start, min(start + test, len(c)))

            def score(i: int) -> float:
                x = sims[i][0][tr]
                sd = np.std(x, ddof=1)
                return float(np.mean(x) / sd) if sd else -1e9

            best = max(sims, key=score)
            oos_r.append(sims[best][0][te])
            oos_h.append(sims[best][1][te])
            folds.append({"test_from": dates[te.start], "test_to": dates[te.stop - 1], "params": grid[best]})
        rr, hh = np.concatenate(oos_r), np.concatenate(oos_h)
        oos_dates = dates[train:train + len(rr)]
        res["walk_forward"] = {"train": train, "test": test, "folds": folds, "metrics": metrics(rr, hh),
                               "equity": [{"date": d, "value": float(v)} for d, v in zip(oos_dates, np.cumprod(1 + rr))],
                               "note": "Parameters chosen on each training window by in-sample Sharpe; only out-of-sample returns are stitched"}
    res["caveats"] = ["Long/flat, fills at the next open, costs on every change of exposure",
                      "Curated or catalog universes are survivorship-biased (today's listings only)",
                      "Corporate-action adjustment status of the candles is reported by the data source and may be unknown"]
    return res
