"""Dataset loaders for the workflow worker and summaries for the data dashboard.

Sources (all local files written by the read-only gateway; nothing here talks to a broker):

* ``hist3y``  - daily OHLCV, ~3 years, the F&O universe + indices (Master AI history cache, refreshed every morning)
* ``long``    - daily OHLCV since 2010 for ~925 NSE stocks + NIFTY + INDIA VIX (the long export on Google Drive)
* ``intra``   - 5-minute OHLCV, ~60 days, F&O stocks (Master AI cache)
* ``news``    - Dhan news headlines with the provider's sentiment label (stored by the gateway since 2026-12-02)
* ``snapshot``- the live board (last price, change, RVOL, RSI, VWAP distance ...) written at run start

Dhan daily candles are not adjusted for splits, bonuses or dividends. ``adjust`` repairs that: ``yahoo`` scales by
Yahoo's adjusted close where the cached Yahoo series exists (the trainer's total-return method), ``heuristic``
detects overnight jumps that match a split/bonus ratio and back-adjusts them, ``auto`` does both.
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .panel import FlowError, Panel, f32

IST = timezone(timedelta(hours=5, minutes=30))
NIFTY_KEY, VIX_KEY = "dhan:IDX_I:13", "dhan:IDX_I:21"

UNIVERSES = {
    "nifty50": ("NIFTY 50", "nifty-50"), "nifty100": ("NIFTY 100", "nifty-100"), "nifty200": ("NIFTY 200", "nifty-200"),
    "nifty500": ("NIFTY 500", "nifty-500"), "next50": ("NIFTY Next 50", "nifty-next-50"),
    "midcap150": ("Midcap 150", "nifty-midcap-150"), "smallcap250": ("Smallcap 250", "nifty-smlcap-250"),
    "microcap250": ("Microcap 250", "nifty-microcap250"), "bank": ("NIFTY Bank", "nifty-bank"), "it": ("NIFTY IT", "nifty-it"),
    "fno": ("F&O stocks", None), "all": ("Every stock in the source", None), "custom": ("Custom symbols", None),
}
SPLIT_RATIOS = (0.5, 1 / 3, 0.25, 0.2, 0.1, 2 / 3, 0.4, 0.8, 1 / 1.5, 2.0, 3.0, 4.0, 5.0, 10.0)


def load_keyed_npz(path: Path) -> dict[str, np.ndarray]:
    """npz written as keys (JSON list) + a0..aN (no pickle)."""
    with np.load(path, allow_pickle=False) as z:
        keys = json.loads(str(z["keys"]))
        return {k: z[f"a{i}"] for i, k in enumerate(keys)}


def latest(dirpath: Path, kind: str) -> Path | None:
    if not dirpath or not Path(dirpath).is_dir():
        return None
    files = sorted(f for f in Path(dirpath).glob(f"{kind}_*.npz") if not f.name.endswith(".tmp.npz"))
    return files[-1] if files else None


def read_json(path: Path | None, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else default
    except (OSError, ValueError):
        return default


# ====================================================================== universe
class Universe:
    """Symbol metadata (from the board, written by the gateway as universe.json)."""

    def __init__(self, d: dict | None) -> None:
        d = d or {}
        self.stocks: dict[str, dict] = d.get("stocks", {})
        self.indices: dict[str, dict] = d.get("indices", {})
        self.key2sym = {v["key"]: s for s, v in self.stocks.items() if v.get("key")}
        self.idx_key2id = {v["key"]: i for i, v in self.indices.items() if v.get("key")}

    def members(self, universe: str, custom: str = "") -> set[str] | None:
        """Symbols in a universe; None = no restriction."""
        if universe == "all":
            return None
        if universe == "custom":
            return {s.strip().upper() for s in custom.replace("\n", ",").split(",") if s.strip()}
        if universe == "fno":
            return {s for s, v in self.stocks.items() if v.get("fno")}
        idx = UNIVERSES.get(universe, (None, None))[1]
        if idx is None:
            raise FlowError(f"unknown universe {universe!r}")
        got = {s for s, v in self.stocks.items() if idx in (v.get("idx") or [])}
        if not got:
            raise FlowError(f"no members known for {UNIVERSES[universe][0]} (universe.json missing or stale)")
        return got


_NAME_DROP = {"ltd", "limited", "the", "co", "company", "corp", "corporation", "inc", "plc"}


def norm_name(name: str) -> str:
    """Company name for matching: lower case, punctuation removed, 'ltd'/'limited' and similar dropped."""
    w = "".join(ch if ch.isalnum() else " " for ch in str(name).lower()).split()
    return " ".join(x for x in w if x not in _NAME_DROP)


def name_index(stocks: dict[str, dict]) -> dict[str, str]:
    """normalised company name -> symbol (and the symbol itself, lower case)."""
    out: dict[str, str] = {}
    for sym, v in stocks.items():
        n = norm_name(v.get("name") or "")
        if n:
            out.setdefault(n, sym)
        out.setdefault(sym.lower(), sym)
    return out


def map_news_syms(d: dict, key2sym: dict[str, str], names: dict[str, str]) -> list[str]:
    """Symbols of a stored headline: its instrument keys first, else its company names (exact normalised match)."""
    syms = [key2sym[k] for k in (d.get("instrument_keys") or []) if k in key2sym]
    if syms:
        return syms
    out = []
    for nm in d.get("symbols") or []:
        s = names.get(norm_name(nm))
        if s and s not in out:
            out.append(s)
    return out


# ====================================================================== split / total-return adjustment
def split_repair(a: np.ndarray) -> tuple[np.ndarray, int]:
    """Back-adjust overnight jumps whose size matches a split/bonus/consolidation ratio (within 6%).
    a: [n, 6] rows t,o,h,l,c,v sorted by t. Returns a copy and the number of repairs."""
    a = a.astype(np.float64, copy=True)
    n = 0
    if len(a) < 3:
        return a, 0
    for i in range(1, len(a)):
        pc, op = a[i - 1, 4], a[i, 1]
        if not (pc > 0 and op > 0):
            continue
        r = op / pc
        if 0.62 < r < 1.6:
            continue
        k = min(SPLIT_RATIOS, key=lambda x: abs(r / x - 1))
        if abs(r / k - 1) > 0.06:
            continue
        a[:i, 1:5] *= k
        a[:i, 5] /= k
        n += 1
    return a, n


def yahoo_cache(path: Path | None) -> dict[str, pd.DataFrame]:
    if not path or not Path(path).is_file():
        return {}
    with np.load(path, allow_pickle=False) as z:
        names = json.loads(str(z["syms"]))
        idx = pd.to_datetime(z["t"].astype(np.int64), unit="s")
        A = np.asarray(z["ohlc"], dtype=float)
    out = {}
    for i, s in enumerate(names):
        df = pd.DataFrame(A[i], index=idx, columns=["open", "high", "low", "close"]).dropna(subset=["close"])
        if len(df):
            out[s] = df
    return out


def total_return_adjust(a: np.ndarray, yh: pd.DataFrame) -> np.ndarray:
    """Scale Dhan rows by Yahoo's adjusted/unadjusted factor (5-session rolling median of yahoo/dhan close), carried
    forward past the end of the Yahoo cache; sessions before Yahoo starts are dropped. Two-source repair of one-day
    spikes. Traded value is preserved (volume = value / adjusted close)."""
    idx = pd.to_datetime(a[:, 0].astype(np.int64), unit="s")
    dh = pd.DataFrame(a[:, :6], index=idx, columns=["t", "open", "high", "low", "close", "volume"])
    dh = dh[~dh.index.duplicated(keep="last")]
    dh["value"] = dh["close"] * dh["volume"]
    raw = (yh["close"].reindex(dh.index) / dh["close"].where(dh["close"] > 0)).replace([np.inf, -np.inf], np.nan)
    f = raw.rolling(5, center=True, min_periods=1).median().ffill()
    ok = f.notna()
    out = dh[ok].copy()
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] * f[ok]
    yr = yh.reindex(out.index)
    la, ly = np.log(out["close"]), np.log(yr["close"])
    dis = (la.diff() - ly.diff()).abs() > 0.02
    spike_a = (la - (la.shift(1) + la.shift(-1)) / 2).abs()
    spike_y = (ly - (ly.shift(1) + ly.shift(-1)) / 2).abs()
    bad = (dis | dis.shift(-1, fill_value=False)) & (spike_a > spike_y + 0.02) & yr["close"].notna()
    for c in ("open", "high", "low", "close"):
        out.loc[bad, c] = yr.loc[bad, c]
    out["volume"] = out["value"] / out["close"]
    return out[["t", "open", "high", "low", "close", "volume"]].to_numpy(dtype=float)


# ====================================================================== panels
def to_panel(series: dict[str, np.ndarray], calendar: np.ndarray | None, start: str | None, end: str | None,
             min_bars: int, meta: dict[str, dict]) -> Panel:
    lo = _epoch(start) if start else None
    hi = _epoch(end) + 86399 if end else None
    keep = {}
    for s, a in series.items():
        if a is None or not len(a):
            continue
        t = a[:, 0]
        m = np.ones(len(a), bool)
        if lo is not None:
            m &= t >= lo
        if hi is not None:
            m &= t <= hi
        if m.sum() >= max(1, min_bars):
            keep[s] = a[m]
    if not keep:
        raise FlowError("no symbol has enough history in the selected range")
    if calendar is not None and len(calendar):
        dates = calendar.astype(np.int64)
        if lo is not None:
            dates = dates[dates >= lo]
        if hi is not None:
            dates = dates[dates <= hi]
    else:
        dates = np.unique(np.concatenate([a[:, 0] for a in keep.values()])).astype(np.int64)
    syms = sorted(keep)
    T, N = len(dates), len(syms)
    F = {k: np.full((T, N), np.nan, np.float32) for k in ("open", "high", "low", "close", "volume")}
    for j, s in enumerate(syms):
        a = keep[s]
        t = a[:, 0].astype(np.int64)
        pos = np.searchsorted(dates, t)
        ok = (pos < T) & (dates[np.minimum(pos, T - 1)] == t)
        for c, k in enumerate(("open", "high", "low", "close", "volume")):
            F[k][pos[ok], j] = a[ok, c + 1]
    return Panel(dates, syms, F, {s: meta.get(s, {}) for s in syms})


def _epoch(day: str) -> int:
    d = datetime.fromisoformat(str(day)[:10]).date()
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


class Sources:
    """File locations handed to the worker by the gateway (all optional)."""

    def __init__(self, paths: dict) -> None:
        self.p = {k: Path(v) if v else None for k, v in (paths or {}).items()}
        self.universe = Universe(read_json(self.p.get("universe"), {}))
        self._cache: dict = {}

    def path(self, k: str) -> Path | None:
        return self.p.get(k)

    def version(self) -> str:
        """Changes when any data file changes (source-node cache keys include it)."""
        parts = []
        for k in ("long_npz", "yahoo_cache", "universe"):
            f = self.path(k)
            parts.append(f"{k}:{f.stat().st_mtime if f and f.is_file() else 0}")
        for kind in ("daily", "intra"):
            f = latest(self.path("hist_dir"), kind)
            parts.append(f"{kind}:{f.name if f else ''}")
        return "|".join(parts)

    # ------------------------------------------------------------------ raw series
    def hist3y(self) -> dict[str, np.ndarray]:
        if "hist3y" not in self._cache:
            f = latest(self.path("hist_dir"), "daily")
            if f is None:
                raise FlowError("the 3-year daily cache is missing (data/masterai/hist); start the terminal once on a trading day")
            self._cache["hist3y"] = (load_keyed_npz(f), f.stem.split("_", 1)[1])
        return self._cache["hist3y"][0]

    def long(self) -> tuple[dict[str, np.ndarray], dict]:
        if "long" not in self._cache:
            f = self.path("long_npz")
            if not f or not f.is_file():
                raise FlowError("the long export (daily_long.npz, since 2010) is not available: run 'Export long history' in "
                                "Master AI > Models, or use the 3-year source")
            self._cache["long"] = (load_keyed_npz(f), read_json(self.path("long_meta"), {}) or {})
        return self._cache["long"]

    def yahoo(self) -> dict[str, pd.DataFrame]:
        if "yahoo" not in self._cache:
            self._cache["yahoo"] = yahoo_cache(self.path("yahoo_cache"))
        return self._cache["yahoo"]

    # ------------------------------------------------------------------ public loaders
    def daily(self, source: str, universe: str, custom: str, start: str | None, end: str | None, adjust: str,
              min_bars: int, log=lambda m: None) -> Panel:
        U = self.universe
        allowed = U.members(universe, custom)
        if source == "long":
            arrs, meta_long = self.long()
            meta = {s: {**U.stocks.get(s, {}), **{k: v for k, v in m.items() if k in ("key", "industry", "bucket", "fno")}}
                    for s, m in meta_long.items() if m.get("kind") == "S"}
            stocks = {s: a for s, a in arrs.items() if s in meta}
            bench_arr = arrs.get("NIFTY")
            vix_arr = arrs.get("INDIAVIX")
        else:
            arrs = self.hist3y()
            stocks, meta = {}, {}
            for k, a in arrs.items():
                s = U.key2sym.get(k)
                if s:
                    stocks[s] = a
                    meta[s] = U.stocks.get(s, {})
            bench_arr, vix_arr = arrs.get(NIFTY_KEY), arrs.get(VIX_KEY)
        if allowed is not None:
            missing = sorted(allowed - set(stocks))
            stocks = {s: a for s, a in stocks.items() if s in allowed}
            if missing and universe != "custom":
                log(f"{len(missing)} members of the universe are not in this source (e.g. {', '.join(missing[:5])})")
            elif missing:
                log(f"not in this source: {', '.join(missing[:20])}")
        if not stocks:
            raise FlowError("the selected universe has no symbols in this source")
        repairs = 0
        mode = adjust
        if adjust in ("auto", "yahoo"):
            yh = self.yahoo()
            if not yh and adjust == "yahoo":
                raise FlowError("no Yahoo adjustment cache found (cache/yahoo_tr.npz); use 'heuristic'")
            if yh:
                done = 0
                for s in list(stocks):
                    if s in yh:
                        try:
                            stocks[s] = total_return_adjust(stocks[s], yh[s])
                            done += 1
                        except (ValueError, KeyError):
                            pass
                log(f"total-return adjusted {done}/{len(stocks)} symbols with the Yahoo cache")
            mode = "heuristic" if adjust == "auto" else "yahoo"
        if mode == "heuristic":
            for s in list(stocks):
                stocks[s], n = split_repair(stocks[s])
                repairs += n
            if repairs:
                log(f"split/bonus repair: {repairs} overnight jumps back-adjusted")
        cal = bench_arr[:, 0] if bench_arr is not None and len(bench_arr) else None
        p = to_panel(stocks, cal, start, end, min_bars, meta)
        for name, arr in (("NIFTY", bench_arr), ("INDIAVIX", vix_arr)):
            if arr is not None and len(arr):
                s = pd.Series(arr[:, 4], index=arr[:, 0].astype(np.int64))
                s = s[~s.index.duplicated(keep="last")]
                p.bench[name] = f32(s.reindex(p.dates).ffill().to_numpy())
        p.info.update({"freq": "1D", "source": source, "adjust": adjust, "split_repairs": repairs})
        return p

    def indices(self, names: list[str], source: str, start: str | None, end: str | None) -> Panel:
        """Index closes as a panel (symbols = index names). From hist3y every F&O index is available; the long export has
        NIFTY and INDIA VIX."""
        series, meta = {}, {}
        if source == "long":
            arrs, _ = self.long()
            pick = {"NIFTY 50": "NIFTY", "INDIA VIX": "INDIAVIX"}
            for n in names:
                k = pick.get(n)
                if k and k in arrs:
                    series[n] = arrs[k]
        else:
            arrs = self.hist3y()
            by_name = {}
            for k, a in arrs.items():
                iid = self.universe.idx_key2id.get(k)
                if iid:
                    by_name[self.universe.indices[iid].get("long") or self.universe.indices[iid]["name"]] = a
            for n in names:
                if n in by_name:
                    series[n] = by_name[n]
        if not series:
            raise FlowError(f"none of {names} is in the {source} source")
        for n in series:
            meta[n] = {"kind": "I"}
        cal = series.get("NIFTY 50", next(iter(series.values())))[:, 0]
        p = to_panel(series, cal, start, end, 1, meta)
        if "NIFTY 50" in series:
            p.bench["NIFTY"] = p.f["close"][:, p.syms.index("NIFTY 50")].copy()
        p.info.update({"freq": "1D", "source": source, "kind": "indices"})
        return p

    def index_names(self) -> list[str]:
        try:
            arrs = self.hist3y()
        except FlowError:
            return ["NIFTY 50", "INDIA VIX"]
        out = []
        for k in arrs:
            iid = self.universe.idx_key2id.get(k)
            if iid:
                out.append(self.universe.indices[iid].get("long") or self.universe.indices[iid]["name"])
        return sorted(out)

    def intraday(self, universe: str, custom: str, days: int) -> Panel:
        f = latest(self.path("hist_dir"), "intra")
        if f is None:
            raise FlowError("the 5-minute cache is missing (data/masterai/hist)")
        arrs = load_keyed_npz(f)
        U = self.universe
        allowed = U.members(universe, custom)
        series, meta = {}, {}
        for k, a in arrs.items():
            s = U.key2sym.get(k)
            if s and (allowed is None or s in allowed):
                series[s] = a
                meta[s] = U.stocks.get(s, {})
        if not series:
            raise FlowError("no 5-minute history for the selected symbols (the cache holds F&O stocks)")
        t_max = max(int(a[-1, 0]) for a in series.values())
        lo = t_max - days * 86400
        series = {s: a[a[:, 0] >= lo] for s, a in series.items()}
        p = to_panel(series, None, None, None, 10, meta)
        p.info.update({"freq": "5m", "source": "intra"})
        return p

    def news(self, days: int, categories: list[str], sentiment: str, mapped_only: bool) -> pd.DataFrame:
        db = self.path("news_db")
        if not db or not db.is_file():
            raise FlowError("the news store (data/nexus.db) is missing")
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
        try:
            cut = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            rows = con.execute("SELECT payload_json FROM news_items WHERE received_at >= ? ORDER BY received_at", (cut,)).fetchall()
        finally:
            con.close()
        out = []
        names = name_index(self.universe.stocks)
        for (pj,) in rows:
            try:
                d = json.loads(pj)
            except ValueError:
                continue
            ts = pd.Timestamp(d.get("published_at") or d["received_at"])
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
            syms = map_news_syms(d, self.universe.key2sym, names)
            if mapped_only and not syms:
                continue
            cat = (d.get("category") or "").upper()
            if categories and cat not in categories:
                continue
            sent = (d.get("sentiment") or "").lower() or None
            if sentiment != "any" and sent != sentiment:
                continue
            ist = ts.tz_convert(IST)
            out.append({"id": d.get("id"), "ts": int(ts.timestamp()), "ist": ist.strftime("%Y-%m-%d %H:%M"),
                        "title": str(d.get("title") or "")[:400], "summary": str(d.get("summary") or "")[:1500],
                        "category": cat, "sentiment": sent, "sym": syms[0] if syms else None, "syms": ",".join(syms)})
        df = pd.DataFrame(out, columns=["id", "ts", "ist", "title", "summary", "category", "sentiment", "sym", "syms"])
        return df.drop_duplicates("id")

    def snapshot(self) -> Panel:
        d = read_json(self.path("snapshot"))
        if not d or not d.get("rows"):
            raise FlowError("no live board snapshot (the gateway writes one when a run starts; is the board running?)")
        fields = [f for f in d["fields"] if f not in ("sym", "key", "kind", "name", "industry", "bucket")]
        rows = [r for r in d["rows"] if r.get("kind") == "S"]
        syms = [r["sym"] for r in rows]
        day = datetime.fromtimestamp(d["ts"], IST).date()
        t0 = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
        F = {}
        for k in fields:
            F[k] = f32([[np.nan if r.get(k) is None else r[k] for r in rows]])
        if "last" in F:
            F["close"] = F["last"]
        meta = {r["sym"]: self.universe.stocks.get(r["sym"], {}) for r in rows}
        p = Panel(np.array([t0], np.int64), syms, F, meta)
        p.info.update({"freq": "snapshot", "source": "live board", "asof": d["ts"]})
        return p


# ====================================================================== dashboard summaries (gateway side, cheap)
def summarize(paths: dict) -> list[dict]:
    S = Sources(paths)
    out = []

    def span(arrs: dict) -> tuple[str | None, str | None, int]:
        t0 = min((int(a[0, 0]) for a in arrs.values() if len(a)), default=None)
        t1 = max((int(a[-1, 0]) for a in arrs.values() if len(a)), default=None)
        n = sum(len(a) for a in arrs.values())
        f = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d") if t else None  # noqa: E731
        return f(t0), f(t1), n

    f = latest(S.path("hist_dir"), "daily")
    if f:
        arrs = load_keyed_npz(f)
        st = [k for k in arrs if k in S.universe.key2sym]
        a, b, n = span(arrs)
        out.append({"id": "hist3y", "name": "Daily OHLCV · 3 years", "kind": "panel", "freq": "1 day", "available": True,
                    "instruments": len(arrs), "stocks": len(st), "indices": len(arrs) - len(st), "first": a, "last": b, "rows": n,
                    "bytes": f.stat().st_size, "file": f.name, "updated": f.stat().st_mtime,
                    "source": "Dhan historical API (read-only) via the Master AI cache, refreshed every morning",
                    "notes": "F&O stocks and indices. Prices are not split-adjusted: use adjust = auto.",
                    "fields": ["open", "high", "low", "close", "volume"]})
    else:
        out.append({"id": "hist3y", "name": "Daily OHLCV · 3 years", "available": False, "kind": "panel",
                    "notes": "missing: the Master AI history cache fills on the first trading-day start"})
    lp = S.path("long_npz")
    if lp and lp.is_file():
        arrs = load_keyed_npz(lp)
        a, b, n = span(arrs)
        meta = read_json(S.path("long_meta"), {}) or {}
        out.append({"id": "long", "name": "Daily OHLCV · since 2010", "kind": "panel", "freq": "1 day", "available": True,
                    "instruments": len(arrs), "stocks": sum(1 for m in meta.values() if m.get("kind") == "S"),
                    "fno": sum(1 for m in meta.values() if m.get("fno")), "first": a, "last": b, "rows": n,
                    "bytes": lp.stat().st_size, "file": lp.name, "updated": lp.stat().st_mtime,
                    "source": "Dhan historical API long export (Google Drive)",
                    "notes": "Survivorship: only stocks listed today. Yahoo total-return adjustment available"
                             + (" (cache present)." if S.path("yahoo_cache") and S.path("yahoo_cache").is_file() else " (no cache: heuristic split repair)."),
                    "fields": ["open", "high", "low", "close", "volume"]})
    else:
        out.append({"id": "long", "name": "Daily OHLCV · since 2010", "available": False, "kind": "panel",
                    "notes": "not found: Master AI > Models > Export long history writes it to Google Drive"})
    f = latest(S.path("hist_dir"), "intra")
    if f:
        arrs = load_keyed_npz(f)
        a, b, n = span(arrs)
        out.append({"id": "intra", "name": "5-minute bars · 60 days", "kind": "panel", "freq": "5 min", "available": True,
                    "instruments": len(arrs), "first": a, "last": b, "rows": n, "bytes": f.stat().st_size, "file": f.name,
                    "updated": f.stat().st_mtime, "source": "Dhan intraday API (read-only) via the Master AI cache",
                    "notes": "F&O stocks. Bar start times in UTC.", "fields": ["open", "high", "low", "close", "volume"]})
    db = S.path("news_db")
    if db and db.is_file():
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=3)
            n, a, b = con.execute("SELECT count(*), min(received_at), max(received_at) FROM news_items").fetchone()
            cats = con.execute("SELECT json_extract(payload_json,'$.category') c, count(*) FROM news_items GROUP BY c ORDER BY 2 DESC LIMIT 12").fetchall()
            sents = con.execute("SELECT json_extract(payload_json,'$.sentiment') s, count(*) FROM news_items GROUP BY s ORDER BY 2 DESC").fetchall()
            con.close()
            out.append({"id": "news", "name": "News headlines", "kind": "table", "freq": "event", "available": bool(n),
                        "rows": n, "first": (a or "")[:10], "last": (b or "")[:10], "updated": db.stat().st_mtime,
                        "source": "Dhan news headline API (with the provider's sentiment label)",
                        "notes": "Short history: fine for event studies and sentiment models, too short to train a stock model on alone.",
                        "categories": [[c or "?", k] for c, k in cats], "sentiments": [[s or "none", k] for s, k in sents],
                        "fields": ["ts", "title", "summary", "category", "sentiment", "sym"]})
        except sqlite3.Error as exc:
            out.append({"id": "news", "name": "News headlines", "available": False, "kind": "table", "notes": str(exc)})
    snap = read_json(S.path("snapshot"))
    out.append({"id": "snapshot", "name": "Live board snapshot", "kind": "panel", "freq": "live", "available": True,
                "instruments": len(S.universe.stocks), "updated": snap.get("ts") if snap else None,
                "source": "Tangirala board (Dhan Pro live feed), written when a run starts",
                "notes": "Last price, change, volume, RVOL, RSI(5m), VWAP distance, 52-week position, gap, order-book share.",
                "fields": (snap or {}).get("fields", [])})
    return out


def preview(paths: dict, ds: str, sym: str | None) -> dict:
    """Small sample for the data dashboard: one symbol's recent bars (or recent headlines)."""
    S = Sources(paths)
    if ds == "news":
        df = S.news(30, [], "any", False)
        df = df.sort_values("ts", ascending=False).head(60)
        return {"columns": ["ist", "sym", "category", "sentiment", "title"],
                "rows": df[["ist", "sym", "category", "sentiment", "title"]].fillna("").values.tolist()}
    if ds in ("hist3y", "long", "intra"):
        if ds == "long":
            arrs, _ = S.long()
            names = sorted(k for k in arrs if k not in ("NIFTY", "INDIAVIX"))
            get = lambda s: arrs.get(s)  # noqa: E731
        else:
            f = latest(S.path("hist_dir"), "daily" if ds == "hist3y" else "intra")
            if f is None:
                raise FlowError("dataset missing")
            raw = load_keyed_npz(f)
            arrs = {S.universe.key2sym.get(k, S.universe.indices.get(S.universe.idx_key2id.get(k, ""), {}).get("name", k)): v
                    for k, v in raw.items()}
            names = sorted(arrs)
            get = lambda s: arrs.get(s)  # noqa: E731
        sym = sym if sym and get(sym) is not None else ("RELIANCE" if get("RELIANCE") is not None else names[0])
        a = get(sym)
        tail = a[-400:]
        closes = tail[:, 4]
        r = np.diff(np.log(np.where(closes > 0, closes, np.nan)))
        jumps = int(np.sum(np.abs(r) > math.log(1.4)))
        return {"sym": sym, "symbols": names, "bars": int(len(a)),
                "first": datetime.fromtimestamp(int(a[0, 0]), timezone.utc).strftime("%Y-%m-%d %H:%M"),
                "last": datetime.fromtimestamp(int(a[-1, 0]), timezone.utc).strftime("%Y-%m-%d %H:%M"),
                "pts": [[int(x[0]) * 1000, float(x[4])] for x in tail], "vol": [[int(x[0]) * 1000, float(x[5])] for x in tail],
                "jumps_40pct": jumps,
                "columns": ["time (UTC)", "open", "high", "low", "close", "volume"],
                "rows": [[datetime.fromtimestamp(int(x[0]), timezone.utc).strftime("%Y-%m-%d %H:%M"), *[round(float(v), 2) for v in x[1:6]]]
                         for x in a[-25:][::-1]]}
    raise FlowError(f"no preview for {ds}")
