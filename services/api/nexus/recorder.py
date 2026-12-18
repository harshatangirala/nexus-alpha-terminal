"""Opt-in tick recorder (off by default) for local replay.

Records the hub's quotes for the watchlist instruments, at most one row per instrument per second and only
when the price changed, buffered and written in one transaction from a worker thread. Rows older than the
retention window are purged by housekeeping. Whether the market-data subscription allows local storage
must be checked by the owner (docs/DATA_SOURCES.md); recording is therefore never automatic.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Callable

from .contracts import DataStatus, Quote
from .storage import Database

RECORDABLE = {DataStatus.LIVE, DataStatus.SIMULATED}


class Recorder:
    def __init__(self, db: Database, keys: Callable[[], set[str]], clock: Callable[[], datetime]) -> None:
        self.db, self._keys, self.clock = db, keys, clock
        self._buf: list[tuple[str, str, float, float | None, str]] = []
        self._last: dict[str, tuple[float, float]] = {}
        self.keys: set[str] = keys()
        self.written = 0
        self.settings = {"enabled": bool(db.kv_get("recorder.enabled", False)),
                         "retention_days": int(db.kv_get("recorder.retention_days", 7))}

    def configure(self, enabled: bool | None = None, retention_days: int | None = None) -> dict:
        if enabled is not None:
            self.settings["enabled"] = bool(enabled)
            self.db.kv_set("recorder.enabled", bool(enabled))
            self.db.audit("recorder_enabled" if enabled else "recorder_disabled")
        if retention_days is not None:
            self.settings["retention_days"] = max(1, min(365, int(retention_days)))
            self.db.kv_set("recorder.retention_days", self.settings["retention_days"])
        return dict(self.settings)

    async def on_quote(self, q: Quote) -> None:
        if q.last is None or q.prov.status not in RECORDABLE or not self.settings["enabled"] or q.key not in self.keys:
            return
        ts = q.prov.observed_at
        prev = self._last.get(q.key)
        if prev and (ts.timestamp() - prev[0] < 1.0 or prev[1] == q.last):
            return
        self._last[q.key] = (ts.timestamp(), q.last)
        self._buf.append((q.key, ts.isoformat(), q.last, q.volume, q.prov.status.value))

    async def flush(self) -> int:
        self.keys = self._keys()                       # refresh the recorded set (watchlist edits) every flush
        if not self._buf:
            return 0
        rows, self._buf = self._buf, []
        n = await asyncio.to_thread(self.db.insert_ticks, rows)
        self.written += n
        return n

    async def purge(self) -> int:
        cutoff = (self.clock() - timedelta(days=self.settings["retention_days"])).isoformat()
        return await asyncio.to_thread(self.db.purge_ticks, cutoff)

    def status(self) -> dict:
        return {**self.settings, **self.db.tick_stats(), "buffered": len(self._buf), "written": self.written}
