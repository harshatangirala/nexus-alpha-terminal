"""Reconnecting clients for Dhan's WebSocket feeds (binary responses, JSON requests).

* India Live Market Feed (ticker/quote/full), 20-level depth and 200-level depth share one
  reconnect loop (:class:`ReconnectingFeed`).
* The upstream URL carries the token (Dhan's protocol), so it is built here on the backend only
  and every error string is redacted before it is logged or exposed.
* Subscriptions are remembered and re-sent after every reconnect in documented batch sizes.
* Auth/entitlement disconnects (806-810) and connection-limit (805) stop the loop instead of
  hammering the server; transient failures back off exponentially with jitter.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
from collections import defaultdict
from typing import Any, Awaitable, Callable

from websockets.asyncio.client import connect as ws_connect

from ..config import Secret
from ..logsetup import redact
from .codec import FeedPacket, decode_cas, decode_depth, decode_global, decode_india

log = logging.getLogger(__name__)

MODES = {"ticker": 15, "quote": 17, "full": 21}
STOP_CODES = {805, 806, 807, 808, 809, 810}
MAX_PER_MESSAGE = 100
MAX_PER_CONNECTION = 5000


def subscription_messages(items: list[tuple[str, str]], request_code: int, batch: int = MAX_PER_MESSAGE) -> list[str]:
    msgs = []
    for i in range(0, len(items), batch):
        part = items[i:i + batch]
        msgs.append(json.dumps({"RequestCode": request_code, "InstrumentCount": len(part),
                                "InstrumentList": [{"ExchangeSegment": s, "SecurityId": str(x)} for s, x in part]}))
    return msgs


class ReconnectingFeed:
    DEFAULT_URL = ""
    max_instruments = MAX_PER_CONNECTION
    name = "feed"

    def __init__(self, client_id: Secret, token: Secret, on_packets: Callable[[list[FeedPacket]], Any], *,
                 url: str | None = None, connect: Callable[..., Any] = ws_connect, backoff_max: float = 60.0,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._cid, self._token, self._on = client_id, token, on_packets
        self.url = url or self.DEFAULT_URL
        self._connect, self._sleep, self.backoff_max = connect, sleep, backoff_max
        self._subs: dict[tuple[str, str], str] = {}
        self._ws: Any = None
        self.state = "idle"
        self.last_error: str | None = None
        self.stopped_reason: str | None = None
        self.connects = 0
        self.messages = 0

    # ----------------------------------------------------- protocol hooks
    def _full_url(self) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def _messages(self, items: list[tuple[str, str]], mode: str, subscribe: bool) -> list[str]:  # pragma: no cover
        raise NotImplementedError

    def _decode(self, msg: bytes) -> list[FeedPacket]:  # pragma: no cover
        raise NotImplementedError

    # ---------------------------------------------------------------- state
    def _secrets(self) -> list[str]:
        return [self._token.reveal(), self._cid.reveal()]

    async def reconnect(self) -> None:
        """Drop the socket so the run loop reconnects (with a freshly rotated token)."""
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    @property
    def dead(self) -> bool:
        """The run loop returned after a server stop code (e.g. expired token) and needs a new task."""
        return self.state == "stopped" and self.stopped_reason is not None

    def subscriptions(self) -> dict[tuple[str, str], str]:
        return dict(self._subs)

    def status(self) -> dict:
        return {"feed": self.name, "state": self.state, "connects": self.connects, "messages": self.messages,
                "subscriptions": len(self._subs), "last_error": self.last_error, "stopped_reason": self.stopped_reason}

    async def _send(self, msgs: list[str]) -> None:
        ws = self._ws
        if ws is None:
            return
        for m in msgs:
            await ws.send(m)

    async def subscribe(self, items: list[tuple[str, str]], mode: str = "quote") -> None:
        new = [it for it in items if self._subs.get(it) != mode]
        if len(set(self._subs) | set(new)) > self.max_instruments:
            raise ValueError(f"at most {self.max_instruments} instruments per {self.name} connection")
        for it in new:
            self._subs[it] = mode
        if new:
            await self._send(self._messages(new, mode, True))

    async def unsubscribe(self, items: list[tuple[str, str]]) -> None:
        by_mode: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for it in items:
            mode = self._subs.pop(it, None)
            if mode:
                by_mode[mode].append(it)
        for mode, its in by_mode.items():
            await self._send(self._messages(its, mode, False))

    # ----------------------------------------------------------------- loop
    async def run(self, stop: asyncio.Event) -> None:
        delay = 1.0
        while not stop.is_set():
            self.state = "connecting"
            try:
                async with self._connect(self._full_url(), max_size=2**22) as ws:
                    self._ws, self.state = ws, "connected"
                    self.connects += 1
                    delay = 1.0
                    by_mode: dict[str, list[tuple[str, str]]] = defaultdict(list)
                    for it, mode in self._subs.items():
                        by_mode[mode].append(it)
                    for mode, its in by_mode.items():
                        await self._send(self._messages(its, mode, True))
                    async for msg in ws:
                        if stop.is_set():
                            break
                        if isinstance(msg, str):
                            continue
                        packets = self._decode(msg)
                        self.messages += 1
                        stop_pkt = next((p for p in packets if p.kind in ("disconnect", "error")
                                         and p.fields.get("reason") in STOP_CODES), None)
                        res = self._on(packets)
                        if asyncio.iscoroutine(res):
                            await res
                        if stop_pkt is not None:
                            self.stopped_reason = f"server disconnect {stop_pkt.fields['reason']}"
                            self.state = "stopped"
                            log.error("Dhan %s stopped: %s (re-authenticate / check plan)", self.name, self.stopped_reason)
                            return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # connection refused/closed, handshake rejected, ...
                self.last_error = redact(f"{type(exc).__name__}: {exc}", self._secrets())[:240]
                log.warning("Dhan %s error: %s", self.name, self.last_error)
            finally:
                self._ws = None
            if stop.is_set():
                break
            self.state = "backoff"
            await self._sleep(delay * (0.8 + 0.4 * random.random()))
            delay = min(self.backoff_max, delay * 2)
        if self.state != "stopped":
            self.state = "stopped"


class DhanIndiaFeed(ReconnectingFeed):
    DEFAULT_URL = "wss://api-feed.dhan.co"
    name = "india-feed"

    def _full_url(self) -> str:
        return f"{self.url}?version=2&token={self._token.reveal()}&clientId={self._cid.reveal()}&authType=2"

    def _messages(self, items: list[tuple[str, str]], mode: str, subscribe: bool) -> list[str]:
        return subscription_messages(items, MODES[mode] + (0 if subscribe else 1))   # unsubscribe = code + 1

    def _decode(self, msg: bytes) -> list[FeedPacket]:
        return decode_india(msg)


class DhanDepthFeed(ReconnectingFeed):
    """20-level (<=50 instruments/connection) or 200-level (1 instrument/connection) depth."""

    URLS = {20: "wss://depth-api-feed.dhan.co/twentydepth", 200: "wss://full-depth-api.dhan.co/twohundreddepth"}

    def __init__(self, client_id: Secret, token: Secret, on_packets: Callable[[list[FeedPacket]], Any], *,
                 depth: int = 20, **kw: Any) -> None:
        if depth not in self.URLS:
            raise ValueError("depth must be 20 or 200")
        self.depth = depth
        self.DEFAULT_URL = self.URLS[depth]
        self.max_instruments = 50 if depth == 20 else 1
        self.name = f"depth-{depth}"
        super().__init__(client_id, token, on_packets, **kw)

    def _full_url(self) -> str:
        return f"{self.url}?token={self._token.reveal()}&clientId={self._cid.reveal()}&authType=2"

    def _messages(self, items: list[tuple[str, str]], mode: str, subscribe: bool) -> list[str]:
        code = 23 if subscribe else 25
        if self.depth == 200:   # documented flat structure, one instrument
            return [json.dumps({"RequestCode": code, "ExchangeSegment": s, "SecurityId": str(x)}) for s, x in items]
        return subscription_messages(items, code, batch=50)

    def _decode(self, msg: bytes) -> list[FeedPacket]:
        return decode_depth(msg, self.depth)


# US Global Stocks feed: lower-camel JSON keys, Trade (15/16) and OHLC (17/18) kept independently.
US_CODES = {"quote": ((15, 17), (16, 18)), "trade": ((15,), (16,)), "ohlc": ((17,), (18,))}


def global_subscription_messages(items: list[tuple[str, str]], codes: tuple[int, ...],
                                 batch: int = MAX_PER_MESSAGE) -> list[str]:
    msgs = []
    for code in codes:
        for i in range(0, len(items), batch):
            part = items[i:i + batch]
            msgs.append(json.dumps({"requestCode": code, "instrumentCount": len(part),
                                    "instrumentList": [{"exchangeSegment": s, "securityId": str(x)} for s, x in part]}))
    return msgs


class DhanGlobalFeed(ReconnectingFeed):
    """US Global Stocks feed (docs: "Global Stocks Live Feed"). 5,000 subscriptions per connection,
    and Trade and OHLC count separately, so one connection carries at most 2,500 instruments."""

    DEFAULT_URL = "wss://global-stocks-api-feed.dhan.co/"
    name = "us-feed"
    max_instruments = 2500

    def _full_url(self) -> str:
        return f"{self.url}?clientId={self._cid.reveal()}&token={self._token.reveal()}&authType=2&version=2"

    def _messages(self, items: list[tuple[str, str]], mode: str, subscribe: bool) -> list[str]:
        sub, unsub = US_CODES[mode]
        return global_subscription_messages(items, sub if subscribe else unsub)

    def _decode(self, msg: bytes) -> list[FeedPacket]:
        return decode_global(msg)


class DhanCasFeed(ReconnectingFeed):
    """Closing Auction Session feed (docs: "CAS Live Feed", Pro): api-feed host, codes 23 / 24."""

    DEFAULT_URL = "wss://api-feed.dhan.co"
    name = "cas-feed"

    def _full_url(self) -> str:
        return f"{self.url}?version=2&token={self._token.reveal()}&clientId={self._cid.reveal()}&authType=2"

    def _messages(self, items: list[tuple[str, str]], mode: str, subscribe: bool) -> list[str]:
        return subscription_messages(items, 23 if subscribe else 24)

    def _decode(self, msg: bytes) -> list[FeedPacket]:
        return decode_cas(msg)
