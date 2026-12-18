"""Closing Auction Session (CAS) monitor.

LIVE (Dhan Pro "CAS Live Feed"): interest-based subscriptions on one api-feed WebSocket (codes 23/24).
Each packet carries the indicative equilibrium price (IEP), buy and sell quantity at the IEP, 5-level
depth, the indicative imbalance and the session reference price; index packets carry an indicative close.
Packets only arrive while the exchange runs the closing auction.

DEMO: a simulated auction for the last completed simulated session (the replayed session is still in
progress on the simulated clock, so its close must not leak). The IEP starts near that session's
last-30-minute VWAP and converges to its close - the previous close every change % is measured
against - over 60 steps of 10 s, revealed on wall-clock time and looping every 10 minutes. SIMULATED.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time as _time
from collections import deque
from datetime import datetime, timedelta
from typing import Any, Callable

from .catalog import InstrumentCatalog
from .config import Settings
from .demo import TIER_VOLUME, DemoMarket, _z
from .dhan.budget import SocketBudget
from .dhan.codec import FeedPacket
from .dhan.feed import DhanCasFeed
from .sessions import IST, is_regular_open

log = logging.getLogger(__name__)
INTEREST_TTL = 30.0
HISTORY = 360
STEPS, STEP_S = 60, 10
SUPPORTED_SEGMENTS = {"NSE_EQ"}
INDEX_KEYS = {"NIFTY 50": "dhan:IDX_I:13", "NIFTY BANK": "dhan:IDX_I:25"}


def summarise(iep: float | None, ref: float | None, buy: int | None, sell: int | None, imbalance: int | None) -> dict:
    """Derived fields shared by LIVE and DEMO."""
    matched = min(buy, sell) if buy is not None and sell is not None else None
    dev = (iep / ref - 1) * 100 if iep and ref else None
    side = None if not imbalance else ("buy" if imbalance > 0 else "sell")
    share = abs(imbalance) / max(buy or 0, sell or 0) if imbalance and max(buy or 0, sell or 0) else None
    return {"matched_qty": matched, "deviation_pct": dev, "imbalance_side": side, "imbalance_share": share}


class CasService:
    def __init__(self, catalog: InstrumentCatalog, clock: Callable[[], datetime], *, demo: DemoMarket | None = None,
                 settings: Settings | None = None, budget: SocketBudget | None = None,
                 feed_factory: Callable[..., DhanCasFeed] = DhanCasFeed,
                 on_capability: Callable[[str, bool, Exception | None], None] | None = None,
                 last_price: Callable[[str], float | None] | None = None) -> None:
        self.catalog, self.clock, self.demo, self.settings = catalog, clock, demo, settings
        self.budget = budget or SocketBudget()
        self._factory, self._on_cap = feed_factory, on_capability
        self._last_price = last_price or (lambda k: None)
        self.books: dict[str, dict] = {}
        self.history: dict[str, deque] = {}
        self.indices: dict[str, dict] = {}
        self.interest: dict[str, float] = {}
        self.feed: DhanCasFeed | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.on_cas: Callable[[str, dict], None] | None = None
        self.refused = False

    @property
    def live(self) -> bool:
        return self.demo is None

    # ------------------------------------------------------------- reading
    def snapshot(self, key: str) -> dict:
        inst = self.catalog.get(key)
        if inst is None:
            raise KeyError(key)
        now = self.clock()
        base = {"key": key, "symbol": inst.symbol, "name": inst.name}
        if inst.segment not in SUPPORTED_SEGMENTS:
            return {**base, **self._empty(now, "The closing auction feed covers NSE equities only")}
        self.interest[key] = _time.monotonic()
        if self.demo is not None:
            return {**base, **self._demo(inst, now)}
        if self.settings is None or not self.settings.dhan_configured:
            return {**base, **self._empty(now, "Dhan credentials not configured")}
        if self.refused:
            return {**base, **self._empty(now, "No free WebSocket slot (Dhan allows 5 per client); close a depth panel")}
        b = self.books.get(key)
        if not b:
            return {**base, **self._empty(now, "Subscribed - packets arrive only during the closing auction session")}
        return {**base, "available": True, **{k: b[k] for k in ("iep", "ref_price", "buy_qty", "sell_qty", "imbalance", "depth")},
                **summarise(b["iep"], b["ref_price"], b["buy_qty"], b["sell_qty"], b["imbalance"]),
                "history": list(self.history.get(key, [])), "indices": self._index_rows(),
                "prov": {"provider": "dhan", "status": "LIVE" if is_regular_open("IN", self.clock()) or
                         self.clock().astimezone(IST).hour == 15 else "CLOSED", "observed_at": b["at"].isoformat(),
                         "note": "Dhan CAS Live Feed (Pro)"}}

    def _empty(self, now: datetime, note: str) -> dict:
        return {"available": False, "iep": None, "ref_price": None, "buy_qty": None, "sell_qty": None, "imbalance": None,
                "depth": [], "history": [], "indices": self._index_rows() if self.live else [],
                **summarise(None, None, None, None, None),
                "prov": {"provider": "dhan" if self.live else "demo", "status": "UNAVAILABLE",
                         "observed_at": now.isoformat(), "note": note}}

    def _index_rows(self) -> list[dict]:
        rows = []
        for name, v in sorted(self.indices.items()):
            last = self._last_price(INDEX_KEYS[name]) if name in INDEX_KEYS else None
            rows.append({"name": name, "value": v["value"], "at": v["at"].isoformat(),
                         "vs_last_pct": (v["value"] / last - 1) * 100 if last else None})
        return rows

    # ---------------------------------------------------------------- demo
    def _auction_path(self, key: str) -> tuple[Any, list[float], float, float]:
        """(replayed day, IEP per step, reference price, day volume) for one instrument."""
        assert self.demo is not None
        inst = self.catalog.get(key)
        today, _m, _f = self.demo.sim_position("IN", self.clock())
        d = self.demo._prev_day(today) or today   # the replayed session is still running: use the last completed one
        p = self.demo.path(inst, d)
        close = float(p.c[-1])
        if p.v is not None and float(p.v[-30:].sum()) > 0:
            ref = float((p.c[-30:] * p.v[-30:]).sum() / p.v[-30:].sum())
            vol = float(p.v.sum())
        else:
            ref, vol = float(p.c[-30:].mean()), 0.0
        path = []
        for s in range(STEPS):
            f = s / (STEPS - 1)
            noise = ref * 0.0009 * (1 - f) * _z(key, d, "cas", s)
            path.append(close if s == STEPS - 1 else ref + (close - ref) * f ** 0.6 + noise)
        return d, path, ref, vol

    def _demo(self, inst, now: datetime) -> dict:
        key = inst.key
        d, path, ref, vol = self._auction_path(key)
        step = int(now.timestamp() // STEP_S) % STEPS
        f = step / (STEPS - 1)
        tick = (inst.tick_size_raw or 5.0) / 100.0
        iep = round(round(path[step] / tick) * tick, 2)
        day_vol = vol or TIER_VOLUME.get(inst.size_tier or 0, 1e6)
        matched = int(day_vol * 0.015 * (0.3 + 0.7 * f))
        imb = int(matched * 0.25 * (1 - f) * _z(key, d, "imb", step))
        buy, sell = matched + max(imb, 0), matched + max(-imb, 0)
        depth = []
        for k in range(1, 6):
            bq = int(matched * 0.05 * math.exp(0.3 * _z(key, d, "bq", step, k)))
            aq = int(matched * 0.05 * math.exp(0.3 * _z(key, d, "aq", step, k)))
            depth.append({"bid_qty": bq, "ask_qty": aq, "bid_orders": max(1, bq // 400), "ask_orders": max(1, aq // 400),
                          "bid": round(iep - k * tick, 2), "ask": round(iep + k * tick, 2)})
        t0 = now - timedelta(seconds=step * STEP_S)
        history = [{"t": (t0 + timedelta(seconds=i * STEP_S)).isoformat(), "iep": round(path[i], 2)} for i in range(step + 1)]
        indices = []
        for name, ikey in INDEX_KEYS.items():
            iinst = self.catalog.get(ikey)
            if iinst is None:
                continue
            _d, ipath, _r, _v = self._auction_path(ikey)
            indices.append({"name": name, "value": round(ipath[step], 2), "at": now.isoformat(), "vs_last_pct": None})
        return {"available": True, "iep": iep, "ref_price": round(ref, 2), "buy_qty": buy, "sell_qty": sell,
                "imbalance": buy - sell, "depth": depth, **summarise(iep, ref, buy, sell, buy - sell),
                "history": history, "indices": indices, "step": step, "steps": STEPS,
                "prov": {"provider": "demo", "status": "SIMULATED", "observed_at": now.isoformat(),
                         "note": f"Simulated closing auction of the {d.isoformat()} session; its final IEP is that "
                                 f"day's close (loops every {STEPS * STEP_S // 60} minutes) - not market data"}}

    # ---------------------------------------------------------------- live
    def _on_packets(self, packets: list[FeedPacket]) -> None:
        now = self.clock()
        for p in packets:
            if p.kind == "cas":
                key = f"dhan:{p.segment}:{p.security_id}"
                self.books[key] = {**p.fields, "at": now}
                if self.on_cas is not None:
                    try:
                        self.on_cas(key, dict(p.fields))
                    except Exception:
                        log.exception("CAS listener failed")
                self.history.setdefault(key, deque(maxlen=HISTORY)).append({"t": now.isoformat(), "iep": p.fields["iep"]})
                if self._on_cap:
                    self._on_cap("cas", True, None)
            elif p.kind == "cas_index" and p.fields.get("index"):
                self.indices[p.fields["index"]] = {"value": p.fields["indicative_close"], "at": now}
            elif p.kind == "disconnect" and self._on_cap:
                self._on_cap("cas", False, RuntimeError(f"CAS feed disconnect {p.fields.get('reason')}"))

    async def maintain(self) -> None:
        cutoff = _time.monotonic() - INTEREST_TTL
        self.interest = {k: t for k, t in self.interest.items() if t >= cutoff}
        if not self.live or self.settings is None or not self.settings.dhan_configured:
            return
        want = sorted({(k.split(":")[1], k.split(":")[2]) for k in self.interest})
        if self.feed is not None and getattr(self.feed, "dead", False):          # stopped by the server (e.g. token expiry): reopen
            await self.reset_feeds()
        if want and self.feed is None:
            if not self.budget.acquire("cas-feed"):
                self.refused = True
                return
            self.refused = False
            self.feed = self._factory(self.settings.dhan_client_id, self.settings.dhan_access_token, self._on_packets)
            self._task = asyncio.create_task(self.feed.run(self._stop), name="dhan-cas-feed")
        if self.feed is None:
            return
        if not want:                                  # nobody is looking: give the socket back
            if self._task:
                self._task.cancel()
            self.feed, self._task = None, None
            self.budget.release("cas-feed")
            return
        have = set(self.feed.subscriptions())
        if have - set(want):
            await self.feed.unsubscribe(sorted(have - set(want)))
        if set(want) - have:
            await self.feed.subscribe(sorted(set(want) - have), "cas")

    async def reset_feeds(self) -> None:
        """Close the CAS socket (token rotated); :meth:`maintain` reopens it if a panel still wants it."""
        if self.feed is None:
            return
        if self._task:
            self._task.cancel()
        self.feed, self._task = None, None
        self.budget.release("cas-feed")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()

    def status(self) -> dict:
        return {"interest": len(self.interest), "books": len(self.books), "indices": len(self.indices),
                "refused": self.refused, "feed": self.feed.status() if self.feed else None}
