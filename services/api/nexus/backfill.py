"""Local daily-candle store: background backfill jobs and the full-catalog screener built on it.

* LIVE: Dhan daily candles per instrument, paced by the data-API limiter and the daily quota.
  Instruments whose newest stored bar is already the last completed session are skipped.
* DEMO: the deterministic demo generator, run in a worker thread on a private ``DemoMarket``
  instance (no state shared with the request path), so the event loop never stalls (ADR-007).
* Only completed sessions are stored: a session still in progress is never written.
* One job at a time; jobs can be cancelled; a restart marks unfinished jobs ``interrupted``.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import numpy as np

from .catalog import InstrumentCatalog
from .contracts import DataStatus, Instrument
from .demo import DemoMarket
from .research import screen_matrix
from .sessions import IST
from .storage import Database

log = logging.getLogger(__name__)

UNIVERSES = {   # name: (label, segment, instrument type, curated universe tag)
    "IN_ALL_EQ": ("NSE equity shares (full catalog)", "NSE_EQ", "EQUITY", None),
    "US_ALL": ("US listings (full catalog; the master does not separate ETFs)", "INX_EQ", None, None),
    "IN_LARGECAP_CURATED": ("India large caps (curated 50)", None, None, "IN_LARGECAP_CURATED"),
    "US_CURATED": ("US curated (10)", None, None, "US_CURATED"),
}
ZONE_US = ZoneInfo("America/New_York")
BARS = 300            # bars fetched / generated per instrument
WINDOW = 260          # bars used by the screener (52-week high needs 252)
DEMO_CHUNK = 25


def epoch_day(d: date) -> int:
    return (d - date(1970, 1, 1)).days


def day_of(epoch: int) -> date:
    return date(1970, 1, 1) + timedelta(days=epoch)


def last_completed_session(now: datetime, tz) -> date:
    """Most recent weekday strictly before today in the exchange time zone (holidays not loaded)."""
    d = now.astimezone(tz).date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


class BackfillService:
    def __init__(self, db: Database, catalog: InstrumentCatalog, provider, clock: Callable[[], datetime], *, demo: bool) -> None:
        self.db, self.catalog, self.provider, self.clock, self.demo = db, catalog, provider, clock, demo
        self._task: asyncio.Task | None = None
        self._cancel = asyncio.Event()
        self.current: int | None = None
        self._screens: dict[str, tuple[tuple, dict]] = {}
        self.db.interrupt_running_jobs()

    # ------------------------------------------------------------ universes
    def members(self, universe: str) -> list[Instrument]:
        if universe not in UNIVERSES:
            raise KeyError(universe)
        _label, seg, itype, tag = UNIVERSES[universe]
        return self.catalog.universe(tag) if tag else self.catalog.select(seg, itype)

    def overview(self) -> dict:
        last = self.db.last_bar_days()
        unis = []
        for name, (label, *_rest) in UNIVERSES.items():
            keys = [i.key for i in self.members(name)]
            unis.append({"name": name, "label": label, "members": len(keys), "stored": sum(1 for k in keys if k in last)})
        stats = self.db.store_stats()
        for f in ("first_day", "last_day"):
            stats[f] = day_of(stats[f]).isoformat() if stats[f] is not None else None
        return {"stats": stats, "universes": unis, "jobs": self.db.jobs(10), "running": self.current,
                "source": "demo generator" if self.demo else "Dhan daily candles"}

    # ------------------------------------------------------------------ jobs
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, universe: str) -> dict:
        if self.running():
            raise RuntimeError("a backfill job is already running")
        members = self.members(universe)
        if not members:
            raise ValueError("this universe has no instruments yet (are the instrument masters loaded?)")
        jid = self.db.create_job("backfill", {"universe": universe, "source": "demo" if self.demo else "dhan"}, len(members))
        self._cancel.clear()
        self.current = jid
        self._task = asyncio.create_task(self._run(jid, members), name=f"backfill-{jid}")
        return next(j for j in self.db.jobs(5) if j["id"] == jid)

    def cancel(self, jid: int) -> bool:
        if self.current == jid and self.running():
            self._cancel.set()
            return True
        return False

    async def stop(self) -> None:
        self._cancel.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self, jid: int, members: list[Instrument]) -> None:
        now = self.clock()
        self.db.update_job(jid, state="running", started_at=now.isoformat())
        done = failed = skipped = 0
        state, error = "done", None
        try:
            if self.demo:
                market = DemoMarket(self.catalog)                  # private instance: safe in a worker thread
                for i in range(0, len(members), DEMO_CHUNK):
                    if self._cancel.is_set():
                        state = "cancelled"
                        break
                    chunk = [m.key for m in members[i:i + DEMO_CHUNK]]
                    ok, bad = await asyncio.to_thread(self._demo_chunk, self.db, market, chunk, now)   # computes + writes
                    done, failed = done + ok, failed + bad
                    self.db.update_job(jid, done=done, failed=failed)
            else:
                last = self.db.last_bar_days()
                for inst in members:
                    if self._cancel.is_set():
                        state = "cancelled"
                        break
                    tz = IST if inst.currency == "INR" else ZONE_US
                    target = epoch_day(last_completed_session(now, tz))
                    if last.get(inst.key, -1) >= target:
                        skipped += 1
                    else:
                        series = await self.provider.candles(inst.key, "D", BARS + 150)
                        cutoff = epoch_day(now.astimezone(tz).date())
                        rows = [(c.t // 86400, c.o, c.h, c.l, c.c, c.v) for c in series.candles if c.t // 86400 < cutoff]
                        if series.prov.status is DataStatus.UNAVAILABLE or not rows:
                            failed += 1
                            error = series.prov.note
                        else:
                            await asyncio.to_thread(self.db.upsert_bars, inst.key, rows, "dhan")
                            done += 1
                    if (done + failed + skipped) % 10 == 0:
                        self.db.update_job(jid, done=done, failed=failed, skipped=skipped)
        except asyncio.CancelledError:
            state = "cancelled"
            raise
        except Exception as exc:          # a job failure must never take the app down
            log.exception("backfill job %s failed", jid)
            state, error = "failed", f"{type(exc).__name__}: {exc}"[:240]
        finally:
            self.db.update_job(jid, state=state, done=done, failed=failed, skipped=skipped, error=error,
                               finished_at=datetime.now(timezone.utc).isoformat())
            self.current = None

    @staticmethod
    def _demo_chunk(db: Database, market: DemoMarket, keys: list[str], now: datetime) -> tuple[int, int]:
        """Worker thread: generate one chunk and write it in a single transaction. Returns (stored, failed)."""
        out = []
        for key in keys:
            inst = market.catalog.get(key)
            if inst is None:
                continue
            session_day, _m, _f = market.sim_position(market.market_of(inst), now)     # replayed session: in progress
            series = market.candles(key, "D", now, BARS)
            cutoff = epoch_day(session_day)
            rows = [(c.t // 86400, c.o, c.h, c.l, c.c, c.v) for c in series.candles if c.t // 86400 < cutoff]
            if rows:
                out.append((key, rows))
        market._paths.clear()          # bound memory: each chunk touches new instruments
        market._summaries.clear()
        market._daily.clear()
        if out:
            db.upsert_bars_many(out, "demo")
        return len(out), len(keys) - len(out)

    # -------------------------------------------------------------- screener
    def screen(self, universe: str) -> dict:
        """Screener rows for a full-catalog universe from the store (runs in a worker thread).
        Cached until the store changes: end-of-day data only moves when a backfill writes."""
        version = (self.db.bars_version, len(self.catalog))
        hit = self._screens.get(universe)
        if hit and hit[0] == version:
            return hit[1]
        res = self._screen(universe)
        self._screens[universe] = (version, res)
        return res

    def _screen(self, universe: str) -> dict:
        members = self.members(universe)
        meta = {i.key: i for i in members}
        last_days = self.db.last_bar_days()
        newest = max((last_days[k] for k in meta if k in last_days), default=None)
        rows_out: list[dict] = []
        if newest is not None:
            grouped: dict[str, list] = {}
            for key, d, h, c, v in self.db.bars_since(newest - 420, set(meta)):
                grouped.setdefault(key, []).append((h, c, v, d))
            keys = sorted(grouped)
            C = np.full((len(keys), WINDOW), np.nan)
            H = np.full((len(keys), WINDOW), np.nan)
            for i, k in enumerate(keys):
                arr = grouped[k][-WINDOW:]
                C[i, WINDOW - len(arr):] = [a[1] for a in arr]
                H[i, WINDOW - len(arr):] = [a[0] if a[0] is not None else a[1] for a in arr]
            m = screen_matrix(C, H)
            num = lambda a, i: None if np.isnan(a[i]) else round(float(a[i]), 4)  # noqa: E731
            for i, k in enumerate(keys):
                bars = grouped[k]
                prev = bars[-2][1] if len(bars) > 1 else None
                last = bars[-1][1]
                inst = meta[k]
                s50, s200 = m["sma_50"][i], m["sma_200"][i]
                rows_out.append({
                    "key": k, "symbol": inst.symbol, "name": inst.name, "sector": inst.sector, "last": last,
                    "change_pct": round((last / prev - 1) * 100, 4) if prev else None, "volume": bars[-1][2],
                    "ret_20d": num(m["ret_20d"], i), "ret_60d": num(m["ret_60d"], i), "vol_20d": num(m["vol_20d"], i),
                    "rsi_14": num(m["rsi_14"], i), "dist_52w_high_pct": num(m["dist_52w_high_pct"], i),
                    "above_sma_50": None if np.isnan(s50) else bool(last > s50),
                    "above_sma_200": None if np.isnan(s200) else bool(last > s200),
                    "bars": int(m["bars"][i]), "status": "SIMULATED" if self.demo else "CLOSED",
                    "as_of": day_of(bars[-1][3]).isoformat()})
        fields = ("last", "change_pct", "volume", "ret_20d", "ret_60d", "vol_20d", "rsi_14", "dist_52w_high_pct",
                  "above_sma_50", "above_sma_200")
        complete = sum(1 for r in rows_out if all(r.get(f) is not None for f in fields))
        as_of = day_of(newest).isoformat() if newest is not None else None
        note = (f"End-of-day metrics from the local store as of {as_of}; {len(rows_out)} of {len(members)} instruments stored."
                if rows_out else "Nothing stored yet for this universe: run a backfill in Data admin.")
        return {"universe": universe, "rows": rows_out, "fields": list(fields), "as_of": as_of, "source": "store",
                "coverage": {"members": len(members), "stored": len(rows_out), "complete": complete}, "note": note}
