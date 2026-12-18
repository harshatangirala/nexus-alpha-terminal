"""Market-data providers behind one interface.

* :class:`DemoProvider`  - deterministic simulated market (DEMO mode).
* :class:`DhanLiveProvider` - Dhan read-only REST (+ optional India WebSocket stream).

Both report a capability registry with honest states (simulated / configured /
verified / unauthorized / degraded / unavailable). Coverage Dhan does not provide
(global indices, macro, US candles) is reported UNAVAILABLE - never invented.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time as _time
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from .catalog import InstrumentCatalog
from .config import Settings
from .contracts import (Capability, CapabilityState, CandleSeries, DataStatus, MacroItem, Mover, NewsItem,
                        OptionChainOut, Provenance, Quote, RibbonItem, SectorPerf)
from .demo import MACRO_DEMO, RIBBON_IDS, TIER_WEIGHT, DemoMarket, _z
from .dhan.budget import SocketBudget
from .dhan.codec import FeedPacket
from .dhan.feed import DhanGlobalFeed, DhanIndiaFeed
from .dhan.parse import (parse_candles, parse_company, parse_expiry_list, parse_movers, parse_news,
                         parse_option_chain, parse_quotes, parse_technical)
from .dhan.rest import DhanAuthError, DhanError, DhanNotEntitled, DhanRest
from .research import demo_company
from .options import (INDEX_UNDERLYINGS, UnderlyingSpec, build_chain, demo_rows, demo_strikes,
                      fallback_expiries)
from .sessions import IST, is_regular_open

log = logging.getLogger(__name__)

CAPABILITIES = (  # id, label, pro_only, documented limit
    ("quotes", "Quote snapshots (LTP/OHLC/full)", False, "<=1,000 instruments/request, 1 req/s"),
    ("stream_india", "India live feed (WebSocket)", False, "5 connections x 5,000 instruments"),
    ("candles_intraday", "Intraday candles 1/5/15/25/60m", False, "5 years, <=90 days/request"),
    ("candles_daily", "Daily candles", False, "since listing"),
    ("news", "News headlines + sentiment", True, "latest <=50 per call, no archive"),
    ("movers", "Market movers", True, "<=100 results"),
    ("technical", "Technical indicators (latest value)", True, "latest closed candle only"),
    ("company_info", "Company info snapshot", False, "latest snapshot only"),
    ("depth_20", "20-level depth (WebSocket)", False, "NSE EQ/F&O, 50 instruments/conn"),
    ("depth_200", "200-level depth (WebSocket)", True, "1 instrument/conn"),
    ("cas", "Closing auction feed", True, "closing session only"),
    ("option_chain", "Option chain + Greeks", False, "1 req/3s, 10 unique/8s"),
    ("us_stream", "US Global Stocks feed", False, "5 conn, 5,000 subs, 100/request"),
)
STAGE1_DEMO = {"quotes", "stream_india", "candles_intraday", "candles_daily", "news", "movers", "option_chain",
               "depth_20", "depth_200", "company_info", "cas", "us_stream"}


def _caps(provider: str, state_of: Callable[[str], CapabilityState], note_of: Callable[[str], str | None]) -> list[Capability]:
    return [Capability(id=cid, provider=provider, label=label, pro_only=pro, limit=limit, state=state_of(cid),
                       note=note_of(cid)) for cid, label, pro, limit in CAPABILITIES]


def unavailable(provider: str, now: datetime, note: str) -> Provenance:
    return Provenance(provider=provider, status=DataStatus.UNAVAILABLE, observed_at=now, note=note)


def option_lot(catalog: InstrumentCatalog, spec: UnderlyingSpec, expiry: str) -> tuple[int, str]:
    c = catalog.option_contract(spec.symbol, expiry)
    if c and c.get("lot"):
        return int(c["lot"]), "Dhan instrument master (per expiry)"
    return spec.default_lot, "default - instrument master not loaded, verify before use"


def option_underlyings(catalog: InstrumentCatalog) -> list[dict]:
    return [{"key": s.key, "symbol": s.symbol, "exchange": s.exchange, "step": s.step,
             "master_expiries": len(catalog.option_expiries(s.symbol))} for s in INDEX_UNDERLYINGS.values()]


def spec_for(key: str) -> UnderlyingSpec:
    try:
        return INDEX_UNDERLYINGS[key]
    except KeyError:
        raise KeyError(f"options are supported for index underlyings only: {sorted(INDEX_UNDERLYINGS)}") from None


def quote_batches(need: dict[str, list[int]], limit: int = 1000) -> list[dict[str, list[int]]]:
    """Split {segment: ids} into request bodies of at most `limit` instruments (Dhan's per-request cap)."""
    out: list[dict[str, list[int]]] = []
    cur: dict[str, list[int]] = {}
    n = 0
    for seg, ids in need.items():
        for sid in ids:
            if n == limit:
                out.append(cur)
                cur, n = {}, 0
            cur.setdefault(seg, []).append(sid)
            n += 1
    if cur:
        out.append(cur)
    return out


# =============================================================== DEMO
class DemoProvider:
    name = "demo"

    def __init__(self, catalog: InstrumentCatalog, clock: Callable[[], datetime]) -> None:
        self.catalog, self.clock = catalog, clock
        self.market = DemoMarket(catalog)

    async def start(self) -> None:  # nothing to connect
        return None

    async def stop(self) -> None:
        return None

    async def quotes(self, keys: list[str]) -> list[Quote]:
        now = self.clock()
        return [self.market.quote(k, now) for k in keys]

    async def candles(self, key: str, interval: str, days: int | None = None) -> CandleSeries:
        return self.market.candles(key, interval, self.clock(), days)

    async def news(self, limit: int = 50, keys: set[str] | None = None) -> list[NewsItem]:
        return self.market.news(self.clock(), limit, keys)

    async def movers(self, category: str, limit: int = 10) -> list[Mover]:
        return self.market.movers(self.clock(), category, limit)

    async def sectors(self) -> list[SectorPerf]:
        return self.market.sectors(self.clock())

    async def macro(self) -> list[MacroItem]:
        return self.market.macro(self.clock())

    async def ribbon(self) -> list[RibbonItem]:
        return self.market.ribbon(self.clock())

    def sim_clock(self) -> dict:
        now = self.clock()
        return {m: self.market.sim_time(m, now).isoformat(timespec="seconds") for m in ("IN", "US")}

    # ------------------------------------------------------------ options
    async def option_expiries(self, key: str) -> list[str]:
        spec = spec_for(key)
        now = self.clock()
        today = now.astimezone(IST).date().isoformat()
        master = [e for e in self.catalog.option_expiries(spec.symbol) if e >= today]
        return master[:8] if master else [d.isoformat() for d in fallback_expiries(spec, now)]

    async def option_chain(self, key: str, expiry: str, n: int = 20) -> OptionChainOut:
        spec = spec_for(key)
        now = self.clock()
        expiries = await self.option_expiries(key)
        if expiry not in expiries:
            raise ValueError(f"expiry {expiry} not in {expiries}")
        spot = self.market.quote(key, now).last or 1.0
        vix = self.market.quote("dhan:IDX_I:21", now).last
        contract = self.catalog.option_contract(spec.symbol, expiry)
        strikes = sorted(s for s in contract["strikes"] if abs(s - spot) <= 40 * spec.step) if contract else []
        strikes = strikes or demo_strikes(spec, spot)
        lot, lot_src = option_lot(self.catalog, spec, expiry)
        _d, minute, _f = self.market.sim_position("IN", now)
        exp_d = date.fromisoformat(expiry)
        rows = demo_rows(spec, exp_d, spot, vix, now, strikes, lot, minute // 5, _z)
        prov = Provenance(provider="demo", status=DataStatus.SIMULATED, observed_at=now,
                          note="Simulated prices, OI and IV. Expiries, strikes and lot size come from the public "
                               "instrument master when it is loaded.")
        return build_chain(key=key, symbol=spec.symbol, spot=spot, expiry=exp_d, expiries=expiries, rows=rows, now=now,
                           n=n, rate=0.06, div_yield=spec.div_yield, lot_size=lot, lot_source=lot_src, prov=prov)

    async def company(self, key: str) -> tuple[dict | None, Provenance]:
        inst = self.catalog.get(key)
        now = self.clock()
        q = self.market.quote(key, now)
        if inst is None or q.last is None:
            return None, unavailable("demo", now, "unknown instrument")
        return demo_company(inst.symbol, inst.sector, q.last, inst.size_tier, _z), Provenance(
            provider="demo", status=DataStatus.SIMULATED, observed_at=now,
            note="SIMULATED fundamentals generated for UI testing - not company data")

    async def technical(self, key: str) -> tuple[dict | None, str]:
        return None, "Dhan technical values (Pro, /data/technical) are shown in LIVE mode only"

    def capabilities(self) -> list[Capability]:
        return _caps("demo",
                     lambda c: CapabilityState.SIMULATED if c in STAGE1_DEMO else CapabilityState.UNAVAILABLE,
                     lambda c: "Simulated data" if c in STAGE1_DEMO else "Dhan values in LIVE mode only")

    def status(self) -> dict:
        return {"provider": "demo", "simulated_clock": self.sim_clock()}


# =============================================================== LIVE (read-only)
async def _same(q: Quote) -> Quote:
    return q


def token_expiry(token: str) -> datetime | None:
    """Read the ``exp`` claim of the JWT locally (no network, value never logged)."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return datetime.fromtimestamp(int(claims["exp"]), timezone.utc)
    except Exception:
        return None


class DhanLiveProvider:
    name = "dhan"
    QUOTE_TTL_S = 1.5
    QUOTE_SERVE_MAX_S = 120.0           # serve a cached quote up to this old while a refresh runs behind it
    HOT_TTL_S = 180.0                   # keys requested this recently are refreshed together in one call
    QUOTE_BATCH = 1000                  # documented maximum instruments per /marketfeed request
    INTRADAY_TTL_S = 30.0
    DAILY_TTL_S = 300.0
    FEED_TTL_S = 60.0

    def __init__(self, settings: Settings, catalog: InstrumentCatalog, clock: Callable[[], datetime],
                 rest: DhanRest | None = None, news_sink: Callable[[list[NewsItem]], None] | None = None,
                 budget: SocketBudget | None = None,
                 feed_factories: dict[str, Callable[..., object]] | None = None) -> None:
        self.settings, self.catalog, self.clock, self.news_sink = settings, catalog, clock, news_sink
        self.configured = settings.dhan_configured
        self.rest = rest or (DhanRest(settings.dhan_client_id, settings.dhan_access_token) if self.configured else None)
        self.budget = budget or SocketBudget()
        self._factories = {"india": DhanIndiaFeed, "us": DhanGlobalFeed, **(feed_factories or {})}
        self._state: dict[str, CapabilityState] = {
            c[0]: (CapabilityState.CONFIGURED if self.configured else CapabilityState.UNAVAILABLE) for c in CAPABILITIES}
        self._errors: dict[str, str] = {}
        if self.configured and not settings.dhan_us_stream:
            self._state["us_stream"] = CapabilityState.DOCUMENTED
            self._errors["us_stream"] = "off: set NEXUS_DHAN_US_STREAM=1 after confirming the Global Stocks entitlement"
        self._probes: dict[str, datetime] = {}
        self._quote_cache: dict[str, tuple[float, Quote]] = {}
        self._quote_lock = asyncio.Lock()
        self._hot: dict[str, float] = {}
        self._refresh_task: asyncio.Task | None = None
        self._chain_refresh: set[tuple] = set()
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._news: dict[str, NewsItem] = {}
        self.auth_failed = False
        self.feed: DhanIndiaFeed | None = None
        self.us_feed: DhanGlobalFeed | None = None
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self._stream_state: dict[str, dict] = {}
        self._us_state: dict[str, dict] = {}
        self.on_stream_quote: Callable[[Quote], None] | None = None

    # ---------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if not self.configured:
            return
        cid, tok = self.settings.dhan_client_id, self.settings.dhan_access_token
        if self.settings.dhan_stream and self.budget.acquire("india-feed"):
            self.feed = self._factories["india"](cid, tok, self._on_packets)  # type: ignore[assignment]
            self._tasks.append(asyncio.create_task(self.feed.run(self._stop), name="dhan-india-feed"))
        if self.settings.dhan_us_stream:
            if self.budget.acquire("us-feed"):
                self.us_feed = self._factories["us"](cid, tok, self._on_us_packets)  # type: ignore[assignment]
                self._tasks.append(asyncio.create_task(self.us_feed.run(self._stop), name="dhan-us-feed"))
            else:
                self._mark("us_stream", False, DhanError("no free WebSocket slot (Dhan allows 5 per client)"))
        self._tasks.append(asyncio.create_task(self._startup_probe(), name="dhan-startup-probe"))

    async def _startup_probe(self) -> None:
        """One read each of the Pro research endpoints at startup, so Data admin shows their real state."""
        await asyncio.sleep(2)
        probe = next((i.key for i in self.catalog.universe("IN_LARGECAP_CURATED")), None)
        if probe is None:
            return
        for call in (self.technical, self.company):
            try:
                await call(probe)
            except Exception:              # the probe must never take the provider down
                log.exception("startup probe failed")
        try:                               # warm the quote cache (incl. previous closes) for the default screens
            keys = [i.key for u in ("IN_LARGECAP_CURATED",) for i in self.catalog.universe(u)]
            keys += [k for _l, k in RIBBON_IDS if k.startswith("dhan:")]
            await self.quotes(keys)
        except Exception:
            log.exception("quote warm-up failed")

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        if self.rest:
            await self.rest.aclose()

    async def token_rotated(self) -> None:
        """A new access token is in the shared Secret: clear auth failures and move every socket onto it."""
        self.configured = self.settings.dhan_configured
        if self.configured and self.rest is None:
            self.rest = DhanRest(self.settings.dhan_client_id, self.settings.dhan_access_token)
        self.auth_failed = False
        for cid, st in list(self._state.items()):
            if st is CapabilityState.UNAUTHORIZED and "Auth" in (self._errors.get(cid) or "Auth"):
                self._state[cid] = CapabilityState.CONFIGURED
                self._errors.pop(cid, None)
        for name, feed in (("dhan-india-feed", self.feed), ("dhan-us-feed", self.us_feed)):
            if feed is None:
                continue
            if getattr(feed, "dead", False):
                feed.stopped_reason = None
                self._tasks.append(asyncio.create_task(feed.run(self._stop), name=name))
            else:
                await feed.reconnect()

    # ------------------------------------------------------------ helpers
    def _mark(self, cid: str, ok: bool, err: Exception | None = None) -> None:
        self._probes[cid] = self.clock()
        if ok:
            self._state[cid] = CapabilityState.VERIFIED
            self._errors.pop(cid, None)
            return
        self._errors[cid] = f"{type(err).__name__}: {err}"[:200]
        if isinstance(err, DhanAuthError):
            self.auth_failed = True
            self._state[cid] = CapabilityState.UNAUTHORIZED
        elif isinstance(err, DhanNotEntitled):
            self._state[cid] = CapabilityState.UNAUTHORIZED
        else:
            self._state[cid] = CapabilityState.DEGRADED

    def _usable(self) -> bool:
        return self.configured and self.rest is not None and not self.auth_failed

    def _market_open(self) -> dict[str, bool]:
        now = self.clock()
        return {"IN": is_regular_open("IN", now), "US": is_regular_open("US", now)}

    def _unavail_quote(self, key: str, note: str) -> Quote:
        inst = self.catalog.get(key)
        return Quote(key=key, symbol=inst.symbol if inst else key, currency=inst.currency if inst else "",
                     prov=unavailable("dhan", self.clock(), note))

    # ------------------------------------------------------------- quotes
    async def quotes(self, keys: list[str]) -> list[Quote]:
        now_m = _time.monotonic()
        result: dict[str, Quote] = {}
        need: dict[str, list[int]] = {}
        stale = False
        for k in keys:
            parts = k.split(":")
            if len(parts) != 3 or parts[0] != "dhan":
                result[k] = self._unavail_quote(k, "No licensed source configured for this instrument")
                continue
            if parts[1] == "INX_EQ":            # no REST quote for US: Global Stocks feed only
                hit = self._quote_cache.get(k)
                if hit:
                    result[k] = hit[1]
                elif self.us_feed is None:
                    result[k] = self._unavail_quote(k, self._errors.get("us_stream") or "US Global Stocks feed is off")
                else:
                    result[k] = self._unavail_quote(k, "Subscribed to the US feed - waiting for the first trade")
                continue
            if not self._usable():
                result[k] = self._unavail_quote(k, "Dhan credentials not configured" if not self.configured
                                                else "Dhan rejected the token - re-authenticate")
                continue
            self._hot[k] = now_m
            hit = self._quote_cache.get(k)
            if hit and now_m - hit[0] < self._quote_ttl():
                result[k] = hit[1]
            elif hit and now_m - hit[0] < self.QUOTE_SERVE_MAX_S:
                result[k] = hit[1]          # stale-while-revalidate: answer now (true observed_at), refresh behind
                stale = True
            else:
                need.setdefault(parts[1], []).append(int(parts[2]))
        if need and self.rest:
            # Dhan allows one quote request per 1.1 s. Callers queue here one at a time; whoever waited
            # re-checks the cache first, so concurrent panels share one upstream call instead of each paying 1.1 s.
            async with self._quote_lock:
                now_m = _time.monotonic()
                still = self._stale_hot(now_m)          # piggy-back every stale key on the same request
                for seg, ids in need.items():
                    for sid in ids:
                        hit = self._quote_cache.get(f"dhan:{seg}:{sid}")
                        if hit and now_m - hit[0] < self._quote_ttl():
                            result[hit[1].key] = hit[1]
                        elif sid not in still.get(seg, []):
                            still.setdefault(seg, []).append(sid)
                await self._fetch_quotes(still, result, now_m)
        elif stale:
            self._kick_refresh()
        return [result[k] for k in keys if k in result]

    def _stale_hot(self, now_m: float) -> dict[str, list[int]]:
        """Recently requested REST keys whose cached quote is older than the TTL."""
        cutoff, ttl = now_m - self.HOT_TTL_S, self._quote_ttl()
        self._hot = {k: t for k, t in self._hot.items() if t >= cutoff}
        out: dict[str, list[int]] = {}
        for k in self._hot:
            hit = self._quote_cache.get(k)
            if hit is None or now_m - hit[0] >= ttl:
                _p, seg, sid = k.split(":")
                out.setdefault(seg, []).append(int(sid))
        return out

    def _kick_refresh(self) -> None:
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.get_running_loop().create_task(self._refresh_stale(), name="quote-refresh")

    async def _refresh_stale(self) -> None:
        try:
            async with self._quote_lock:
                now_m = _time.monotonic()
                stale = self._stale_hot(now_m)
                if stale and self._usable():
                    await self._fetch_quotes(stale, {}, now_m)
        except Exception:
            log.exception("background quote refresh failed")

    def _quote_ttl(self) -> float:
        """Reuse window for REST quotes: short while India trades (the stream refreshes faster anyway), a minute when closed."""
        return self.QUOTE_TTL_S if self._market_open()["IN"] else 60.0

    def poll_interval(self) -> float:
        """Hub REST poll cadence: the configured interval in session, 30 s when both markets are closed."""
        return self.settings.quote_poll_s if any(self._market_open().values()) else 30.0

    async def _fetch_quotes(self, need: dict[str, list[int]], result: dict[str, Quote], now_m: float) -> None:
        if need and self.rest:
            # Dhan accepts at most 1,000 instruments per quote request; the rate limiter paces the batches.
            for batch in quote_batches(need, self.QUOTE_BATCH):
                if not self._usable():          # a 401 in an earlier batch: stop calling
                    break
                try:
                    payload = await self.rest.market_quote("quote", batch)
                    parsed = parse_quotes(payload, self.catalog, self.clock(), self._market_open())
                    # previous closes (after the bell) come from daily candles: fetch them concurrently
                    # (the data limiter paces them) instead of one after another
                    filled = await asyncio.gather(*[
                        self._with_prev_close(q) if q.prev_close is None and q.last is not None else _same(q) for q in parsed])
                    for q in filled:
                        self._quote_cache[q.key] = (now_m, q)
                        result[q.key] = q
                    self._mark("quotes", True)
                except DhanError as exc:
                    self._mark("quotes", False, exc)
                    for seg, ids in batch.items():
                        for sid in ids:
                            k = f"dhan:{seg}:{sid}"
                            result.setdefault(k, self._quote_cache.get(k, (0, self._unavail_quote(k, str(exc))))[1])

    async def _with_prev_close(self, q: Quote) -> Quote:
        """Fill an unknown previous close: stream prev-close packet first, else the close of the last daily
        candle dated before the quote's trade date (cached per instrument and trade date)."""
        prev = (self._stream_state.get(q.key) or {}).get("prev_close") or None
        if not prev:
            ts = q.prov.exchange_ts or q.prov.observed_at
            trade_day = ts.astimezone(IST).date()
            ck = ("prev_close", q.key, trade_day)
            hit = self._cache.get(ck)
            if hit:
                prev = hit[1]
            else:
                series = await self.candles(q.key, "D", 15)
                bars = [c for c in series.candles if datetime.fromtimestamp(c.t, timezone.utc).date() < trade_day]
                prev = bars[-1].c if bars else None
                if prev:
                    self._cache[ck] = (_time.monotonic(), prev)
        if not prev:
            return q
        chg = q.last - prev
        return q.model_copy(update={"prev_close": prev, "change": chg, "change_pct": chg / prev * 100})

    # ------------------------------------------------------------ candles
    async def candles(self, key: str, interval: str, days: int | None = None) -> CandleSeries:
        inst = self.catalog.get(key)
        now = self.clock()
        tzname = "America/New_York" if inst and inst.currency == "USD" else "Asia/Kolkata"
        empty = lambda note: CandleSeries(key=key, interval=interval, tz=tzname, candles=[],  # noqa: E731
                                          prov=unavailable("dhan", now, note))
        if inst is None or not key.startswith("dhan:") or inst.segment == "INX_EQ":
            return empty("Dhan documents no historical candles for this instrument (no licensed US history source configured)")
        if not self._usable():
            return empty("Dhan credentials not configured" if not self.configured else "token rejected")
        daily = interval == "D"
        cid = "candles_daily" if daily else "candles_intraday"
        ttl = self.DAILY_TTL_S if daily else self.INTRADAY_TTL_S
        ck = ("candles", key, interval, days)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < ttl:
            return hit[1]  # type: ignore[return-value]
        today = now.astimezone(IST).date()
        span = days or (520 if daily else {1: 3, 5: 10, 15: 30, 25: 40, 60: 70}.get(int(interval), 10))
        frm = today - timedelta(days=int(span * (1.45 if daily else 1.5)) + 2)
        if not daily:
            frm = max(frm, today - timedelta(days=89))     # documented 90-day window per request
        to = today + timedelta(days=1)                      # daily toDate is non-inclusive
        instrument = "INDEX" if inst.segment == "IDX_I" else "EQUITY"
        try:
            if daily:
                payload = await self.rest.historical(inst.security_id, inst.segment, instrument, frm.isoformat(), to.isoformat())
            else:
                payload = await self.rest.intraday(inst.security_id, inst.segment, instrument, int(interval),
                                                   frm.isoformat(), to.isoformat())
            self._mark(cid, True)
        except DhanError as exc:
            self._mark(cid, False, exc)
            return empty(str(exc))
        status = DataStatus.LIVE if self._market_open()["IN"] else DataStatus.CLOSED
        series = CandleSeries(key=key, interval=interval, tz=tzname, adjusted="unverified (see DHAN_CAPABILITIES)",
                              candles=parse_candles(payload, daily),
                              prov=Provenance(provider="dhan", status=status, observed_at=now))
        self._cache[ck] = (_time.monotonic(), series)
        return series

    # --------------------------------------------------- news / movers
    async def news(self, limit: int = 50, keys: set[str] | None = None) -> list[NewsItem]:
        if self._usable():
            hit = self._cache.get(("news",))
            if not hit or _time.monotonic() - hit[0] > self.FEED_TTL_S:
                try:
                    items = parse_news(await self.rest.news(50), self.catalog, self.clock())
                    for it in items:
                        self._news.setdefault(it.id, it)
                    self._cache[("news",)] = (_time.monotonic(), True)
                    self._mark("news", True)
                    if self.news_sink:
                        self.news_sink(items)
                except DhanError as exc:
                    self._mark("news", False, exc)
            # Scoped views: ask Dhan for those stocks' own headlines (documented stockList = security ids),
            # instead of only filtering the latest 50 market-wide items.
            sids = sorted({k.split(":")[2] for k in (keys or ()) if k.startswith(("dhan:NSE_EQ:", "dhan:BSE_EQ:"))})[:50]
            ck = ("news", tuple(sids))
            hit = self._cache.get(ck) if sids else None
            if sids and (not hit or _time.monotonic() - hit[0] > self.FEED_TTL_S):
                try:
                    items = parse_news(await self.rest.news(50, stock_list=sids), self.catalog, self.clock())
                    for it in items:
                        self._news.setdefault(it.id, it)
                    self._cache[ck] = (_time.monotonic(), True)
                    if self.news_sink:
                        self.news_sink(items)
                except DhanError as exc:
                    self._mark("news", False, exc)
        items = sorted(self._news.values(), key=lambda n: n.published_at or n.received_at, reverse=True)
        if keys is not None:
            items = [n for n in items if keys.intersection(n.instrument_keys)]
        return items[:limit]

    async def movers(self, category: str, limit: int = 10) -> list[Mover]:
        if not self._usable():
            return []
        now = self.clock()
        status = DataStatus.LIVE if self._market_open()["IN"] else DataStatus.CLOSED
        if category == "volume":   # documented TOP_VOLUME applies to F&O only -> rank our curated snapshot
            qs = [q for q in await self.quotes([i.key for i in self.catalog.universe("IN_LARGECAP_CURATED")])
                  if q.volume is not None]
            qs.sort(key=lambda q: -(q.volume or 0))
            return [Mover(key=q.key, symbol=q.symbol, name=(self.catalog.get(q.key).name if self.catalog.get(q.key) else q.symbol),
                          last=q.last, change_pct=q.change_pct, volume=q.volume,
                          prov=q.prov.model_copy(update={"note": "Ranked within curated large-cap universe"}))
                    for q in qs[:limit]]
        ck = ("movers", category)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < self.FEED_TTL_S:
            return hit[1][:limit]  # type: ignore[index]
        try:
            payload = await self.rest.movers("NSE_EQ", ["EQUITY"],
                                             "PRICE_LOSERS" if category == "losers" else "PRICE_GAINERS",
                                             universe="NIFTY_50", limit=max(limit, 10))
            rows = parse_movers(payload, self.catalog, now, status)
            self._cache[ck] = (_time.monotonic(), rows)
            self._mark("movers", True)
            return rows[:limit]
        except DhanError as exc:
            self._mark("movers", False, exc)
            return []

    async def sectors(self) -> list[SectorPerf]:
        uni = self.catalog.universe("IN_LARGECAP_CURATED")
        qs = {q.key: q for q in await self.quotes([i.key for i in uni])}
        now = self.clock()
        groups: dict[str, list] = {}
        for inst in uni:
            groups.setdefault(inst.sector or "Other", []).append((inst, qs.get(inst.key)))
        out = []
        for sector, members in groups.items():
            cov = [(i, q) for i, q in members if q is not None and q.change_pct is not None]
            w = sum(TIER_WEIGHT.get(i.size_tier or 0, 1.0) for i, _ in cov)
            chg = sum(TIER_WEIGHT.get(i.size_tier or 0, 1.0) * q.change_pct for i, q in cov) / w if w else None
            st = cov[0][1].prov.status if cov else DataStatus.UNAVAILABLE
            out.append(SectorPerf(sector=sector, change_pct=chg, weight=w or 0.0, members=len(members), covered=len(cov),
                                  leaders=[q.symbol for _, q in sorted(cov, key=lambda t: -abs(t[1].change_pct))[:3]],
                                  prov=Provenance(provider="dhan", status=st, observed_at=now,
                                                  note="Curated large-cap universe and sector tags")))
        out.sort(key=lambda s: -s.weight)
        return out

    async def macro(self) -> list[MacroItem]:
        now = self.clock()
        return [MacroItem(id=sid, label=label, value=None, unit=unit,
                          prov=unavailable("none", now, "No licensed source configured"),
                          source_note="Add FRED_API_KEY to .env for FRED end-of-day values") for sid, label, _b, unit, _s, _k in MACRO_DEMO]

    async def ribbon(self) -> list[RibbonItem]:
        dhan_keys = [k for _l, k in RIBBON_IDS if k.startswith("dhan:")]
        qs = {q.key: q for q in await self.quotes(dhan_keys)}
        now = self.clock()
        out = []
        for label, key in RIBBON_IDS:
            q = qs.get(key)
            if q is None:
                out.append(RibbonItem(id=key, label=label, key=None, unit="%" if key.endswith("US10Y") else "",
                                      prov=unavailable("none", now, "N/A - no licensed source configured")))
            else:
                out.append(RibbonItem(id=key, label=label, key=key, value=q.last, change_pct=q.change_pct, prov=q.prov))
        return out

    # ------------------------------------------------------------ options
    async def option_expiries(self, key: str) -> list[str]:
        spec = spec_for(key)
        today = self.clock().astimezone(IST).date().isoformat()
        master = [e for e in self.catalog.option_expiries(spec.symbol) if e >= today][:8]
        if not self._usable():
            return master
        ck = ("expiries", key)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < 600:
            return hit[1]  # type: ignore[return-value]
        try:
            exps = [e for e in parse_expiry_list(await self.rest.expiry_list(int(key.split(":")[2]), "IDX_I")) if e >= today]
            self._cache[ck] = (_time.monotonic(), exps)
            self._mark("option_chain", True)
            return exps
        except DhanError as exc:
            self._mark("option_chain", False, exc)
            return master

    async def option_chain(self, key: str, expiry: str, n: int = 20) -> OptionChainOut:
        spec = spec_for(key)
        now = self.clock()
        exp_d = date.fromisoformat(expiry)
        lot, lot_src = option_lot(self.catalog, spec, expiry)

        def empty(note: str) -> OptionChainOut:
            return build_chain(key=key, symbol=spec.symbol, spot=None, expiry=exp_d, expiries=[], rows=[], now=now, n=n,
                               rate=self.settings.options_rate, div_yield=spec.div_yield, lot_size=lot,
                               lot_source=lot_src, prov=unavailable("dhan", now, note))

        if not self._usable():
            return empty("Dhan credentials not configured" if not self.configured else "token rejected")
        ck = ("chain", key, expiry)
        hit = self._cache.get(ck)
        age = _time.monotonic() - hit[0] if hit else None
        if hit and age is not None and age < 3.5:
            payload = hit[1]
        elif hit and age is not None and age < 30:      # answer now, refresh behind (Dhan: 1 chain call / 3 s)
            payload = hit[1]
            if ck not in self._chain_refresh:
                self._chain_refresh.add(ck)

                async def refresh() -> None:
                    try:
                        self._cache[ck] = (_time.monotonic(), await self.rest.option_chain(int(key.split(":")[2]), "IDX_I", expiry))
                        self._mark("option_chain", True)
                    except DhanError as exc:
                        self._mark("option_chain", False, exc)
                    finally:
                        self._chain_refresh.discard(ck)
                asyncio.get_running_loop().create_task(refresh())
        else:
            try:
                payload = await self.rest.option_chain(int(key.split(":")[2]), "IDX_I", expiry)
                self._cache[ck] = (_time.monotonic(), payload)
                self._mark("option_chain", True)
            except DhanError as exc:
                self._mark("option_chain", False, exc)
                return empty(str(exc))
        spot, rows = parse_option_chain(payload)  # type: ignore[arg-type]
        status = DataStatus.LIVE if self._market_open()["IN"] else DataStatus.CLOSED
        served_age = age if (age is not None and age < 30) else 0.0     # cached answers keep their true age
        return build_chain(key=key, symbol=spec.symbol, spot=spot, expiry=exp_d, expiries=await self.option_expiries(key),
                           rows=rows, now=now, n=n, rate=self.settings.options_rate, div_yield=spec.div_yield,
                           lot_size=lot, lot_source=lot_src,
                           prov=Provenance(provider="dhan", status=status, observed_at=now - timedelta(seconds=served_age)))

    # ----------------------------------------------------- research data
    TECH_INDICATORS = ["SMA_20", "SMA_50", "SMA_200", "EMA_20", "EMA_50", "RSI_14", "MACD_HIST", "ATR_14", "ADX_14"]

    async def technical(self, key: str) -> tuple[dict | None, str]:
        inst = self.catalog.get(key)
        if inst is None or inst.segment not in ("NSE_EQ", "IDX_I"):
            return None, "Dhan technical data is documented for NSE equities and indices only"
        if not self._usable():
            return None, "Dhan credentials not configured" if not self.configured else "token rejected"
        basis = "Dhan /data/technical, daily timeframe, latest closed candle"
        ck = ("technical", key)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < 60:
            return hit[1], basis  # type: ignore[return-value]
        try:
            vals = parse_technical(await self.rest.technical(inst.security_id, inst.segment,
                                                             "INDEX" if inst.segment == "IDX_I" else "EQUITY", "D",
                                                             self.TECH_INDICATORS))
            self._cache[ck] = (_time.monotonic(), vals)
            self._mark("technical", True)
            return vals, basis
        except DhanError as exc:
            self._mark("technical", False, exc)
            return None, str(exc)

    async def company(self, key: str) -> tuple[dict | None, Provenance]:
        inst = self.catalog.get(key)
        now = self.clock()
        if inst is None:
            return None, unavailable("dhan", now, "unknown instrument")
        if not self._usable():
            return None, unavailable("dhan", now, "Dhan credentials not configured" if not self.configured else "token rejected")
        ck = ("company", key)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < 6 * 3600:
            return hit[1]  # type: ignore[return-value]
        try:
            data = parse_company(await self.rest.company_info(inst.security_id, inst.segment))
            res = (data, Provenance(provider="dhan", status=DataStatus.LIVE, observed_at=now,
                                    note="Latest snapshot from Dhan company info; no history"))
            self._cache[ck] = (_time.monotonic(), res)
            self._mark("company_info", True)
            return res
        except DhanError as exc:
            self._mark("company_info", False, exc)
            return None, unavailable("dhan", now, str(exc))

    # ------------------------------------------------------------- stream
    async def sync_stream(self, keys: set[str]) -> None:
        """Keep the India and US WebSocket subscriptions equal to the hub's active keys."""
        if self.auth_failed:
            return
        for feed, segments in ((self.feed, ("NSE_EQ", "BSE_EQ", "IDX_I", "NSE_FNO", "BSE_FNO")), (self.us_feed, ("INX_EQ",))):
            if feed is None or feed.state == "stopped" and feed.stopped_reason:
                continue
            want = {(k.split(":")[1], k.split(":")[2]) for k in keys
                    if k.startswith("dhan:") and k.split(":")[1] in segments}
            want = set(sorted(want)[:feed.max_instruments])
            have = set(feed.subscriptions())
            if have - want:
                await feed.unsubscribe(sorted(have - want))
            if want - have:
                await feed.subscribe(sorted(want - have), "quote")

    def _on_us_packets(self, packets: list[FeedPacket]) -> None:
        """US Global Stocks packets -> quotes. Reference packets (prev close, 52-week, circuit) arrive once
        per subscription; zero-filled ones (security id 0) mean "no data yet" and are ignored."""
        now = self.clock()
        open_us = is_regular_open("US", now)
        for p in packets:
            if p.kind == "error":
                reason = p.fields.get("reason")
                err_cls = DhanAuthError if reason in (807, 808, 809) else DhanNotEntitled if reason == 806 else DhanError
                self._mark("us_stream", False, err_cls(f"US feed error {reason}"))
                continue
            if p.kind not in ("trade", "ohlc", "prev_close", "week52") or not p.security_id:
                continue
            key = f"dhan:INX_EQ:{p.security_id}"
            s = self._us_state.setdefault(key, {})
            if p.kind == "trade":
                s.update(ltp=p.fields["ltp"], volume=p.fields["volume"], ltt=p.fields["ltt"])
            elif p.kind == "ohlc":
                s.update(open=p.fields["open"], high=p.fields["high"], low=p.fields["low"])
            elif p.kind == "prev_close":
                s["prev_close"] = p.fields["prev_close"]
            else:
                s.update(high_52w=p.fields["high"], low_52w=p.fields["low"])
            if not s.get("ltp"):
                continue
            inst = self.catalog.get(key)
            last = round(float(s["ltp"]), 4)
            prev = round(float(s["prev_close"]), 4) if s.get("prev_close") else None
            chg = last - prev if prev else None
            q = Quote(key=key, symbol=inst.symbol if inst else str(p.security_id), currency="USD", last=last,
                      prev_close=prev, change=chg, change_pct=(chg / prev * 100) if prev and chg is not None else None,
                      open=s.get("open") or None, high=s.get("high") or None, low=s.get("low") or None,
                      volume=s.get("volume"),
                      prov=Provenance(provider="dhan", status=DataStatus.LIVE if open_us else DataStatus.CLOSED,
                                      observed_at=now, note="US Global Stocks feed"))
            self._quote_cache[key] = (_time.monotonic(), q)
            self._state["us_stream"] = CapabilityState.VERIFIED
            self._errors.pop("us_stream", None)
            if self.on_stream_quote:
                self.on_stream_quote(q)

    def _on_packets(self, packets: list[FeedPacket]) -> None:
        now = self.clock()
        open_in = is_regular_open("IN", now)
        for p in packets:
            if p.kind == "oi":                      # derivatives: open interest arrives in its own packet
                self._stream_state.setdefault(f"dhan:{p.segment}:{p.security_id}", {})["oi"] = p.fields.get("oi")
                continue
            if p.kind not in ("ticker", "quote", "prev_close", "full"):
                if p.kind == "disconnect":
                    self._mark("stream_india", False, DhanError(f"server disconnect {p.fields.get('reason')}"))
                continue
            key = f"dhan:{p.segment}:{p.security_id}"
            s = self._stream_state.setdefault(key, {})
            s.update({k: v for k, v in p.fields.items() if k != "depth"})
            if p.kind == "prev_close" or s.get("ltp") is None:
                continue
            inst = self.catalog.get(key)
            prev = s.get("prev_close") or None
            last = float(s["ltp"])
            chg = last - prev if prev else None
            q = Quote(key=key, symbol=inst.symbol if inst else str(p.security_id), currency="INR", last=last,
                      prev_close=prev, change=chg, change_pct=(chg / prev * 100) if prev and chg is not None else None,
                      open=s.get("open") or None, high=s.get("high") or None, low=s.get("low") or None,
                      volume=s.get("volume"),
                      prov=Provenance(provider="dhan", status=DataStatus.LIVE if open_in else DataStatus.CLOSED,
                                      observed_at=now, note="stream"))
            self._quote_cache[key] = (_time.monotonic(), q)
            self._state["stream_india"] = CapabilityState.VERIFIED
            if self.on_stream_quote:
                self.on_stream_quote(q)

    # ------------------------------------------------------------ status
    def capabilities(self) -> list[Capability]:
        caps = _caps("dhan", lambda c: self._state[c], lambda c: self._errors.get(c))
        return [c.model_copy(update={"last_probe": self._probes.get(c.id)}) for c in caps]

    def status(self) -> dict:
        exp = token_expiry(self.settings.dhan_access_token.reveal()) if self.configured else None
        return {"provider": "dhan", "configured": self.configured, "auth_failed": self.auth_failed,
                "token_expires_at": exp.isoformat() if exp else None,
                "rate_limits": self.rest.limits.usage() if self.rest else None,
                "stream": self.feed.status() if self.feed else {"state": "disabled"},
                "us_stream": self.us_feed.status() if self.us_feed else {"state": "disabled"},
                "sockets": self.budget.status()}
