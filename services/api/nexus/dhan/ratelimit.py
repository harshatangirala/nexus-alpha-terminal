"""Conservative client-side rate limiting for Dhan's documented caps.

Documented (docs/reference/dhan-api-docs.md, "Rate Limits"):
  Data APIs 5 req/s and 100,000/day; Market Quote 1 req/s (<=1,000 instruments);
  Option Chain 1 req / 3 s AND 10 unique scrips / 8 s; Non-trading 20 req/s.
We run below each cap and treat buckets as independent until shared-quota
semantics are verified live (see docs/DHAN_CAPABILITIES.md).
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from datetime import datetime, timezone
from typing import Awaitable, Callable

from ..sessions import IST


class QuotaExceeded(RuntimeError):
    pass


class SlidingWindowLimiter:
    def __init__(self, max_calls: int, period: float, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.max_calls, self.period = max_calls, period
        self._clock, self._sleep = clock, sleep
        self._calls: deque[float] = deque()
        self._lock = asyncio.Lock()
        self.total = 0
        self.waited_s = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                while self._calls and now - self._calls[0] >= self.period:
                    self._calls.popleft()
                if len(self._calls) < self.max_calls:
                    self._calls.append(now)
                    self.total += 1
                    return
                wait = self.period - (now - self._calls[0]) + 1e-3
                self.waited_s += wait
                await self._sleep(wait)


class DailyCounter:
    """Per-IST-calendar-day counter (in memory; resets on restart - see BUILD_STATUS)."""

    def __init__(self, limit: int, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.limit, self._now = limit, now
        self.day = self._now().astimezone(IST).date()
        self.count = 0

    def take(self) -> None:
        today = self._now().astimezone(IST).date()
        if today != self.day:
            self.day, self.count = today, 0
        if self.count >= self.limit:
            raise QuotaExceeded(f"daily budget of {self.limit} calls reached")
        self.count += 1


class OptionChainGate:
    """Documented option-chain limits, enforced together:
    one request per 3 s per unique (underlying, expiry) AND at most 10 distinct underlyings per 8 s (plus min_gap_s below).
    Waits happen outside the lock so different underlyings are not serialised behind each other."""

    def __init__(self, per_key_s: float = 3.2, max_unique: int = 9, window_s: float = 8.0, min_gap_s: float = 0.0, *,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.per_key_s, self.max_unique, self.window_s = per_key_s, max_unique, window_s
        # Observed live 2026-12-15: ~17 distinct chain/expiry requests in ~16 s drew error 805 ("further requests may
        # result in the user being blocked") although both documented limits held. So every request is also spaced by
        # min_gap_s, and a rate-limit answer pauses all option-chain calls (30 s, doubling) and doubles the spacing.
        self.min_gap_s = min_gap_s
        self.gap_mult = 1.0
        self.cool_until = 0.0
        self.strikes = 0
        self.penalties = 0
        self._last_penalty = -1e18
        self._last_any: float | None = None
        self._clock, self._sleep = clock, sleep
        self._last: dict[tuple[str, str | None], float] = {}
        self._recent: deque[tuple[float, str]] = deque()
        self._lock = asyncio.Lock()
        self.total = 0
        self.waited_s = 0.0

    async def acquire(self, key: tuple[str, str | None]) -> None:
        while True:
            async with self._lock:
                now = self._clock()
                while self._recent and now - self._recent[0][0] >= self.window_s:
                    self._recent.popleft()
                if self.gap_mult > 1.0 and now - self._last_penalty > 1800:
                    self.gap_mult = 1.0                  # half an hour without a rate-limit answer: normal spacing
                wait = max(0.0, self.cool_until - now)
                if self._last_any is not None and self.min_gap_s:
                    wait = max(wait, self._last_any + self.min_gap_s * self.gap_mult - now)
                last = self._last.get(key)
                if last is not None:
                    wait = max(wait, last + self.per_key_s - now)
                distinct = {u for _, u in self._recent}
                if key[0] not in distinct and len(distinct) >= self.max_unique:
                    wait = max(wait, self._recent[0][0] + self.window_s - now)
                if wait <= 0:
                    self._last[key] = now
                    self._last_any = now
                    self._recent.append((now, key[0]))
                    self.total += 1
                    return
                self.waited_s += wait
            await self._sleep(wait + 1e-3)


    def penalize(self) -> float:
        """Called on a rate-limit answer: pause every option-chain call and widen the spacing. Returns the pause."""
        now = self._clock()
        self.strikes = 1 if now - self._last_penalty > 3600 else self.strikes + 1
        self._last_penalty = now
        pause = min(600.0, 30.0 * 2 ** (self.strikes - 1))
        self.cool_until = max(self.cool_until, now + pause)
        self.gap_mult = 2.0
        self.penalties += 1
        return pause


class DhanRateLimits:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        kw = {"clock": clock, "sleep": sleep}
        self.buckets = {
            "quote": SlidingWindowLimiter(1, 1.1, **kw),
            "data": SlidingWindowLimiter(4, 1.0, **kw),
            "non_trading": SlidingWindowLimiter(10, 1.0, **kw),
        }
        self.option_gate = OptionChainGate(min_gap_s=10.0, **kw)   # 6 a minute: Dhan answered 805 even at 8 a minute
        self.daily = {"data": DailyCounter(95_000)}   # documented 100,000/day; 5% headroom

    async def acquire(self, category: str, gate_key: tuple[str, str | None] | None = None) -> None:
        if category in self.daily:
            self.daily[category].take()
        if category == "option_chain":
            await self.option_gate.acquire(gate_key or ("?", None))
            return
        await self.buckets[category].acquire()

    def usage(self) -> dict:
        buckets = {k: {"calls": b.total, "limit": f"{b.max_calls}/{b.period:g}s", "waited_s": round(b.waited_s, 2)}
                   for k, b in self.buckets.items()}
        g = self.option_gate
        buckets["option_chain"] = {"calls": g.total, "limit": f"1/{g.per_key_s:g}s per key, {g.max_unique} underlyings/{g.window_s:g}s, "
                                                              f"{g.min_gap_s * g.gap_mult:g}s between calls",
                                   "waited_s": round(g.waited_s, 2), "rate_limit_answers": g.penalties,
                                   "paused_s": round(max(0.0, g.cool_until - g._clock()), 1)}
        return {"buckets": buckets,
                "daily": {k: {"used": c.count, "budget": c.limit, "day_ist": c.day.isoformat()} for k, c in self.daily.items()}}
