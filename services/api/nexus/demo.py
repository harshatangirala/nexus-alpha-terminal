"""Deterministic simulated market used in DEMO mode.

Everything is a pure function of (instrument key, simulated trading day, minute),
seeded with BLAKE2 hashes, so the same wall-clock time always yields the same
quotes, candles and headlines. Nothing here is market data:
every object is labelled ``SIMULATED`` and the provider is ``demo``.

Model (see docs/QUANT_METHODS.md):
* daily log-returns  r = sd * (rho * z_market + sqrt(1 - rho^2) * z_idio)  (+ optional mean reversion)
* overnight gap: open = prev_close * exp(0.25 * sd * z_gap)
* intraday: Brownian bridge from open to close on 1-minute steps with the same market/idio mix
* simulated session clock replays the previous weekday's session, looping it
  (375 min India, 390 min US) on wall-clock minutes - simulated time is always in the past
"""
from __future__ import annotations

import math
import random
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import blake2b
from zoneinfo import ZoneInfo

import numpy as np

from .catalog import InstrumentCatalog
from .contracts import (Candle, CandleSeries, DataStatus, Instrument, MacroItem, Mover, NewsItem,
                        Provenance, Quote, RibbonItem, SectorPerf)
from .sessions import ET, IST

START = date(2021, 1, 4)
END = date(2027, 12, 31)
REF_DAY = date(2026, 11, 20)       # close(REF_DAY) == demo_base, keeps "today" near realistic levels
DAILY_CONSISTENT_DAYS = 60         # daily H/L come from the intraday path for these most recent days
INTRADAY_DEFAULT_DAYS = {1: 2, 5: 7, 15: 20, 25: 25, 60: 45}
DAILY_DEFAULT_DAYS = 520
TIER_WEIGHT = {5: 5.0, 4: 4.0, 3: 3.0, 2: 2.0, 1: 1.0}
TIER_VOLUME = {5: 9e6, 4: 6e6, 3: 4e6, 2: 2.5e6, 1: 1.5e6}
NOTE = "Simulated demo data - not market data"


@dataclass(frozen=True)
class SimSession:
    market: str
    tz: ZoneInfo
    open: time
    minutes: int


SESSIONS = {"IN": SimSession("IN", IST, time(9, 15), 375), "US": SimSession("US", ET, time(9, 30), 390)}

# Demo-only instruments outside Dhan coverage (ribbon/global panel). Never shown in LIVE mode.
GLOBAL_DEMO = (  # id, name, base, sigma, rho
    ("SPX", "S&P 500", 6800.0, 0.16, 0.95), ("IXIC", "NASDAQ Composite", 23000.0, 0.21, 0.95),
    ("DJI", "Dow Jones Industrial", 47000.0, 0.15, 0.90), ("VIX", "CBOE VIX", 16.0, 0.85, -0.80),
)
MACRO_DEMO = (  # id, label, base, unit, sigma, kappa(daily mean reversion)
    ("USDINR", "USD/INR", 88.2, "INR", 0.05, 0.01), ("US10Y", "US 10Y Treasury", 4.10, "%", 0.12, 0.02),
    ("BRENT", "Brent crude", 64.0, "USD/bbl", 0.32, 0.01), ("GOLD", "Gold", 4100.0, "USD/oz", 0.18, 0.0),
)
RIBBON_IDS = (
    ("NIFTY 50", "dhan:IDX_I:13"), ("SENSEX", "dhan:IDX_I:51"), ("BANK NIFTY", "dhan:IDX_I:25"),
    ("INDIA VIX", "dhan:IDX_I:21"), ("S&P 500", "demo:GLOBAL:SPX"), ("NASDAQ", "demo:GLOBAL:IXIC"),
    ("DOW", "demo:GLOBAL:DJI"), ("VIX", "demo:GLOBAL:VIX"), ("USD/INR", "demo:MACRO:USDINR"),
    ("GOLD", "demo:MACRO:GOLD"), ("BRENT", "demo:MACRO:BRENT"), ("US 10Y", "demo:MACRO:US10Y"),
)


