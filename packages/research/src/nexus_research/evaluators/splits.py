"""Leakage-safe chronological splits on a session index (López de Prado 2018, ch. 7 and 12).

Conventions: sessions are integer positions 0..n-1 on one market calendar. A sample decided at session ``i`` with
horizon ``h`` has label interval (i, i+h]. Training samples whose label interval reaches into a test block are
purged; samples decided within ``embargo`` sessions after a test block are embargoed.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from math import comb

import numpy as np


@dataclass(frozen=True)
class Fold:
    train: np.ndarray
    test: np.ndarray

    def check_no_overlap(self, horizon: int, embargo: int = 0) -> None:
        """Assert no training label interval overlaps a test decision block (+ embargo after it)."""
        if len(self.test) == 0 or len(self.train) == 0:
            return
        for a, b in contiguous_blocks(self.test):
            t0, t1 = self.train, self.train + horizon
            overlap = (t1 >= a) & (t0 <= b)
            embargoed = (t0 > b) & (t0 <= b + embargo)
            if overlap.any() or embargoed.any():
                raise AssertionError(f"leakage: {int(overlap.sum())} overlapping, {int(embargoed.sum())} embargoed rows")


def contiguous_blocks(idx: np.ndarray) -> list[tuple[int, int]]:
    idx = np.sort(np.asarray(idx))
    if len(idx) == 0:
        return []
    breaks = np.where(np.diff(idx) != 1)[0]
    starts = np.r_[idx[0], idx[breaks + 1]]
    ends = np.r_[idx[breaks], idx[-1]]
    return list(zip(starts.tolist(), ends.tolist()))


def purge(train: np.ndarray, test: np.ndarray, horizon: int, embargo: int = 0) -> np.ndarray:
    """Remove training sessions whose label interval (i, i+h] overlaps any test block, or that start within
    ``embargo`` sessions after a test block."""
    keep = np.ones(len(train), bool)
    for a, b in contiguous_blocks(test):
        keep &= ~((train + horizon >= a) & (train <= b))
        keep &= ~((train > b) & (train <= b + embargo))
    return train[keep]


def walk_forward(n_sessions: int, first_test: int, test_len: int, horizon: int, embargo: int = 0,
                 expanding: bool = True, train_len: int | None = None, step: int | None = None) -> list[Fold]:
    """Expanding (or rolling) walk-forward folds. Training decisions end ``horizon + embargo`` sessions before each
    test block, so no training label is realised inside the test block."""
    if not expanding and not train_len:
        raise ValueError("rolling windows need train_len")
    folds, start = [], first_test
    while start < n_sessions:
        end = min(start + test_len, n_sessions)
        train_end = start - horizon - embargo
        train_start = 0 if expanding else max(0, train_end - int(train_len))
        if train_end > train_start:
            folds.append(Fold(np.arange(train_start, train_end), np.arange(start, end)))
        start += step or test_len
    return folds


def cpcv(n_sessions: int, n_groups: int = 6, n_test_groups: int = 2, horizon: int = 0, embargo: int = 0
         ) -> list[tuple[tuple[int, ...], Fold]]:
    """Combinatorial purged cross-validation: every combination of ``n_test_groups`` of ``n_groups`` contiguous
    groups is a test set; the rest (purged and embargoed) is training."""
    groups = np.array_split(np.arange(n_sessions), n_groups)
    out = []
    for combo in itertools.combinations(range(n_groups), n_test_groups):
        test = np.concatenate([groups[g] for g in combo])
        train = np.setdiff1d(np.arange(n_sessions), test)
        out.append((combo, Fold(purge(train, test, horizon, embargo), test)))
    return out


def cpcv_paths(n_groups: int, n_test_groups: int) -> list[list[tuple[int, tuple[int, ...]]]]:
    """Backtest paths of CPCV: C(N-1, k-1) paths, each assigning every group to one combination that tests it."""
    combos = list(itertools.combinations(range(n_groups), n_test_groups))
    n_paths = comb(n_groups - 1, n_test_groups - 1)
    users = {g: [c for c in combos if g in c] for g in range(n_groups)}
    return [[(g, users[g][p]) for g in range(n_groups)] for p in range(n_paths)]
