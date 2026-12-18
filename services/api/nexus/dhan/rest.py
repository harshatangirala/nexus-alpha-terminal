"""Async, read-only Dhan v2 REST client.

Why not the official ``dhanhq`` SDK at runtime (decision recorded in docs/ARCHITECTURE.md):
the SDK's single ``dhanhq`` object also exposes order placement/cancellation, uses
blocking ``requests`` inside an async server, never raises (errors come back as
dicts) and needs the 2.4.0rc1 pre-release for Pro endpoints. This adapter mirrors
the SDK/doc payloads but can only reach allowlisted read-only paths.
"""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

import httpx

from ..config import Secret
from ..logsetup import redact
from .endpoints import classify
from .ratelimit import DhanRateLimits

log = logging.getLogger(__name__)
BASE_URL = "https://api.dhan.co/v2"

AUTH_CODES = {"DH-901", "807", "808", "809", "810"}
ENTITLEMENT_CODES = {"DH-902", "DH-903", "806"}
RATE_CODES = {"DH-904", "805", "RL001"}
ANSWER_CODES = {"DH-1111", "INX-1007"}   # "No holdings available", "User not found" (no US trading account)
SERVER_CODES = {"DH-908", "DH-909", "DH-910", "800"}


class DhanError(Exception):
    retryable = False

    def __init__(self, message: str, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code, self.status = code, status


class DhanAuthError(DhanError):
    """Token invalid/expired: stop retrying, ask the owner to re-authenticate."""


class DhanNotEntitled(DhanError):
    """Plan/segment not entitled for this endpoint."""


class DhanRateLimited(DhanError):
    retryable = True

    def __init__(self, message: str, code: str | None = None, status: int | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(message, code, status)
        self.retry_after = retry_after


class DhanUnavailable(DhanError):
    retryable = True


def error_from_response(status: int, body: Any, headers: httpx.Headers | None = None) -> DhanError | None:
    code: str | None = None
    msg = ""
    if isinstance(body, dict):
        if body.get("errorCode") or body.get("errorType"):
            code, msg = str(body.get("errorCode") or "") or None, str(body.get("errorMessage") or body.get("errorType"))
        data = body.get("data")
        if code is None and isinstance(data, dict) and data and all(str(k).isdigit() for k in data) \
                and all(isinstance(v, str) for v in data.values()):
            code = str(next(iter(data)))
            msg = str(data[code])
        if code is None and body.get("status") == "failure":
            code, msg = "failure", str(body.get("remarks") or body.get("errorMessage") or "request failed")
    if status < 400 and code is None:
        return None
    msg = redact(msg or f"HTTP {status}")[:240]
    if status == 429 or code in RATE_CODES:
        ra = None
        if headers is not None and headers.get("retry-after", "").replace(".", "", 1).isdigit():
            ra = float(headers["retry-after"])
        return DhanRateLimited(msg, code, status, ra)
    low = msg.lower()
    # observed live 2026-12-03: an invalidated token comes back as 400 DH-906 "Invalid Token" (errorType Order_Error)
    if status == 401 or code in AUTH_CODES or "invalid token" in low or "token expired" in low or "token is expired" in low:
        return DhanAuthError(msg, code, status)
    if status == 403 or code in ENTITLEMENT_CODES:
        return DhanNotEntitled(msg, code, status)
    if code in ANSWER_CODES:          # observed live: business answers sent with a 5xx status - do not retry
        return DhanError(msg, code, status)
    if status >= 500 or code in SERVER_CODES:
        return DhanUnavailable(msg, code, status)
    return DhanError(msg, code, status)


class DhanRest:
    def __init__(self, client_id: Secret, token: Secret, *, limits: DhanRateLimits | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, base_url: str = BASE_URL,
                 timeout: float = 15.0, max_retries: int = 2, sleep=asyncio.sleep) -> None:
        self._client_id, self._token = client_id, token
        self.limits = limits or DhanRateLimits()
        self.max_retries = max_retries
        self._sleep = sleep
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport,
                                       headers={"Accept": "application/json", "Content-Type": "application/json"})

    async def aclose(self) -> None:
        await self._http.aclose()

    def _auth_headers(self) -> dict[str, str]:
        return {"access-token": self._token.reveal(), "client-id": self._client_id.reveal()}

    async def call(self, method: str, path: str, body: dict | None = None,
                   gate_key: tuple[str, str | None] | None = None) -> Any:
        ep = classify(method, path)           # raises ReadOnlyViolation before any I/O
        attempt = 0
        while True:
            await self.limits.acquire(ep.category, gate_key)
            try:
                resp = await self._http.request(method.upper(), path, json=body, headers=self._auth_headers())
            except httpx.TransportError as exc:
                err: DhanError = DhanUnavailable(f"network error: {type(exc).__name__}")
            else:
                try:
                    payload = resp.json() if resp.content else None
                except ValueError:
                    payload = None
                err = error_from_response(resp.status_code, payload, resp.headers)
                if err is None:
                    return payload
            if isinstance(err, DhanRateLimited) and ep.category == "option_chain":
                pause = self.limits.option_gate.penalize()     # never retry into an option-chain rate limit
                log.warning("Dhan option-chain rate limit (%s): pausing option-chain calls for %.0f s", err.code, pause)
                raise err
            if not err.retryable or attempt >= self.max_retries:
                log.warning("Dhan %s %s failed: %s (%s)", method.upper(), path.split("?")[0], err, err.code)
                raise err
            attempt += 1
            ra = getattr(err, "retry_after", None)
            delay = ra if ra is not None else min(8.0, 0.6 * 2 ** attempt) * (0.7 + 0.6 * random.random())
            await self._sleep(delay)

    # ------------------------------------------------------------ endpoints
    async def profile(self) -> dict:
        return await self.call("GET", "/profile")

    async def market_quote(self, kind: str, by_segment: dict[str, list[int]]) -> dict:
        if kind not in ("ltp", "ohlc", "quote"):
            raise ValueError(kind)
        if sum(len(v) for v in by_segment.values()) > 1000:
            raise ValueError("Dhan market quote accepts at most 1,000 instruments per request")
        return await self.call("POST", f"/marketfeed/{kind}", by_segment)

    async def intraday(self, security_id: str, segment: str, instrument: str, interval: int,
                       from_date: str, to_date: str, oi: bool = False) -> dict:
        if interval not in (1, 5, 15, 25, 60):
            raise ValueError("interval must be 1, 5, 15, 25 or 60")
        return await self.call("POST", "/charts/intraday", {
            "securityId": security_id, "exchangeSegment": segment, "instrument": instrument,
            "interval": str(interval), "oi": oi, "fromDate": from_date, "toDate": to_date})

    async def historical(self, security_id: str, segment: str, instrument: str, from_date: str,
                         to_date: str, expiry_code: int = 0, oi: bool = False) -> dict:
        return await self.call("POST", "/charts/historical", {
            "securityId": security_id, "exchangeSegment": segment, "instrument": instrument,
            "expiryCode": expiry_code, "oi": oi, "fromDate": from_date, "toDate": to_date})

    async def news(self, limit: int = 50, categories: tuple[str, ...] = ("ALL",),
                   stock_list: list[str] | None = None) -> dict:
        body: dict[str, Any] = {"dhanClientId": self._client_id.reveal(), "categories": list(categories),
                                "limit": max(1, min(50, limit))}
        if stock_list:
            body["stockList"] = stock_list
        return await self.call("POST", "/data/newsheadline", body)

    async def movers(self, segment: str, instruments: list[str], category: str, *, universe: str | None = None,
                     expiry: str | None = None, limit: int = 20) -> dict:
        body: dict[str, Any] = {"exchangeSegment": segment, "instrument": instruments, "category": category,
                                "limit": max(1, min(100, limit))}
        if universe:
            body["universe"] = universe
        if expiry:
            body["expiry"] = expiry
        return await self.call("POST", "/data/marketmovers", body)

    async def technical(self, security_id: str, segment: str, instrument: str, timeframe: str,
                        indicators: list[str]) -> dict:
        return await self.call("POST", "/data/technical", {
            "securityId": security_id, "exchangeSegment": segment, "instrument": instrument,
            "timeframe": timeframe, "indicators": indicators})

    async def expiry_list(self, underlying_id: int, segment: str) -> dict:
        return await self.call("POST", "/optionchain/expirylist",
                               {"UnderlyingScrip": int(underlying_id), "UnderlyingSeg": segment},
                               gate_key=(f"{segment}:{underlying_id}", "expirylist"))

    async def option_chain(self, underlying_id: int, segment: str, expiry: str) -> dict:
        return await self.call("POST", "/optionchain",
                               {"UnderlyingScrip": int(underlying_id), "UnderlyingSeg": segment, "Expiry": expiry},
                               gate_key=(f"{segment}:{underlying_id}", expiry))

    async def company_info(self, security_id: str, segment: str = "NSE_EQ",
                           metrics: tuple[str, ...] = ("CO", "RATIOS", "SHP")) -> dict:
        return await self.call("POST", "/data/companyinfo", {
            "securityId": security_id, "exchangeSegment": segment, "instrument": "EQUITY", "metrics": list(metrics)})
