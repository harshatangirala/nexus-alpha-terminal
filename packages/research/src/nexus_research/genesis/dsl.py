"""Typed, causal factor expressions (GENESIS spec section 6.4).

An expression is a tree over a panel of wide frames (sessions x instruments). Terminals: close, open, high, low,
volume, ret (1-session log return), range (high/low - 1), gap (open / previous close - 1). Operators:

* unary:   neg, abs, sign, slog (sign * log1p|x|)
* binary:  add, sub, mul, sdiv (safe divide)
* time:    lag w, delta w, ts_mean w, ts_std w, ts_min w, ts_max w, ts_rank w, ts_sum w   (w in WINDOWS, past only)
* cross:   cs_rank (percentile across instruments on the same session)

There is no lead/negative shift, no arbitrary code and a hard bound on depth and size, so every value at session
t depends only on bars up to t (checked by ``assert_causal``).
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np
import pandas as pd

TERMINALS = ("close", "open", "high", "low", "volume", "ret", "range", "gap")
UNARY = ("neg", "abs", "sign", "slog")
BINARY = ("add", "sub", "mul", "sdiv")
TS = ("lag", "delta", "ts_mean", "ts_std", "ts_min", "ts_max", "ts_rank", "ts_sum")
CS = ("cs_rank",)
WINDOWS = (2, 5, 10, 20, 60)
MAX_DEPTH, MAX_SIZE = 5, 15


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple = ()
    window: int | None = None

    def __str__(self) -> str:
        if self.op in TERMINALS:
            return self.op
        inner = ", ".join(str(a) for a in self.args)
        return f"{self.op}({inner}, {self.window})" if self.window else f"{self.op}({inner})"

    @property
    def size(self) -> int:
        return 1 + sum(a.size for a in self.args)

    @property
    def depth(self) -> int:
        return 1 + max((a.depth for a in self.args), default=0)


def validate(n: Node) -> None:
    if n.depth > MAX_DEPTH or n.size > MAX_SIZE:
        raise ValueError(f"expression too large: depth {n.depth}, size {n.size}")

    def walk(x: Node) -> None:
        if x.op in TERMINALS:
            if x.args:
                raise ValueError("terminal with arguments")
            return
        if x.op in UNARY + CS and len(x.args) != 1 or x.op in BINARY and len(x.args) != 2:
            raise ValueError(f"bad arity for {x.op}")
        if x.op in TS and (len(x.args) != 1 or x.window not in WINDOWS):
            raise ValueError(f"{x.op} needs one argument and a window in {WINDOWS}")
        if x.op not in UNARY + BINARY + TS + CS:
            raise ValueError(f"unknown operator {x.op}")
        for a in x.args:
            walk(a)
    walk(n)


def base_panel(open_: pd.DataFrame, high: pd.DataFrame, low: pd.DataFrame, close: pd.DataFrame,
               volume: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {"close": close, "open": open_, "high": high, "low": low, "volume": volume,
            "ret": np.log(close).diff(), "range": high / low - 1, "gap": open_ / close.shift(1) - 1}


def evaluate(n: Node, panel: dict[str, pd.DataFrame], cache: dict | None = None) -> pd.DataFrame:
    cache = {} if cache is None else cache
    key = str(n)
    if key in cache:
        return cache[key]
    if n.op in TERMINALS:
        out = panel[n.op]
    else:
        xs = [evaluate(a, panel, cache) for a in n.args]
        x, w = xs[0], n.window
        if n.op == "neg":
            out = -x
        elif n.op == "abs":
            out = x.abs()
        elif n.op == "sign":
            out = np.sign(x)
        elif n.op == "slog":
            out = np.sign(x) * np.log1p(x.abs())
        elif n.op == "add":
            out = x + xs[1]
        elif n.op == "sub":
            out = x - xs[1]
        elif n.op == "mul":
            out = x * xs[1]
        elif n.op == "sdiv":
            d = xs[1]
            out = x / d.where(d.abs() > 1e-12)
        elif n.op == "lag":
            out = x.shift(w)
        elif n.op == "delta":
            out = x - x.shift(w)
        elif n.op == "ts_mean":
            out = x.rolling(w, min_periods=w).mean()
        elif n.op == "ts_std":
            out = x.rolling(w, min_periods=w).std()
        elif n.op == "ts_min":
            out = x.rolling(w, min_periods=w).min()
        elif n.op == "ts_max":
            out = x.rolling(w, min_periods=w).max()
        elif n.op == "ts_sum":
            out = x.rolling(w, min_periods=w).sum()
        elif n.op == "ts_rank":
            out = x.rolling(w, min_periods=w).rank(pct=True)
        elif n.op == "cs_rank":
            out = x.rank(axis=1, pct=True)
        else:
            raise ValueError(n.op)
    out = out.replace([np.inf, -np.inf], np.nan)
    cache[key] = out
    return out


def assert_causal(n: Node, panel: dict[str, pd.DataFrame], at: int) -> None:
    """Values at session ``at`` must not change when every later bar is destroyed."""
    full = evaluate(n, panel).iloc[at]
    cut = {k: v.iloc[: at + 1] for k, v in panel.items()}
    trunc = evaluate(n, cut).iloc[at]
    if not np.allclose(full.values, trunc.values, equal_nan=True):
        raise AssertionError(f"{n} uses future data")


# ----------------------------------------------------------------------------- random generation / variation
def random_expr(rng: random.Random, depth: int = 3) -> Node:
    if depth <= 1 or rng.random() < 0.25:
        return Node(rng.choice(TERMINALS))
    kind = rng.choices(["u", "b", "t", "c"], weights=[2, 3, 6, 1])[0]
    if kind == "u":
        return Node(rng.choice(UNARY), (random_expr(rng, depth - 1),))
    if kind == "b":
        return Node(rng.choice(BINARY), (random_expr(rng, depth - 1), random_expr(rng, depth - 1)))
    if kind == "t":
        return Node(rng.choice(TS), (random_expr(rng, depth - 1),), rng.choice(WINDOWS))
    return Node("cs_rank", (random_expr(rng, depth - 1),))


def subtrees(n: Node, path: tuple = ()) -> list[tuple[tuple, Node]]:
    out = [(path, n)]
    for i, a in enumerate(n.args):
        out += subtrees(a, path + (i,))
    return out


def replace_at(n: Node, path: tuple, new: Node) -> Node:
    if not path:
        return new
    args = list(n.args)
    args[path[0]] = replace_at(args[path[0]], path[1:], new)
    return Node(n.op, tuple(args), n.window)


def mutate(n: Node, rng: random.Random) -> Node:
    path, _ = rng.choice(subtrees(n))
    return replace_at(n, path, random_expr(rng, rng.randint(1, 3)))


def crossover(a: Node, b: Node, rng: random.Random) -> Node:
    pa, _ = rng.choice(subtrees(a))
    _, sb = rng.choice(subtrees(b))
    return replace_at(a, pa, sb)
