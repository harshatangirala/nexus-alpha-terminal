"""Bar arrays for one instrument with cached, point-in-time indicators.

Rule for every array: element i is computed from bars 0..i only, so a signal evaluated at bar i can be acted on
at bar i+1 (the replay fills at the next bar's open; the live engine fills at the next quote). Names:
``sma:20``, ``ema:20``, ``rsi:14``, ``atr:14``, ``std:60`` (log-return sd), ``bbw:20`` (Bollinger width / mid),
``hhv:250`` / ``llv:20`` (max high / min low of the PREVIOUS n bars, excluding i), ``vavg:50`` (mean volume of
the previous n bars), ``vwap`` (session VWAP, intraday), ``slotmed:5`` (median volume of the same time slot over
the previous 5 sessions, intraday), ``prevclose`` (previous session's last close, intraday).
"""
from __future__ import annotations

import warnings
from datetime import datetime, timezone

import numpy as np

from ..sessions import IST

OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30


def _sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    a = 2.0 / (n + 1)
    out[n - 1] = x[:n].mean()
    for i in range(n, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def _wilder(x: np.ndarray, n: int, start: int) -> np.ndarray:
    """Wilder smoothing of x[start:], seeded with the mean of the first n values."""
    out = np.full(len(x), np.nan)
    if len(x) - start < n:
        return out
    out[start + n - 1] = x[start:start + n].mean()
    for i in range(start + n, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def _rsi(c: np.ndarray, n: int) -> np.ndarray:
    d = np.diff(c, prepend=np.nan)
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    au, ad = _wilder(up, n, 1), _wilder(dn, n, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = au / ad
        out = 100 - 100 / (1 + rs)
    out[(ad == 0) & np.isfinite(au)] = 100.0
    return out


def _atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int) -> np.ndarray:
    pc = np.roll(c, 1)
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    tr[0] = h[0] - l[0]
    return _wilder(tr, n, 0)


def _prev_window(x: np.ndarray, n: int, fn) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) > n:
        w = np.lib.stride_tricks.sliding_window_view(x, n)       # w[k] = x[k:k+n]
        out[n:] = fn(w[:-1], axis=1)                              # bars i-n..i-1 for i = n..len-1
    return out


class Frame:
    def __init__(self, key: str, t, o, h, l, c, v, intraday: bool, symbol: str = "", sector: str = "") -> None:
        self.key, self.symbol, self.sector, self.intraday = key, symbol or key, sector, intraday
        self.t = np.asarray(t, dtype=np.int64)
        self.o, self.h, self.l, self.c = (np.asarray(a, dtype=float) for a in (o, h, l, c))
        self.v = np.asarray([np.nan if x is None else x for x in v], dtype=float) if v is not None else np.full(len(self.t), np.nan)
        loc = [datetime.fromtimestamp(int(x), timezone.utc).astimezone(IST) for x in self.t]
        self.day = np.array([d.toordinal() for d in loc], dtype=np.int64)
        self.minute = np.array([d.hour * 60 + d.minute for d in loc], dtype=np.int64)
        self.month = np.array([d.year * 12 + d.month for d in loc], dtype=np.int64)
        starts = np.r_[True, self.day[1:] != self.day[:-1]] if len(self.day) else np.array([], bool)
        self.day_start = np.maximum.accumulate(np.where(starts, np.arange(len(self.day)), 0)) if len(self.day) else np.array([], int)
        self._cache: dict[str, np.ndarray] = {}

    @classmethod
    def from_candles(cls, key: str, candles, intraday: bool, now_epoch: int | None = None, bar_s: int = 300,
                     symbol: str = "", sector: str = "") -> "Frame":
        """Build from contract candles; with ``now_epoch`` drop the bar still forming (intraday: t + bar_s > now;
        daily: a bar dated today before the close is kept out by the caller). Intraday keeps 09:15-15:30 IST only."""
        rows = list(candles)
        if intraday and now_epoch is not None:
            rows = [r for r in rows if r.t + bar_s <= now_epoch]
        f = cls(key, [r.t for r in rows], [r.o for r in rows], [r.h for r in rows], [r.l for r in rows],
                [r.c for r in rows], [r.v for r in rows], intraday, symbol, sector)
        if intraday and len(f):
            keep = (f.minute >= OPEN_MIN) & (f.minute < CLOSE_MIN)
            if not keep.all():
                f = f.subset(keep)
        return f

    def subset(self, mask: np.ndarray) -> "Frame":
        return Frame(self.key, self.t[mask], self.o[mask], self.h[mask], self.l[mask], self.c[mask], self.v[mask],
                     self.intraday, self.symbol, self.sector)

    def __len__(self) -> int:
        return len(self.t)

    def ind(self, name: str) -> np.ndarray:
        if name in self._cache:
            return self._cache[name]
        kind, _, arg = name.partition(":")
        n = int(arg) if arg else 0
        c = self.c
        if kind == "sma":
            out = _sma(c, n)
        elif kind == "ema":
            out = _ema(c, n)
        elif kind == "rsi":
            out = _rsi(c, n)
        elif kind == "atr":
            out = _atr(self.h, self.l, c, n)
        elif kind == "std":
            r = np.diff(np.log(c), prepend=np.nan)
            out = np.full(len(c), np.nan)
            if len(c) > n:
                w = np.lib.stride_tricks.sliding_window_view(r[1:], n)
                out[n:] = w.std(axis=1, ddof=1)
        elif kind == "bbw":
            sd = np.full(len(c), np.nan)
            if len(c) >= n:
                sd[n - 1:] = np.lib.stride_tricks.sliding_window_view(c, n).std(axis=1)
            out = 4 * sd / _sma(c, n)
        elif kind == "hhv":
            out = _prev_window(self.h, n, np.max)
        elif kind == "llv":
            out = _prev_window(self.l, n, np.min)
        elif kind == "vavg":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)      # all-NaN volume windows (indices) -> NaN
                out = _prev_window(self.v, n, np.nanmean)
        elif kind == "vwap":
            out = self._vwap()
        elif kind == "slotmed":
            out = self._slot_median(n)
        elif kind == "prevclose":
            out = self._prev_close()
        else:
            raise KeyError(name)
        self._cache[name] = out
        return out

    # ------------------------------------------------------------ intraday helpers
    def _vwap(self) -> np.ndarray:
        tp = (self.h + self.l + self.c) / 3
        vol = np.where(np.isfinite(self.v) & (self.v > 0), self.v, 1.0)
        out = np.empty(len(tp))
        pv = vv = 0.0
        for i in range(len(tp)):
            if i == 0 or self.day[i] != self.day[i - 1]:
                pv = vv = 0.0
            pv += tp[i] * vol[i]
            vv += vol[i]
            out[i] = pv / vv
        return out

    def _prev_close(self) -> np.ndarray:
        out = np.full(len(self.c), np.nan)
        last = np.nan
        for i in range(len(self.c)):
            if i > 0 and self.day[i] != self.day[i - 1]:
                last = self.c[i - 1]
            out[i] = last
        return out

    def _slot_median(self, k: int) -> np.ndarray:
        out = np.full(len(self.c), np.nan)
        hist: dict[int, list[float]] = {}
        for i in range(len(self.c)):
            prev = hist.get(int(self.minute[i]), [])
            if len(prev) >= max(2, k // 2):
                out[i] = float(np.median(prev[-k:]))
            if np.isfinite(self.v[i]):
                hist.setdefault(int(self.minute[i]), []).append(float(self.v[i]))
        return out

    SPLIT_RATIOS = np.array([1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10, 2 / 3, 3 / 4, 4 / 5, 2, 3, 4, 5, 10])

    def split_jumps(self) -> np.ndarray:
        """Bars whose close-to-close move is within 3% of a split/bonus ratio and larger than 30%. Dhan daily history
        is unadjusted, so these may be splits (indicators broken) or real crashes: callers skip signals near them
        instead of guessing (an audit found 10 of 32 such jumps were real crashes)."""
        if "splitjump" not in self._cache:
            q = self.c[1:] / self.c[:-1]
            out = np.zeros(len(self.c), bool)
            with np.errstate(divide="ignore", invalid="ignore"):
                big = np.abs(np.log(q)) > 0.3
                near = np.min(np.abs(self.SPLIT_RATIOS[None, :] / q[:, None] - 1), axis=1) < 0.03
            out[1:] = big & near
            self._cache["splitjump"] = out
        return self._cache["splitjump"]

    def recent_split(self, i: int, lookback: int) -> bool:
        return bool(self.split_jumps()[max(0, i - lookback + 1):i + 1].any())

    def session_bars(self, i: int) -> slice:
        return slice(int(self.day_start[i]), i + 1)
