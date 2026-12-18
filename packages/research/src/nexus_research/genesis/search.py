"""Factor search on a development window with full trial accounting (R10).

``FactorProblem`` holds the panel and the forward label (log return over ``horizon`` sessions, decision at the close
of every ``stride``-th session). Fitness is the mean per-session cross-sectional rank IC inside a date window, minus
a size penalty; candidates whose values on the window correlate above ``max_corr`` with an accepted factor are
duplicates. ``random_search`` and ``genetic_search`` get exactly the same number of evaluations; every evaluation is
returned as a trial record (the caller writes them to the run's trial file and counts them for DSR/Holm).
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .dsl import Node, crossover, evaluate, mutate, random_expr, validate


def rowwise_rank_ic(f: pd.DataFrame, y: pd.DataFrame, min_names: int = 10) -> pd.Series:
    """Spearman IC per row, vectorised: Pearson correlation of within-row percentile ranks."""
    m = f.notna() & y.notna()
    fr = f.where(m).rank(axis=1)
    yr = y.where(m).rank(axis=1)
    fc = fr.sub(fr.mean(axis=1), axis=0)
    yc = yr.sub(yr.mean(axis=1), axis=0)
    num = (fc * yc).sum(axis=1)
    den = np.sqrt((fc ** 2).sum(axis=1) * (yc ** 2).sum(axis=1))
    ic = num / den.replace(0, np.nan)
    return ic[m.sum(axis=1) >= min_names].dropna()


@dataclass
class FactorProblem:
    panel: dict[str, pd.DataFrame]
    horizon: int = 5
    stride: int = 5
    size_penalty: float = 0.0005
    max_corr: float = 0.7
    label: pd.DataFrame = field(init=False)

    def __post_init__(self) -> None:
        c = self.panel["close"]
        self.label = np.log(c.shift(-self.horizon) / c)          # forward return: used only as the target
        self.rows = np.arange(len(c)) % self.stride == 0

    def ic_series(self, f: pd.DataFrame, start, end) -> pd.Series:
        sel = self.rows & (f.index >= pd.Timestamp(start)) & (f.index <= pd.Timestamp(end))
        return rowwise_rank_ic(f.loc[sel], self.label.loc[sel])

    def fitness(self, n: Node, start, end, cache: dict | None = None) -> tuple[float, pd.Series]:
        f = evaluate(n, self.panel, cache)
        ic = self.ic_series(f, start, end)
        if len(ic) < 20:
            return float("-inf"), ic
        return float(ic.mean()) - self.size_penalty * n.size, ic


def _key(f: pd.DataFrame, start, end, rows) -> np.ndarray:
    sel = rows & (f.index >= pd.Timestamp(start)) & (f.index <= pd.Timestamp(end))
    return f.loc[sel].rank(axis=1, pct=True).to_numpy().ravel()


def _record(trials: list, method: str, n: Node, fit: float, ic: pd.Series, t0: float) -> None:
    trials.append({"method": method, "expr": str(n), "size": n.size, "fitness": fit,
                   "ic_mean": float(ic.mean()) if len(ic) else None, "ic_n": int(len(ic)), "ms": round((time.time() - t0) * 1000, 1)})


def random_search(p: FactorProblem, budget: int, start, end, seed: int = 0) -> tuple[list[tuple[float, Node]], list[dict]]:
    rng = random.Random(seed)
    trials, scored, seen = [], [], set()
    while len(trials) < budget:
        n = random_expr(rng, rng.randint(2, 4))
        try:
            validate(n)
        except ValueError:
            continue
        t0 = time.time()
        fit, ic = p.fitness(n, start, end)
        _record(trials, "random", n, fit, ic, t0)
        if str(n) not in seen and np.isfinite(fit):
            seen.add(str(n))
            scored.append((fit, n))
    return sorted(scored, key=lambda t: -t[0]), trials


def genetic_search(p: FactorProblem, budget: int, start, end, seed: int = 0, pop: int = 40,
                   tournament: int = 4, p_cross: float = 0.5) -> tuple[list[tuple[float, Node]], list[dict]]:
    rng = random.Random(seed)
    trials, scored, seen = [], {}, set()

    def score(n: Node) -> float:
        t0 = time.time()
        fit, ic = p.fitness(n, start, end)
        _record(trials, "genetic", n, fit, ic, t0)
        if np.isfinite(fit):
            scored[str(n)] = (fit, n)
        return fit

    population = []
    while len(population) < pop and len(trials) < budget:
        n = random_expr(rng, rng.randint(2, 4))
        try:
            validate(n)
        except ValueError:
            continue
        population.append((score(n), n))
    while len(trials) < budget:
        def pick() -> Node:
            cand = rng.sample(population, min(tournament, len(population)))
            return max(cand, key=lambda t: t[0])[1]
        child = crossover(pick(), pick(), rng) if rng.random() < p_cross else mutate(pick(), rng)
        try:
            validate(child)
        except ValueError:
            continue
        if str(child) in seen:
            continue
        seen.add(str(child))
        population.append((score(child), child))
        population = sorted(population, key=lambda t: -t[0])[:pop]
    return sorted(scored.values(), key=lambda t: -t[0]), trials


def select_distinct(p: FactorProblem, ranked: list[tuple[float, Node]], k: int, start, end) -> list[tuple[float, Node]]:
    """Greedy top-k with a correlation cap (near-duplicates removed)."""
    out, keys = [], []
    for fit, n in ranked:
        v = _key(evaluate(n, p.panel), start, end, p.rows)
        if any(abs(np.corrcoef(np.nan_to_num(v), np.nan_to_num(u))[0, 1]) > p.max_corr for u in keys):
            continue
        out.append((fit, n))
        keys.append(v)
        if len(out) == k:
            break
    return out