def _seed(*parts: object) -> int:
    return int.from_bytes(blake2b("|".join(map(str, parts)).encode(), digest_size=8).digest(), "big")


def _z(*parts: object) -> float:
    """Deterministic standard normal (Box-Muller on a hash)."""
    h = blake2b("|".join(map(str, parts)).encode(), digest_size=16).digest()
    u1 = (int.from_bytes(h[:8], "big") + 1) / (2**64 + 2)
    u2 = int.from_bytes(h[8:], "big") / 2**64
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


@dataclass
class DayPath:
    L: np.ndarray           # log price at minute boundaries (minutes + 1)
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray | None


def register_demo_instruments(catalog: InstrumentCatalog) -> None:
    for sid, name, base, _s, _r in GLOBAL_DEMO:
        catalog.add(Instrument(key=f"demo:GLOBAL:{sid}", provider="demo", segment="GLOBAL", security_id=sid,
                               symbol=sid, name=f"{name} (simulated)", exchange="INDEX",
                               instrument_type="INDEX", currency="USD", universe="DEMO_GLOBAL"), base)
    for sid, label, base, unit, _s, _k in MACRO_DEMO:
        catalog.add(Instrument(key=f"demo:MACRO:{sid}", provider="demo", segment="MACRO", security_id=sid,
                               symbol=sid, name=f"{label} (simulated)", exchange="MACRO",
                               instrument_type="MACRO", currency=unit, universe="DEMO_MACRO"), base)


