"""Market-depth service (20 / 200 levels).

Interest-based upstream subscriptions: a panel asking for a book registers interest for
``INTEREST_TTL`` seconds; :meth:`maintain` subscribes what is wanted and drops what is not.
Connection budget (Dhan allows 5 WebSockets per user in total): one 20-level socket for up to
50 instruments and at most ``MAX_200`` single-instrument 200-level sockets.
"""
from __future__ import annotations

import asyncio
import logging
import time as _time
from datetime import datetime
from typing import Callable

from .catalog import InstrumentCatalog
from .config import Settings
from .contracts import DataStatus, DepthLevel, DepthSnapshot, Provenance
from .demo import TIER_VOLUME, DemoMarket, _z
from .dhan.budget import SocketBudget
from .dhan.codec import FeedPacket
from .dhan.feed import DhanDepthFeed
from .sessions import is_regular_open
from .microstructure import Level, book_metrics, demo_book, slippage

log = logging.getLogger(__name__)
SUPPORTED_SEGMENTS = {"NSE_EQ", "NSE_FNO"}
INTEREST_TTL = 15.0
MAX_20 = 50
MAX_200 = 2


class DepthService:
    def __init__(self, catalog: InstrumentCatalog, clock: Callable[[], datetime], *, demo: DemoMarket | None = None,
                 settings: Settings | None = None, stale_after_s: float = 10.0,
                 feed_factory: Callable[..., DhanDepthFeed] = DhanDepthFeed, budget: SocketBudget | None = None,
                 on_capability: Callable[[str, bool, Exception | None], None] | None = None) -> None:
        self.catalog, self.clock, self.demo, self.settings = catalog, clock, demo, settings
        self.stale_after_s = stale_after_s
        self._factory = feed_factory
        self.budget = budget or SocketBudget()
        self._on_cap = on_capability
        self.refused: set[str] = set()
        self.books: dict[tuple[str, int], dict] = {}
        self.interest: dict[tuple[str, int], float] = {}
        self.feed20: DhanDepthFeed | None = None
        self.feeds200: dict[str, DhanDepthFeed] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._stop = asyncio.Event()
        self.pinned: set[tuple[str, int]] = set()          # interest that never expires (research archive)
        self.on_book: Callable[[str, int, dict], None] | None = None

    @property
    def live(self) -> bool:
        return self.demo is None

    # ------------------------------------------------------------- reading
    def _unavailable(self, key: str, symbol: str, depth: int, note: str) -> DepthSnapshot:
        return DepthSnapshot(key=key, symbol=symbol, depth=depth, bids=[], asks=[], metrics=book_metrics([], []),
                             prov=Provenance(provider="dhan" if self.live else "demo", status=DataStatus.UNAVAILABLE,
                                             observed_at=self.clock(), note=note))

    def book(self, key: str, depth: int) -> tuple[list[Level], list[Level], DepthSnapshot | None]:
        inst = self.catalog.get(key)
        if inst is None:
            raise KeyError(key)
        if inst.segment not in SUPPORTED_SEGMENTS:
            return [], [], self._unavailable(key, inst.symbol, depth, "Dhan depth feeds cover NSE equity and F&O only")
        now = self.clock()
        self.interest[(key, depth)] = _time.monotonic()
        if self.demo is not None:
            q = self.demo.quote(key, now)
            if q.last is None:
                return [], [], self._unavailable(key, inst.symbol, depth, "no simulated price")
            tick = (inst.tick_size_raw or 5.0) / 100.0      # master publishes India tick sizes in paise
            base = TIER_VOLUME.get(inst.size_tier or 0, 1e6) / 3000
            bids, asks = demo_book(q.last, tick, depth, base, _z, key, depth, int(now.timestamp()))
            return bids, asks, None
        if self.settings is None or not self.settings.dhan_configured:
            return [], [], self._unavailable(key, inst.symbol, depth, "Dhan credentials not configured")
        b = self.books.get((key, depth))
        if not b:
            slot = "depth-20" if depth == 20 else f"depth-200:{key}"
            note = ("No free WebSocket slot (Dhan allows 5 per client across all feeds)" if slot in self.refused
                    else "Subscribed - waiting for the first depth packet")
            return [], [], self._unavailable(key, inst.symbol, depth, note)
        return b.get("bids", []), b.get("asks", []), None

    def snapshot(self, key: str, depth: int) -> DepthSnapshot:
        bids, asks, early = self.book(key, depth)
        if early is not None:
            return early
        inst = self.catalog.get(key)
        now = self.clock()
        if self.demo is not None:
            prov = Provenance(provider="demo", status=DataStatus.SIMULATED, observed_at=now,
                              note="Simulated order book around the simulated price")
        else:
            at = self.books[(key, depth)]["at"]
            stale = (now - at).total_seconds() > self.stale_after_s
            if not is_regular_open("IN", now):
                prov = Provenance(provider="dhan", status=DataStatus.CLOSED, observed_at=at,
                                  note="Market closed" + ("" if bids or asks else ": no resting orders in the book"))
            else:
                prov = Provenance(provider="dhan", status=DataStatus.STALE if stale else DataStatus.LIVE, observed_at=at)
        return DepthSnapshot(key=key, symbol=inst.symbol if inst else key, depth=depth,
                             bids=[DepthLevel(price=p, qty=q, orders=o) for p, q, o in bids],
                             asks=[DepthLevel(price=p, qty=q, orders=o) for p, q, o in asks],
                             metrics=book_metrics(bids, asks), prov=prov)

    def slippage(self, key: str, depth: int, side: str, qty: int) -> dict:
        bids, asks, early = self.book(key, depth)
        if early is not None:
            return {"available": False, "note": early.prov.note}
        return {"available": True, **slippage(bids, asks, side, qty)}

    # --------------------------------------------------------------- live
    def _on_packets(self, depth: int) -> Callable[[list[FeedPacket]], None]:
        cid = f"depth_{depth}"

        def handle(packets: list[FeedPacket]) -> None:
            now = self.clock()
            for p in packets:
                if p.kind == "disconnect" and self._on_cap:
                    self._on_cap(cid, False, RuntimeError(f"depth feed disconnect {p.fields.get('reason')}"))
                if p.kind not in ("depth_bid", "depth_ask"):
                    continue
                book = self.books.setdefault((f"dhan:{p.segment}:{p.security_id}", depth), {})
                levels = p.fields["levels"]
                book["bids" if p.kind == "depth_bid" else "asks"] = sorted(levels, key=lambda x: -x[0] if p.kind == "depth_bid" else x[0])
                book["at"] = now
                if self.on_book is not None:
                    try:
                        self.on_book(f"dhan:{p.segment}:{p.security_id}", depth, book)
                    except Exception:      # the archive must never break the live book
                        log.exception("depth listener failed")
                if self._on_cap:
                    self._on_cap(cid, True, None)
        return handle

    def _ensure_feed(self, name: str, depth: int) -> DhanDepthFeed | None:
        """Open a depth socket if the shared connection budget has a free slot."""
        assert self.settings is not None
        slot = f"depth-{name}"
        if not self.budget.acquire(slot):
            self.refused.add(slot)
            return None
        self.refused.discard(slot)
        feed = self._factory(self.settings.dhan_client_id, self.settings.dhan_access_token, self._on_packets(depth), depth=depth)
        self._tasks[name] = asyncio.create_task(feed.run(self._stop), name=slot)
        return feed

    def _close_feed(self, name: str) -> None:
        task = self._tasks.pop(name, None)
        if task:
            task.cancel()
        self.budget.release(f"depth-{name}")

    async def maintain(self) -> None:
        """Reconcile upstream subscriptions with recent interest (call every few seconds)."""
        for kd in self.pinned:
            self.interest[kd] = _time.monotonic()
        cutoff = _time.monotonic() - INTEREST_TTL
        self.interest = {k: t for k, t in self.interest.items() if t >= cutoff}
        if not self.live or self.settings is None or not self.settings.dhan_configured:
            return
        want20 = sorted({(k.split(":")[1], k.split(":")[2]) for (k, d) in self.interest if d == 20})[:MAX_20]
        want200 = [k for (k, d) in sorted(self.interest, key=lambda kd: -self.interest[kd]) if d == 200][:MAX_200]
        if self.feed20 is not None and getattr(self.feed20, "dead", False):     # stopped by the server (e.g. token expiry): reopen
            self._close_feed("20")
            self.feed20 = None
        for key in [k for k, f in self.feeds200.items() if getattr(f, "dead", False)]:
            self._close_feed(f"200:{key}")
            self.feeds200.pop(key)
        if want20 and self.feed20 is None:
            self.feed20 = self._ensure_feed("20", 20)
        if self.feed20 is not None and not want20:          # nobody is looking: give the socket back
            self._close_feed("20")
            self.feed20 = None
        if self.feed20 is not None:
            have = set(self.feed20.subscriptions())
            if set(want20) - have:
                await self.feed20.subscribe(sorted(set(want20) - have), "depth")
            if have - set(want20):
                await self.feed20.unsubscribe(sorted(have - set(want20)))
        for key in list(self.feeds200):
            if key not in want200:
                self._close_feed(f"200:{key}")
                self.feeds200.pop(key)
        for key in want200:
            if key not in self.feeds200:
                feed = self._ensure_feed(f"200:{key}", 200)
                if feed is None:
                    continue
                await feed.subscribe([(key.split(":")[1], key.split(":")[2])], "depth")
                self.feeds200[key] = feed

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks.values():
            t.cancel()

    async def reset_feeds(self) -> None:
        """Close every depth socket (token rotated); :meth:`maintain` reopens what panels still want."""
        if self.feed20 is not None:
            self._close_feed("20")
            self.feed20 = None
        for key in list(self.feeds200):
            self._close_feed(f"200:{key}")
            self.feeds200.pop(key)

    def status(self) -> dict:
        return {"interest": len(self.interest), "books": len(self.books),
                "feed20": self.feed20.status() if self.feed20 else None,
                "feeds200": {k: f.status() for k, f in self.feeds200.items()}, "refused": sorted(self.refused)}
