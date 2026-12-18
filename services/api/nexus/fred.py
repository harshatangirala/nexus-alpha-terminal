"""Read-only FRED / ALFRED client (Federal Reserve Bank of St. Louis).

* Paths are allowlisted (series metadata, observations, vintage dates, releases) and checked before
  any I/O; the API key comes from ``FRED_API_KEY`` and is redacted from every error string.
* FRED asks clients to stay under 120 requests per minute; this client keeps to 100.
* Missing observations arrive as "." and are returned as ``None``, never as zero.
* Vintages: passing ``realtime_start == realtime_end == D`` returns the data as it was known on D (ALFRED).
"""
from __future__ import annotations

from typing import Any

import httpx

from .config import Secret
from .dhan.ratelimit import SlidingWindowLimiter
from .logsetup import redact

BASE = "https://api.stlouisfed.org/fred"
ALLOWED = frozenset({"series", "series/observations", "series/vintagedates", "release", "release/dates"})


class FredError(RuntimeError):
    pass


class FredClient:
    def __init__(self, api_key: Secret, *, transport: httpx.AsyncBaseTransport | None = None,
                 limiter: SlidingWindowLimiter | None = None, timeout: float = 15.0) -> None:
        self._key = api_key
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout,
                                       headers={"User-Agent": "nexus-terminal/0.1 (local, read-only)"})
        self.limiter = limiter or SlidingWindowLimiter(100, 60.0)
        self.calls = 0

    @property
    def configured(self) -> bool:
        return bool(self._key)

    async def get(self, path: str, **params: Any) -> dict:
        if path not in ALLOWED:
            raise ValueError(f"FRED path {path!r} is not on the read-only allowlist")
        if not self._key:
            raise FredError("FRED_API_KEY not configured")
        await self.limiter.acquire()
        self.calls += 1
        q = {k: v for k, v in params.items() if v is not None}
        q.update(api_key=self._key.reveal(), file_type="json")
        try:
            r = await self._http.get(f"{BASE}/{path}", params=q)
        except httpx.HTTPError as exc:
            raise FredError(redact(f"{type(exc).__name__}: {exc}", [self._key.reveal()])[:240]) from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200:
            msg = body.get("error_message") if isinstance(body, dict) else None
            raise FredError(redact(f"HTTP {r.status_code}: {msg or r.reason_phrase}", [self._key.reveal()])[:240])
        return body

    async def observations(self, series_id: str, *, start: str | None = None, vintage: str | None = None) -> list[tuple[str, float | None]]:
        body = await self.get("series/observations", series_id=series_id, observation_start=start,
                              realtime_start=vintage, realtime_end=vintage)
        out = []
        for o in body.get("observations", []):
            v = o.get("value")
            try:
                out.append((o["date"], None if v in (None, ".", "") else float(v)))
            except (KeyError, ValueError):
                continue
        return out

    async def series_info(self, series_id: str) -> dict:
        rows = (await self.get("series", series_id=series_id)).get("seriess", [])
        return rows[0] if rows else {}

    async def vintage_dates(self, series_id: str) -> list[str]:
        return list((await self.get("series/vintagedates", series_id=series_id)).get("vintage_dates", []))

    async def release_name(self, release_id: int) -> str | None:
        rows = (await self.get("release", release_id=release_id)).get("releases", [])
        return rows[0].get("name") if rows else None

    async def release_dates(self, release_id: int, start: str, end: str) -> list[str]:
        body = await self.get("release/dates", release_id=release_id, realtime_start=start, realtime_end=end,
                              include_release_dates_with_no_data="true", sort_order="asc", limit=100)
        return [d["date"] for d in body.get("release_dates", []) if "date" in d]

    async def aclose(self) -> None:
        await self._http.aclose()