class DemoMarket:
    def __init__(self, catalog: InstrumentCatalog) -> None:
        self.catalog = catalog
        self.days = [START + timedelta(days=i) for i in range((END - START).days + 1)
                     if (START + timedelta(days=i)).weekday() < 5]
        self._day_index = {d: i for i, d in enumerate(self.days)}
        self._ref_idx = self._day_index[REF_DAY]
        self._daily: dict[str, tuple[list[float], list[float]]] = {}
        self._mkt_minutes: dict[tuple[str, date], np.ndarray] = {}
        self._mkt_daily: dict[str, np.ndarray] = {}
        self._paths: OrderedDict[tuple[str, date], DayPath] = OrderedDict()
        self._summaries: dict[tuple[str, date], tuple[float, float, float, float, float | None]] = {}
        self._global = {g[0]: g for g in GLOBAL_DEMO}
        self._macro = {m[0]: m for m in MACRO_DEMO}

    # ------------------------------------------------------------ parameters
    def market_of(self, inst: Instrument) -> str:
        return "US" if inst.currency == "USD" or inst.segment in ("GLOBAL", "MACRO") else "IN"

    def _params(self, inst: Instrument) -> tuple[float, float, float]:
        """(annual sigma, correlation with market factor, daily mean reversion)."""
        if inst.segment == "GLOBAL":
            g = self._global[inst.security_id]
            return g[3], g[4], 0.04 if inst.security_id == "VIX" else 0.0
        if inst.segment == "MACRO":
            m = self._macro[inst.security_id]
            return m[4], 0.0, m[5]
        if inst.symbol == "INDIA VIX":
            return 0.85, -0.80, 0.04
        if inst.instrument_type == "INDEX":
            return 0.15, 0.97, 0.0
        if inst.instrument_type == "ETF":
            return 0.17, 0.92, 0.0
        return 0.30, 0.55, 0.0

    def _base(self, inst: Instrument) -> float:
        return self.catalog.demo_base(inst.key) or 100.0

    # ----------------------------------------------------------- daily model
    def _daily_series(self, inst: Instrument) -> tuple[list[float], list[float]]:
        cached = self._daily.get(inst.key)
        if cached:
            return cached
        sigma, rho, kappa = self._params(inst)
        sd, mkt, idio = sigma / math.sqrt(252), self.market_of(inst), math.sqrt(max(0.0, 1 - rho * rho))
        n = len(self.days)
        if mkt not in self._mkt_daily:     # one deterministic market-factor stream per market
            self._mkt_daily[mkt] = np.random.default_rng(_seed("MKT", mkt, "daily")).standard_normal(n)
        own = np.random.default_rng(_seed(inst.key, "daily")).standard_normal((2, n))
        r = sd * (rho * self._mkt_daily[mkt] + idio * own[0])
        if kappa:
            xs = np.empty(n)
            x = 0.0
            for t in range(n):                  # mean-reverting (VIX, macro)
                x = x - kappa * x + r[t]
                xs[t] = x
        else:
            xs = np.cumsum(r)
        closes_a = self._base(inst) * np.exp(xs - xs[self._ref_idx])
        opens_a = np.empty(n)
        opens_a[0] = closes_a[0]
        opens_a[1:] = closes_a[:-1] * np.exp(0.25 * sd * own[1][1:])
        opens, closes = opens_a.tolist(), closes_a.tolist()
        self._daily[inst.key] = (opens, closes)
        return opens, closes

    # -------------------------------------------------------- intraday model
    def _market_minutes(self, market: str, d: date) -> np.ndarray:
        k = (market, d)
        if k not in self._mkt_minutes:
            rng = np.random.default_rng(_seed("MKT", market, d, "m"))
            self._mkt_minutes[k] = rng.standard_normal(SESSIONS[market].minutes)
        return self._mkt_minutes[k]

    def path(self, inst: Instrument, d: date) -> DayPath:
        k = (inst.key, d)
        if k in self._paths:
            self._paths.move_to_end(k)
            return self._paths[k]
        p = self._build_path(inst, d)
        self._paths[k] = p
        if len(self._paths) > 1500:
            self._paths.popitem(last=False)
        return p

    def day_summary(self, inst: Instrument, d: date) -> tuple[float, float, float, float, float | None]:
        """(open, high, low, close, volume) of a completed simulated day; cached without keeping the path."""
        k = (inst.key, d)
        hit = self._summaries.get(k)
        if hit is None:
            p = self._paths.get(k) or self._build_path(inst, d)
            hit = (float(p.o[0]), float(p.h.max()), float(p.l.min()), float(p.c[-1]),
                   float(p.v.sum()) if p.v is not None else None)
            self._summaries[k] = hit
        return hit

    def _build_path(self, inst: Instrument, d: date) -> DayPath:
        """Vectorised Brownian bridge from the day's open to its close on 1-minute steps."""
        opens, closes = self._daily_series(inst)
        i = self._day_index[d]
        market = self.market_of(inst)
        n = SESSIONS[market].minutes
        sigma, rho, _ = self._params(inst)
        smin, idio = sigma / math.sqrt(252 * n), math.sqrt(max(0.0, 1 - rho * rho))
        zm = self._market_minutes(market, d)
        eps = smin * (rho * zm + idio * np.random.default_rng(_seed(inst.key, d, "m")).standard_normal(n))
        w = np.concatenate(([0.0], np.cumsum(eps)))
        frac = np.arange(n + 1) / n
        lo, lc = math.log(opens[i]), math.log(closes[i])
        L = lo + frac * (lc - lo) + (w - frac * w[-1])
        px = np.exp(L)
        o, c = px[:-1].copy(), px[1:].copy()
        wick = np.abs(np.random.default_rng(_seed(inst.key, d, "w")).standard_normal((2, n))) * smin * 0.6
        h = np.maximum(o, c) * np.exp(wick[0])
        lw = np.minimum(o, c) * np.exp(-wick[1])
        vol = None
        if inst.instrument_type in ("EQUITY", "ETF"):
            base_v = TIER_VOLUME.get(inst.size_tier or 0, 1e6) * (4 if market == "US" else 1)
            day_v = base_v * math.exp(0.35 * _z(inst.key, d, "vol"))
            shape = 1 + 1.8 * ((2 * np.arange(n) / n) - 1) ** 2            # U-shaped intraday volume profile
            wts = shape * np.exp(0.45 * np.random.default_rng(_seed(inst.key, d, "v")).standard_normal(n))
            vol = day_v * wts / wts.sum()
        return DayPath(L, o, h, lw, c, vol)

    # ------------------------------------------------------------ sim clock
    def sim_position(self, market: str, now: datetime) -> tuple[date, int, float]:
        """Replay of the PREVIOUS weekday's simulated session, so simulated timestamps
        are always in the past; the session loops on wall-clock minutes."""
        s = SESSIONS[market]
        d = min(now.astimezone(s.tz).date() - timedelta(days=1), END)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        epoch = now.timestamp()
        return d, int(epoch // 60) % s.minutes, (epoch % 60) / 60.0

    def sim_time(self, market: str, now: datetime) -> datetime:
        d, m, frac = self.sim_position(market, now)
        s = SESSIONS[market]
        return datetime.combine(d, s.open, s.tz) + timedelta(minutes=m + frac)

    def _bar_epoch(self, market: str, d: date, minute: int) -> int:
        s = SESSIONS[market]
        return int((datetime.combine(d, s.open, s.tz) + timedelta(minutes=minute)).timestamp())

    def _prev_day(self, d: date) -> date | None:
        i = self._day_index.get(d, 0)
        return self.days[i - 1] if i > 0 else None

    # ---------------------------------------------------------------- quote
    def quote(self, key: str, now: datetime) -> Quote:
        inst = self.catalog.get(key)
        if inst is None:
            return Quote(key=key, symbol=key, currency="", prov=Provenance(
                provider="demo", status=DataStatus.UNAVAILABLE, observed_at=now, note="unknown instrument"))
        market = self.market_of(inst)
        d, m, frac = self.sim_position(market, now)
        p = self.path(inst, d)
        sigma, _, _ = self._params(inst)
        smin = sigma / math.sqrt(252 * SESSIONS[market].minutes)
        lv = p.L[m] + (p.L[m + 1] - p.L[m]) * frac + smin * 0.15 * _z(key, d, m, int(frac * 60))
        last = math.exp(lv)
        hi = max(float(p.h[:m].max()) if m else float(p.o[0]), float(p.o[m]), last)
        lo = min(float(p.l[:m].min()) if m else float(p.o[0]), float(p.o[m]), last)
        vol = None if p.v is None else int(float(p.v[:m].sum()) + float(p.v[m]) * frac)
        opens, closes = self._daily_series(inst)
        prev = closes[self._day_index[d] - 1] if self._day_index[d] > 0 else None
        chg = (last - prev) if prev else None
        return Quote(key=key, symbol=inst.symbol, currency=inst.currency, last=round(last, 4), prev_close=prev,
                     change=chg, change_pct=(chg / prev * 100) if prev and chg is not None else None,
                     open=float(p.o[0]), high=hi, low=lo, volume=vol,
                     prov=Provenance(provider="demo", status=DataStatus.SIMULATED, observed_at=now,
                                     exchange_ts=self.sim_time(market, now).astimezone(timezone.utc), note=NOTE))

    # -------------------------------------------------------------- candles
    def candles(self, key: str, interval: str, now: datetime, days: int | None = None) -> CandleSeries:
        inst = self.catalog.get(key)
        if inst is None:
            raise KeyError(key)
        market = self.market_of(inst)
        tzname = str(SESSIONS[market].tz)
        d_now, m_now, frac = self.sim_position(market, now)
        q = self.quote(key, now)
        idx_now = self._day_index[d_now]
        prov = Provenance(provider="demo", status=DataStatus.SIMULATED, observed_at=now, note=NOTE)
        if interval == "D":
            n_days = min(days or DAILY_DEFAULT_DAYS, idx_now + 1)
            opens, closes = self._daily_series(inst)
            sigma, _, _ = self._params(inst)
            sd = sigma / math.sqrt(252)
            out: list[Candle] = []
            for i in range(idx_now - n_days + 1, idx_now + 1):
                d = self.days[i]
                t = int(datetime.combine(d, time(0), timezone.utc).timestamp())
                if i == idx_now:
                    out.append(Candle(t=t, o=opens[i], h=q.high or q.last, l=q.low or q.last, c=q.last,
                                      v=q.volume))
                elif idx_now - i < DAILY_CONSISTENT_DAYS:
                    o, h, lw, c, v = self.day_summary(inst, d)
                    out.append(Candle(t=t, o=o, h=h, l=lw, c=c, v=v))
                else:
                    o, c = opens[i], closes[i]
                    h = max(o, c) * math.exp(abs(_z(key, d, "hh")) * sd * 0.5)
                    lw = min(o, c) * math.exp(-abs(_z(key, d, "ll")) * sd * 0.5)
                    v = TIER_VOLUME.get(inst.size_tier or 0, 1e6) * math.exp(0.35 * _z(key, d, "vol")) \
                        if inst.instrument_type in ("EQUITY", "ETF") else None
                    out.append(Candle(t=t, o=o, h=h, l=lw, c=c, v=v))
            return CandleSeries(key=key, interval="D", tz=tzname, adjusted="n/a (simulated)", candles=out, prov=prov)

        k = int(interval)
        if k not in INTRADAY_DEFAULT_DAYS:
            raise ValueError("interval must be one of 1, 5, 15, 25, 60 or D")
        n_days = min(days or INTRADAY_DEFAULT_DAYS[k], idx_now + 1, 60)
        out = []
        for i in range(idx_now - n_days + 1, idx_now + 1):
            d = self.days[i]
            p = self.path(inst, d)
            last_min = m_now if i == idx_now else len(p.o) - 1
            for b0 in range(0, last_min + 1, k):
                b1 = min(b0 + k - 1, last_min)
                o, h, lw, c = float(p.o[b0]), float(p.h[b0:b1 + 1].max()), float(p.l[b0:b1 + 1].min()), float(p.c[b1])
                v = float(p.v[b0:b1 + 1].sum()) if p.v is not None else None
                if i == idx_now and b1 == m_now:     # in-progress bar: completed minutes + current tick only
                    c = q.last or c
                    h = max(float(p.h[b0:m_now].max()) if m_now > b0 else c, float(p.o[m_now]), c)
                    lw = min(float(p.l[b0:m_now].min()) if m_now > b0 else c, float(p.o[m_now]), c)
                    if p.v is not None:
                        v = float(p.v[b0:m_now].sum()) + float(p.v[m_now]) * frac
                out.append(Candle(t=self._bar_epoch(self.market_of(inst), d, b0), o=o, h=h, l=lw, c=c, v=v))
        return CandleSeries(key=key, interval=str(k), tz=tzname, adjusted="n/a (simulated)", candles=out, prov=prov)

    # --------------------------------------------------- derived/aggregates
    def universe_quotes(self, now: datetime, universe: str = "IN_LARGECAP_CURATED") -> list[Quote]:
        return [self.quote(i.key, now) for i in self.catalog.universe(universe)]

    def movers(self, now: datetime, category: str, limit: int) -> list[Mover]:
        qs = [q for q in self.universe_quotes(now) if q.change_pct is not None]
        if category == "losers":
            qs.sort(key=lambda q: q.change_pct)
        elif category == "volume":
            qs.sort(key=lambda q: -(q.volume or 0))
        else:
            qs.sort(key=lambda q: -q.change_pct)
        out = []
        for q in qs[:limit]:
            inst = self.catalog.get(q.key)
            out.append(Mover(key=q.key, symbol=q.symbol, name=inst.name if inst else q.symbol, last=q.last,
                             change_pct=q.change_pct, volume=q.volume, prov=q.prov))
        return out

    def sectors(self, now: datetime) -> list[SectorPerf]:
        groups: dict[str, list[tuple[Instrument, Quote]]] = {}
        for inst in self.catalog.universe("IN_LARGECAP_CURATED"):
            groups.setdefault(inst.sector or "Other", []).append((inst, self.quote(inst.key, now)))
        prov = Provenance(provider="demo", status=DataStatus.SIMULATED, observed_at=now,
                          note="Curated sector tags; size-tier weights; simulated prices")
        out = []
        for sector, members in groups.items():
            cov = [(i, q) for i, q in members if q.change_pct is not None]
            wsum = sum(TIER_WEIGHT.get(i.size_tier or 0, 1.0) for i, _ in cov)
            chg = sum(TIER_WEIGHT.get(i.size_tier or 0, 1.0) * q.change_pct for i, q in cov) / wsum if wsum else None
            leaders = [q.symbol for _, q in sorted(cov, key=lambda t: -abs(t[1].change_pct or 0))[:3]]
            out.append(SectorPerf(sector=sector, change_pct=chg, weight=wsum, members=len(members),
                                  covered=len(cov), leaders=leaders, prov=prov))
        out.sort(key=lambda s: -s.weight)
        return out

    def macro(self, now: datetime) -> list[MacroItem]:
        out = []
        for sid, label, _b, unit, _s, _k in MACRO_DEMO:
            q = self.quote(f"demo:MACRO:{sid}", now)
            out.append(MacroItem(id=sid, label=label, value=q.last, unit=unit, change=q.change, prov=q.prov,
                                 source_note="Simulated. LIVE mode shows FRED end-of-day values (FRED_API_KEY)."))
        return out

    def ribbon(self, now: datetime) -> list[RibbonItem]:
        out = []
        for label, key in RIBBON_IDS:
            q = self.quote(key, now)
            unit = "%" if key.endswith("US10Y") else ""
            out.append(RibbonItem(id=key, label=label, key=key, value=q.last, change_pct=q.change_pct,
                                  unit=unit, prov=q.prov))
        return out

    def news(self, now: datetime, limit: int = 50, keys: set[str] | None = None) -> list[NewsItem]:
        d, m_now, _ = self.sim_position("IN", now)
        uni = self.catalog.universe("IN_LARGECAP_CURATED")
        if not uni:
            return []
        rng = random.Random(_seed("NEWS", d))
        n = SESSIONS["IN"].minutes
        events = sorted((rng.randrange(n), rng.randrange(len(uni)), rng.randrange(4)) for _ in range(28))
        items: list[NewsItem] = []
        for idx, (minute, ui, kind) in enumerate(events):
            if minute > m_now:
                continue
            inst = uni[ui]
            p = self.path(inst, d)
            opens, closes = self._daily_series(inst)
            prev = closes[self._day_index[d] - 1]
            chg = (math.exp(float(p.L[minute])) / prev - 1) * 100
            sector = inst.sector or "Market"
            title = (
                f"{inst.symbol} {'gains' if chg >= 0 else 'slips'} {abs(chg):.1f}% in simulated session",
                f"Simulated volume pickup in {inst.symbol}",
                f"{sector} stocks {'firm' if chg >= 0 else 'soft'} on the demo sector board",
                f"{inst.symbol} tests simulated intraday {'high' if chg >= 0 else 'low'}",
            )[kind]
            senti = "neutral" if kind == 1 or abs(chg) < 0.15 else ("positive" if chg > 0 else "negative")
            published = datetime.combine(d, SESSIONS["IN"].open, IST) + timedelta(minutes=minute)
            item = NewsItem(
                id=f"demo:{d}:{idx}", title=f"DEMO FEED - {title}",
                summary="Generated from the simulated price path. Not a real headline.",
                published_at=published, received_at=now, category="EQUITY_MARKETS", sentiment=senti,
                sentiment_source="demo-rule", symbols=[inst.symbol], instrument_keys=[inst.key],
                source="NEXUS demo generator", simulated=True)
            if keys is None or keys.intersection(item.instrument_keys):
                items.append(item)
        items.sort(key=lambda x: x.published_at or now, reverse=True)
        return items[:limit]
