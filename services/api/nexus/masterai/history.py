"""Daily (about 3 years) and 5-minute (about 60 days) bars for the fund universe, cached once per day.

The fetch function is injected by the gateway (it wraps the read-only Dhan historical endpoints), so this package
never imports a broker client. Arrays are float64 [t, o, h, l, c, v]; t = bar start, UTC epoch seconds (daily bars:
UTC midnight of the trading date, the NEXUS convention). Cache files are .npz written and read without pickle.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

import numpy as np

from ..sessions import IST

log = logging.getLogger(__name__)
Fetch = Callable[[str, bool, int], Awaitable[list[tuple]]]

DAILY_DAYS = 1100          # calendar days of daily history (~3 years of sessions)
INTRA_DAYS = 60            # calendar days of 5-minute history (Dhan allows 90 per request)
LAG_TRIES = 24             # probes per session date for series that end before the probe key (then give up until the next)


def ist_date(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).astimezone(IST).date().isoformat()


class HistoryStore:
    def __init__(self, cache_dir: Path, fetch: Fetch | None, wall: Callable[[], float] = time.time) -> None:
        self.dir, self.fetch, self.wall = cache_dir, fetch, wall
        self.dir.mkdir(parents=True, exist_ok=True)
        self.daily: dict[str, np.ndarray] = {}
        self.intra: dict[str, np.ndarray] = {}
        self.asof = {"daily": None, "intra": None}
        self.state = {"daily": "empty", "intra": "empty", "done": 0, "total": 0, "errors": 0, "last_error": None}
        self._lag: dict = {}         # laggard catch-up for one probe-key date: {"target", "tries"}

    # ------------------------------------------------------------------ cache files
    def _path(self, kind: str, day: str) -> Path:
        return self.dir / f"{kind}_{day}.npz"

    @staticmethod
    def _save(path: Path, data: dict[str, np.ndarray]) -> None:
        keys = sorted(data)
        arrs = {f"a{i}": data[k] for i, k in enumerate(keys)}
        tmp = path.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, keys=np.array(json.dumps(keys)), **arrs)
        tmp.replace(path)

    @staticmethod
    def _load(path: Path) -> dict[str, np.ndarray]:
        with np.load(path, allow_pickle=False) as z:
            keys = json.loads(str(z["keys"]))
            return {k: z[f"a{i}"] for i, k in enumerate(keys)}

    def _latest(self, kind: str) -> tuple[str, Path] | None:
        files = sorted(self.dir.glob(f"{kind}_*.npz"))
        files = [f for f in files if not f.name.endswith(".tmp.npz")]
        if not files:
            return None
        f = files[-1]
        return f.stem.split("_", 1)[1], f

    def _prune(self, kind: str, keep: int = 2) -> None:
        files = sorted(f for f in self.dir.glob(f"{kind}_*.npz") if not f.name.endswith(".tmp.npz"))
        for f in files[:-keep]:
            try:
                f.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------ loading
    def load_cached(self) -> None:
        for kind in ("daily", "intra"):
            got = self._latest(kind)
            if got:
                try:
                    data = self._load(got[1])
                except Exception as exc:          # a corrupt cache is refetched
                    log.warning("history cache %s unreadable: %s", got[1].name, exc)
                    continue
                setattr(self, kind, data)
                self.asof[kind] = got[0]
                self.state[kind] = f"cached {got[0]}"

    async def ensure(self, keys: list[str], intra_keys: list[str], stop: asyncio.Event, workers: int = 2) -> None:
        """Fetch what today's cache lacks (all of it on a new day), two requests at a time."""
        today = ist_date(self.wall())
        self.load_cached()
        if self.fetch is None:
            return
        for kind, want, days in (("daily", keys, DAILY_DAYS), ("intra", intra_keys, INTRA_DAYS)):
            have = getattr(self, kind) if self.asof[kind] == today else {}
            missing = [k for k in want if k not in have]
            if not missing:
                self.state[kind] = f"ready {today}"
                continue
            self.state[kind] = "fetching"
            self.state["total"] += len(missing)
            out = dict(have)
            q: asyncio.Queue = asyncio.Queue()
            for k in missing:
                q.put_nowait(k)

            async def worker() -> None:
                while not q.empty() and not stop.is_set():
                    k = q.get_nowait()
                    try:
                        bars = await self.fetch(k, kind == "daily", days)
                        if bars:
                            out[k] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in bars], float)
                    except Exception as exc:
                        self.state["errors"] += 1
                        self.state["last_error"] = f"{k}: {exc}"[:160]
                    self.state["done"] += 1
            await asyncio.gather(*(worker() for _ in range(workers)))
            if stop.is_set():
                return
            prev = getattr(self, kind)
            for k, v in prev.items():                 # keep yesterday's copy for anything that failed today
                out.setdefault(k, v)
            setattr(self, kind, out)
            self.asof[kind] = today
            self.state[kind] = f"ready {today}"
            await asyncio.to_thread(self._save, self._path(kind, today), out)
            await asyncio.to_thread(self._prune, kind)

    async def refresh_daily_if_behind(self, keys: list[str], probe_key: str, stop: asyncio.Event, workers: int = 2) -> str | None:
        """Dhan publishes a session's daily candle some hours after the close (it was still missing at 00:20 IST), so
        today's cache can lack yesterday. Probe one series; only if Dhan now has a newer bar, refetch every daily series
        that is behind it. Returns the new last-bar date (UTC midnight, ISO) or None. One request when nothing changed."""
        if self.fetch is None:
            return None
        a = self.daily.get(probe_key)
        if a is None or not len(a):
            return None
        last = float(a[-1, 0])
        today = datetime.fromtimestamp(self.wall(), timezone.utc).astimezone(IST).date()
        prev = today - timedelta(days={0: 3, 6: 2}.get(today.weekday(), 1))          # previous weekday (no holiday file)
        if last >= datetime(prev.year, prev.month, prev.day, tzinfo=timezone.utc).timestamp():
            return await self._catch_up_laggards(keys, probe_key, last, stop, workers)   # probe current: others may lag
        bars = await self.fetch(probe_key, True, DAILY_DAYS)
        if not bars or float(bars[-1][0]) <= last:
            return None
        newest = float(bars[-1][0])
        out = dict(self.daily)
        out[probe_key] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in bars], float)
        q: asyncio.Queue = asyncio.Queue()
        for k in keys:
            v = out.get(k)
            if k != probe_key and (v is None or not len(v) or float(v[-1, 0]) < newest):
                q.put_nowait(k)

        async def worker() -> None:
            while not q.empty() and not stop.is_set():
                k = q.get_nowait()
                try:
                    got = await self.fetch(k, True, DAILY_DAYS)
                    if got:
                        out[k] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in got], float)
                except Exception as exc:              # keep the old copy; the next probe finds nothing newer for NIFTY
                    self.state["errors"] += 1
                    self.state["last_error"] = f"{k}: {exc}"[:160]
        await asyncio.gather(*(worker() for _ in range(workers)))
        if stop.is_set():
            return None
        self.daily = out
        today = ist_date(self.wall())
        self.asof["daily"] = today
        await asyncio.to_thread(self._save, self._path("daily", today), out)
        return datetime.fromtimestamp(newest, timezone.utc).date().isoformat()

    def laggards(self, keys: list[str], probe_key: str) -> dict[str, float]:
        """Series whose last daily bar is older than the probe key's: {key: last bar t}."""
        a = self.daily.get(probe_key)
        if a is None or not len(a):
            return {}
        target = float(a[-1, 0])
        out = {}
        for k in keys:
            v = self.daily.get(k)
            if k != probe_key and v is not None and len(v) and float(v[-1, 0]) < target:
                out[k] = float(v[-1, 0])
        return out

    async def _catch_up_laggards(self, keys: list[str], probe_key: str, target: float, stop: asyncio.Event,
                                 workers: int) -> str | None:
        """The probe key is current but other series end before it. Seen 2026-12-18: the 06:32 fetch got NIFTY's 17 Dec
        candle but no stock's, and the stock caches stayed a session short all day because the NIFTY probe said
        "current". Probe one laggard of the commonest last date (most recent on a tie, so a long-suspended stock is not
        the one asked); only when Dhan has a newer bar for it, refetch every laggard. One request per call while nothing
        changed, at most LAG_TRIES per probe-key date; series still behind after a refetch stay candidates."""
        lag = self.laggards(keys, probe_key)
        if not lag:
            return None
        st = self._lag
        if st.get("target") != target:
            st.clear()
            st.update(target=target, tries=0)
        if st["tries"] >= LAG_TRIES:
            return None
        counts: dict[float, int] = {}
        for t in lag.values():
            counts[t] = counts.get(t, 0) + 1
        mode_t = max(counts, key=lambda t: (counts[t], t))
        probe = min(k for k, t in lag.items() if t == mode_t)
        st["tries"] += 1
        try:
            bars = await self.fetch(probe, True, DAILY_DAYS)
        except Exception as exc:                      # a failed probe waits for the next call
            self.state["errors"] += 1
            self.state["last_error"] = f"{probe}: {exc}"[:160]
            return None
        if not bars or float(bars[-1][0]) <= lag[probe]:
            return None
        published = float(bars[-1][0])
        out = dict(self.daily)
        out[probe] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in bars], float)
        q: asyncio.Queue = asyncio.Queue()
        for k in sorted(lag):
            if k != probe:
                q.put_nowait(k)

        async def worker() -> None:
            while not q.empty() and not stop.is_set():
                k = q.get_nowait()
                try:
                    got = await self.fetch(k, True, DAILY_DAYS)
                    if got:
                        out[k] = np.asarray([[float(x if x is not None else np.nan) for x in b[:6]] for b in got], float)
                except Exception as exc:              # keep the old copy; it stays a laggard for the next probe
                    self.state["errors"] += 1
                    self.state["last_error"] = f"{k}: {exc}"[:160]
        await asyncio.gather(*(worker() for _ in range(workers)))
        if stop.is_set():
            return None
        self.daily = out
        today = ist_date(self.wall())
        self.asof["daily"] = today
        await asyncio.to_thread(self._save, self._path("daily", today), out)
        return datetime.fromtimestamp(published, timezone.utc).date().isoformat()

    # ------------------------------------------------------------------ access
    def closes(self, key: str) -> np.ndarray | None:
        a = self.daily.get(key)
        return a[:, 4] if a is not None and len(a) else None

    def with_today(self, key: str, today_bar: tuple | None, today_t: int) -> np.ndarray | None:
        """Daily bars with today's bar replaced by (or appended from) the live quote; bars dated today from the cache
        are dropped first so nothing is counted twice."""
        a = self.daily.get(key)
        if a is None or not len(a):
            return None
        a = a[a[:, 0] < today_t]
        if today_bar is not None:
            a = np.vstack([a, np.asarray([today_t, *today_bar], float)])
        return a

    def status(self) -> dict:
        return {**self.state, "asof": self.asof, "daily_keys": len(self.daily), "intra_keys": len(self.intra),
                "daily_bars": int(np.median([len(v) for v in self.daily.values()])) if self.daily else 0,
                "intra_bars": int(np.median([len(v) for v in self.intra.values()])) if self.intra else 0}
