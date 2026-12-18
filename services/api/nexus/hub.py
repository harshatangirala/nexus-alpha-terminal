"""In-process market hub: one owner for upstream subscriptions, fan-out to browsers.

* Reference counting across browser panels/connections and system users (alerts),
  so an instrument is polled/streamed once no matter how many panels show it.
* Coalesces updates and flushes changed quotes to each connection every 250 ms.
* Applies staleness on read: a LIVE/SIMULATED quote older than ``stale_after_s``
  is re-labelled STALE (last valid value preserved).
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime
from typing import Awaitable, Callable

from .contracts import DataStatus, Quote

log = logging.getLogger(__name__)
Sender = Callable[[dict], Awaitable[None]]


class MarketHub:
    def __init__(self, provider, *, clock: Callable[[], datetime], poll_s: float, stale_after_s: float,
                 flush_s: float = 0.25, max_keys_per_conn: int = 500) -> None:
        self.provider, self.clock = provider, clock
        self.poll_s, self.stale_after_s, self.flush_s = poll_s, stale_after_s, flush_s
        self.max_keys_per_conn = max_keys_per_conn
        self._refs: Counter[str] = Counter()
        self._latest: dict[str, Quote] = {}
        self._dirty: set[str] = set()
        self._conns: dict[int, tuple[Sender, set[str]]] = {}
        self._system: dict[str, set[str]] = {}
        self.listeners: list[Callable[[Quote], Awaitable[None]]] = []
        self.polls = 0
        self.last_poll_ok: datetime | None = None
        self.last_error: str | None = None
        self.dropped_sends = 0

    # ------------------------------------------------------------ refs
    def _acquire(self, keys: set[str]) -> None:
        for k in keys:
            self._refs[k] += 1

    def _release(self, keys: set[str]) -> None:
        for k in keys:
            self._refs[k] -= 1
            if self._refs[k] <= 0:
                del self._refs[k]

    def active_keys(self) -> set[str]:
        return set(self._refs)

    def set_system_keys(self, owner: str, keys: set[str]) -> None:
        old = self._system.get(owner, set())
        self._acquire(keys - old)
        self._release(old - keys)
        self._system[owner] = set(keys)

    def register(self, conn_id: int, sender: Sender) -> None:
        self._conns[conn_id] = (sender, set())

    def unregister(self, conn_id: int) -> None:
        entry = self._conns.pop(conn_id, None)
        if entry:
            self._release(entry[1])

    def subscribe(self, conn_id: int, keys: set[str]) -> set[str]:
        sender, have = self._conns[conn_id]
        room = self.max_keys_per_conn - len(have)
        new = set(sorted(keys - have)[:max(0, room)])
        have |= new
        self._acquire(new)
        return new

    def unsubscribe(self, conn_id: int, keys: set[str]) -> None:
        sender, have = self._conns[conn_id]
        gone = have & keys
        have -= gone
        self._release(gone)

    # ----------------------------------------------------------- quotes
    def with_staleness(self, q: Quote) -> Quote:
        if q.prov.status in (DataStatus.LIVE, DataStatus.SIMULATED) and \
                (self.clock() - q.prov.observed_at).total_seconds() > self.stale_after_s:
            return q.model_copy(update={"prov": q.prov.model_copy(update={"status": DataStatus.STALE})})
        return q

    def latest(self, key: str) -> Quote | None:
        q = self._latest.get(key)
        return self.with_staleness(q) if q else None

    async def ingest(self, q: Quote) -> None:
        self._latest[q.key] = q
        self._dirty.add(q.key)
        for fn in list(self.listeners):
            try:
                await fn(q)
            except Exception:   # a listener bug must not stop the market loop
                log.exception("quote listener failed")

    async def poll_once(self) -> None:
        keys = sorted(self.active_keys())
        if hasattr(self.provider, "sync_stream"):
            await self.provider.sync_stream(set(keys))
        if not keys:
            return
        try:
            quotes = await self.provider.quotes(keys)
            self.polls += 1
            self.last_poll_ok, self.last_error = self.clock(), None
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            log.warning("quote poll failed: %s", self.last_error)
            return
        for q in quotes:
            await self.ingest(q)

    async def flush_once(self) -> None:
        if not self._dirty:
            return
        dirty, self._dirty = self._dirty, set()
        for conn_id, (sender, keys) in list(self._conns.items()):
            items = [self.with_staleness(self._latest[k]).model_dump(mode="json") for k in dirty & keys if k in self._latest]
            if not items:
                continue
            try:
                await asyncio.wait_for(sender({"type": "quotes", "items": items}), timeout=2.0)
            except Exception:
                self.dropped_sends += 1

    async def run(self, stop: asyncio.Event) -> None:
        async def poller() -> None:
            while not stop.is_set():
                await self.poll_once()
                try:
                    interval = getattr(self.provider, "poll_interval", lambda: self.poll_s)()
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass

        async def flusher() -> None:
            while not stop.is_set():
                await self.flush_once()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.flush_s)
                except asyncio.TimeoutError:
                    pass

        await asyncio.gather(poller(), flusher())

    def status(self) -> dict:
        return {"active_keys": len(self._refs), "connections": len(self._conns), "polls": self.polls,
                "last_poll_ok": self.last_poll_ok.isoformat() if self.last_poll_ok else None,
                "last_error": self.last_error, "dropped_sends": self.dropped_sends}
