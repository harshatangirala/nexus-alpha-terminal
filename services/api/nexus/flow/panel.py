"""Panel: the data type that flows between most workflow nodes.

A panel is a set of aligned [T, N] float32 matrices (one per field) over trading dates x symbols, plus per-symbol
metadata and optional benchmark series. Wide matrices make the common research operations (rolling windows per
symbol, cross-sectional ranks per date, portfolio returns) vectorised and fast; ML nodes stack them to long rows.

Panels are treated as immutable once a node returns them (the engine caches node outputs): a node that changes a
field builds a new array and a shallow copy of the panel.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import numpy as np
import pandas as pd

OHLCV = ("open", "high", "low", "close", "volume")
# Fields that are targets, model outputs or book-keeping. They are never offered as model features; "hold" and "fwd_ret"
# carry future information (a leak if a model saw them).
RESERVED = set(OHLCV) | {"label", "fwd_ret", "hold", "score", "score_live", "weight", "rebal", "is_test", "fold", "value", "tradable"}


def epoch_s(idx) -> np.ndarray:
    """Epoch seconds of datetimes, whatever their resolution (pandas 3 keeps s/ms/us/ns units, so astype(int64) is unsafe)."""
    di = pd.DatetimeIndex(idx)
    if di.tz is not None:
        di = di.tz_convert("UTC").tz_localize(None)
    return ((di - pd.Timestamp(0)) // pd.Timedelta(seconds=1)).to_numpy(np.int64)


class FlowError(Exception):
    """A user-facing error: shown on the node in the UI (no traceback)."""


@dataclass
class Panel:
    dates: np.ndarray                     # int64 epoch seconds, UTC midnight of the trading date (or bar start intraday)
    syms: list[str]
    f: dict[str, np.ndarray]              # field -> float32 [T, N]
    meta: dict[str, dict] = field(default_factory=dict)      # sym -> {key, name, industry, bucket, fno, ...}
    bench: dict[str, np.ndarray] = field(default_factory=dict)   # name -> float32 [T] (e.g. NIFTY close)
    info: dict = field(default_factory=dict)  # _label, _split, freq, source notes ...

    # ------------------------------------------------------------------ shape
    @property
    def T(self) -> int:
        return len(self.dates)

    @property
    def N(self) -> int:
        return len(self.syms)

    @property
    def fields(self) -> list[str]:
        return list(self.f)

    def features(self) -> list[str]:
        """Model inputs by default: every field that is not raw OHLCV, a label, a prediction or bookkeeping."""
        return [k for k in self.f if k not in RESERVED and not k.startswith("_")]

    def copy(self) -> "Panel":
        return Panel(self.dates, list(self.syms), dict(self.f), self.meta, dict(self.bench), dict(self.info))

    def with_fields(self, new: dict[str, np.ndarray], drop: Iterable[str] = ()) -> "Panel":
        p = self.copy()
        for k in drop:
            p.f.pop(k, None)
        for k, v in new.items():
            a = np.asarray(v, dtype=np.float32)
            if a.shape != (self.T, self.N):
                raise FlowError(f"field {k!r} has shape {a.shape}, expected {(self.T, self.N)}")
            p.f[k] = a
        return p

    def need(self, *names: str) -> None:
        miss = [n for n in names if n not in self.f]
        if miss:
            raise FlowError(f"the input has no field {', '.join(map(repr, miss))} (available: {', '.join(self.fields[:30])})")

    # ------------------------------------------------------------------ views
    def index(self) -> pd.DatetimeIndex:
        return pd.to_datetime(self.dates, unit="s")

    def df(self, name: str) -> pd.DataFrame:
        return pd.DataFrame(self.f[name], index=self.index(), columns=self.syms, copy=False)

    def subset(self, rows: np.ndarray | slice | None = None, cols: np.ndarray | list[int] | None = None) -> "Panel":
        r = slice(None) if rows is None else rows
        c = slice(None) if cols is None else np.asarray(cols)
        syms = self.syms if cols is None else [self.syms[i] for i in np.asarray(cols)]
        dates = self.dates[r]
        f = {k: v[r][:, c] if cols is not None else v[r] for k, v in self.f.items()}
        bench = {k: v[r] for k, v in self.bench.items()}
        info = dict(self.info)
        if rows is not None:
            info.pop("_split", None)          # index-based split metadata no longer applies
        return Panel(dates, syms, f, {s: self.meta.get(s, {}) for s in syms}, bench, info)

    def long(self, names: list[str], mask: np.ndarray | None = None) -> pd.DataFrame:
        """Long rows (date, sym, fields...) where mask is true (default: every cell)."""
        m = np.ones((self.T, self.N), bool) if mask is None else mask
        ti, ni = np.nonzero(m)
        out = {"date": pd.to_datetime(self.dates[ti], unit="s"), "sym": np.asarray(self.syms, dtype=object)[ni]}
        for k in names:
            out[k] = self.f[k][ti, ni]
        return pd.DataFrame(out)

    def nbytes(self) -> int:
        return sum(v.nbytes for v in self.f.values())

    def date_str(self, i: int) -> str:
        return str(pd.to_datetime(int(self.dates[i]), unit="s").date())


def f32(a) -> np.ndarray:
    return np.asarray(a, dtype=np.float32)


def nanmean_rows(a: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        cnt = np.isfinite(a).sum(1)
        s = np.where(np.isfinite(a), a, 0).sum(1)
        return np.where(cnt > 0, s / np.maximum(cnt, 1), np.nan)


def cs_rank(a: np.ndarray) -> np.ndarray:
    """Cross-sectional percentile rank in (0, 1] per row; NaN stays NaN."""
    df = pd.DataFrame(a)
    return df.rank(axis=1, pct=True).to_numpy(dtype=np.float32)


def cs_zscore(a: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        mu = np.nanmean(np.where(np.isfinite(a), a, np.nan), axis=1, keepdims=True)
        sd = np.nanstd(np.where(np.isfinite(a), a, np.nan), axis=1, keepdims=True)
        return ((a - mu) / np.where(sd > 0, sd, np.nan)).astype(np.float32)


def stack_xy(p: Panel, feats: list[str], label: str | None, rows: np.ndarray | None = None,
             need_label: bool = True) -> tuple[np.ndarray, np.ndarray | None, np.ndarray, np.ndarray]:
    """Long design matrix from a panel: X [n, F], y [n] (or None), and the (t, n) index of each row.
    Rows need finite label (when need_label) and at least one finite feature; remaining NaN features are kept
    (tree models handle them; linear models impute)."""
    T, N = p.T, p.N
    m = np.zeros((T, N), bool)
    if rows is None:
        m[:] = True
    else:
        m[rows] = True
    if label is not None and need_label:
        m &= np.isfinite(p.f[label])
    anyf = np.zeros((T, N), bool)
    for k in feats:
        anyf |= np.isfinite(p.f[k])
    m &= anyf
    ti, ni = np.nonzero(m)
    X = np.empty((len(ti), len(feats)), dtype=np.float32)
    for j, k in enumerate(feats):
        X[:, j] = p.f[k][ti, ni]
    X[~np.isfinite(X)] = np.nan
    y = p.f[label][ti, ni].astype(np.float32) if label is not None and need_label else None
    return X, y, ti, ni
