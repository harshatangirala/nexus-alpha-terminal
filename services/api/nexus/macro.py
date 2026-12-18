"""Macro Lab, economic calendar, fixed income and live macro/ribbon values.

LIVE: FRED / ALFRED (``FRED_API_KEY``). Values are end-of-day, monthly or quarterly observations,
labelled DELAYED with their observation date - never presented as live prices. Without a key every
FRED-backed value is N/A with the reason.
DEMO: deterministic simulated series anchored at plausible levels on 2026-11-20, with simulated
release lags and revisions so the vintage control can be exercised. Labelled SIMULATED.
Transforms (YoY %, period change) are computed here for both modes, so one tested code path.
"""
from __future__ import annotations

import bisect
import math
import time as _time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable

import numpy as np

from .config import Mode, Settings
from .contracts import DataStatus, MacroItem, Provenance, RibbonItem
from .demo import _seed, _z
from .fred import FredClient, FredError

ANCHOR = date(2026, 11, 20)
GEN_START, GEN_END = date(2000, 1, 3), date(2027, 12, 31)


@dataclass(frozen=True)
class SeriesSpec:
    id: str
    title: str
    group: str
    units: str
    freq: str                 # D, M, Q
    transform: str = "level"  # default view: level | yoy | diff
    demo: tuple = ()          # (kind, anchor, drift_or_mean, vol, kappa) ; kind: level | growth | logou


SERIES: tuple[SeriesSpec, ...] = (
    SeriesSpec("DFF", "Effective federal funds rate", "US rates", "%", "D", demo=("level", 3.88, 3.5, 0.8, 0.3)),
    SeriesSpec("DGS3MO", "US 3-month Treasury bill", "US rates", "%", "D", demo=("level", 3.85, 3.5, 0.9, 0.3)),
    SeriesSpec("DGS2", "US 2-year Treasury yield", "US rates", "%", "D", demo=("level", 3.55, 3.4, 0.9, 0.3)),
    SeriesSpec("DGS10", "US 10-year Treasury yield", "US rates", "%", "D", demo=("level", 4.10, 3.8, 0.8, 0.25)),
    SeriesSpec("DGS30", "US 30-year Treasury yield", "US rates", "%", "D", demo=("level", 4.70, 4.2, 0.7, 0.25)),
    SeriesSpec("T10Y2Y", "10-year minus 2-year Treasury spread", "US rates", "pp", "D", demo=("derived",)),
    SeriesSpec("T10Y3M", "10-year minus 3-month Treasury spread", "US rates", "pp", "D", demo=("derived",)),
    SeriesSpec("CPIAUCSL", "US CPI, all urban consumers (SA)", "US inflation", "index 1982-84=100", "M", "yoy",
               ("growth", 325.0, 0.028, 0.008, 0)),
    SeriesSpec("CPILFESL", "US core CPI (ex food and energy, SA)", "US inflation", "index 1982-84=100", "M", "yoy",
               ("growth", 330.5, 0.030, 0.006, 0)),
    SeriesSpec("PCEPILFE", "US core PCE price index", "US inflation", "index 2017=100", "M", "yoy",
               ("growth", 127.5, 0.027, 0.006, 0)),
    SeriesSpec("UNRATE", "US unemployment rate", "US labour", "%", "M", demo=("level", 4.4, 5.0, 0.9, 0.4)),
    SeriesSpec("PAYEMS", "US nonfarm payrolls", "US labour", "thousands", "M", "diff", ("growth", 159800, 0.009, 0.004, 0)),
    SeriesSpec("GDPC1", "US real GDP", "US growth", "bn chained 2017 $ (SAAR)", "Q", "yoy", ("growth", 24000, 0.02, 0.015, 0)),
    SeriesSpec("INDPRO", "US industrial production", "US growth", "index 2017=100", "M", "yoy", ("growth", 103.5, 0.01, 0.03, 0)),
    SeriesSpec("DEXINUS", "USD/INR (noon buying rate)", "FX & commodities", "INR per USD", "D",
               demo=("growth", 88.2, 0.025, 0.04, 0)),
    SeriesSpec("DTWEXBGS", "Broad US dollar index", "FX & commodities", "index Jan 2006=100", "D",
               demo=("growth", 120.5, 0.0, 0.06, 0)),
    SeriesSpec("DCOILBRENTEU", "Brent crude oil (Europe)", "FX & commodities", "USD/bbl", "D", demo=("growth", 64.0, 0.0, 0.32, 0)),
    SeriesSpec("DCOILWTICO", "WTI crude oil (Cushing)", "FX & commodities", "USD/bbl", "D", demo=("growth", 60.5, 0.0, 0.34, 0)),
    SeriesSpec("SP500", "S&P 500 (daily close)", "US markets", "index", "D", demo=("growth", 6800.0, 0.08, 0.16, 0)),
    SeriesSpec("NASDAQCOM", "NASDAQ Composite (daily close)", "US markets", "index", "D", demo=("growth", 23000.0, 0.10, 0.21, 0)),
    SeriesSpec("DJIA", "Dow Jones Industrial Average (daily close)", "US markets", "index", "D", demo=("growth", 47000.0, 0.07, 0.15, 0)),
    SeriesSpec("VIXCLS", "CBOE VIX (daily close)", "US markets", "index", "D", demo=("logou", 16.0, 17.0, 0.85, 5.0)),
    SeriesSpec("NIKKEI225", "Nikkei 225 (daily close)", "Global markets", "index", "D", demo=("growth", 48000.0, 0.06, 0.20, 0)),
    SeriesSpec("INDCPIALLMINMEI", "India CPI, all items (OECD MEI via FRED)", "India", "index 2015=100", "M", "yoy",
               ("growth", 150.0, 0.045, 0.015, 0)),
    SeriesSpec("INDIRLTLT01STM", "India 10-year government bond yield (OECD MEI via FRED, monthly)", "India", "%", "M",
               demo=("level", 6.45, 7.0, 0.6, 0.8)),
)
BY_ID = {s.id: s for s in SERIES}
CURVE = (("1M", "DGS1MO", 1 / 12, 3.90), ("3M", "DGS3MO", 0.25, 3.85), ("6M", "DGS6MO", 0.5, 3.75), ("1Y", "DGS1", 1, 3.65),
         ("2Y", "DGS2", 2, 3.55), ("3Y", "DGS3", 3, 3.58), ("5Y", "DGS5", 5, 3.72), ("7Y", "DGS7", 7, 3.90),
         ("10Y", "DGS10", 10, 4.10), ("20Y", "DGS20", 20, 4.62), ("30Y", "DGS30", 30, 4.70))
for _label, _sid, _t, _anchor in CURVE:
    if _sid not in BY_ID:
        BY_ID[_sid] = SeriesSpec(_sid, f"US {_label} Treasury constant maturity", "US curve", "%", "D",
                                 demo=("level", _anchor, _anchor - 0.3, 0.85, 0.3))
# Release ids on FRED. Names shown in LIVE come from the API itself, so a wrong id cannot mislabel a row.
RELEASES = ((50, "Employment Situation"), (10, "Consumer Price Index"), (46, "Producer Price Index"),
            (9, "Advance Monthly Sales for Retail and Food Services"), (13, "Industrial Production and Capacity Utilization"),
            (27, "New Residential Construction"), (192, "Job Openings and Labor Turnover Survey"),
            (53, "Gross Domestic Product"), (54, "Personal Income and Outlays"))
LIVE_MACRO = {"USDINR": "DEXINUS", "US10Y": "DGS10", "BRENT": "DCOILBRENTEU"}
LIVE_RIBBON = {"demo:GLOBAL:SPX": "SP500", "demo:GLOBAL:IXIC": "NASDAQCOM", "demo:GLOBAL:DJI": "DJIA", "demo:GLOBAL:VIX": "VIXCLS",
               "demo:MACRO:USDINR": "DEXINUS", "demo:MACRO:BRENT": "DCOILBRENTEU", "demo:MACRO:US10Y": "DGS10"}
RELEASE_LAG = {"D": 1, "M": 45, "Q": 30}       # days after the period start (M) / period end (Q) a value appears


# ------------------------------------------------------------------ transforms
def apply_transform(obs: list[tuple[str, float | None]], transform: str) -> list[tuple[str, float | None]]:
    """``yoy``: % change vs the latest observation at least 365 days earlier; ``diff``: change vs the previous one."""
    if transform == "level":
        return obs
    pts = [(d, v) for d, v in obs if v is not None]
    if transform == "diff":
        return [(pts[i][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts))]
    if transform == "yoy":
        dates = [date.fromisoformat(d) for d, _ in pts]
        out = []
        for i, (d, v) in enumerate(pts):
            j = bisect.bisect_right(dates, dates[i] - timedelta(days=365)) - 1
            if j >= 0 and (dates[i] - dates[j]).days <= 400 and pts[j][1]:
                out.append((d, (v / pts[j][1] - 1) * 100))
        return out
    raise ValueError(f"unknown transform {transform!r}")


# ------------------------------------------------------------------- demo data
def _period_dates(freq: str) -> list[date]:
    if freq == "D":
        n = (GEN_END - GEN_START).days + 1
        return [GEN_START + timedelta(days=i) for i in range(n) if (GEN_START + timedelta(days=i)).weekday() < 5]
    step = 1 if freq == "M" else 3
    out, y, m = [], GEN_START.year, 1
    while date(y, m, 1) <= GEN_END:
        out.append(date(y, m, 1))
        m += step
        if m > 12:
            y, m = y + 1, m - 12
    return out


class DemoMacro:
    """Deterministic series over a fixed date range, anchored so the value on ANCHOR equals the spec anchor."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[list[date], np.ndarray]] = {}

    def _curve_factors(self, n: int, dt: float) -> tuple[np.ndarray, np.ndarray]:
        """Shared level and slope factors (OU), so simulated tenors move together like a real curve."""
        if "_factors" not in self._cache:
            z = np.random.default_rng(_seed("MACRO", "curve-factors")).standard_normal((2, n))
            lvl, slope = np.empty(n), np.empty(n)
            a = b = 0.0
            for i in range(n):
                a += -0.3 * a * dt + 0.85 * math.sqrt(dt) * z[0, i]
                b += -0.5 * b * dt + 0.55 * math.sqrt(dt) * z[1, i]
                lvl[i], slope[i] = a, b
            self._cache["_factors"] = ([], np.vstack([lvl, slope]))      # type: ignore[assignment]
        return self._cache["_factors"][1][0], self._cache["_factors"][1][1]

    def full(self, sid: str) -> tuple[list[date], np.ndarray]:
        if sid in self._cache:
            return self._cache[sid]
        spec = BY_ID[sid]
        tenor = next((c for c in CURVE if c[1] == sid), None)
        if tenor is not None or sid == "DFF":
            dates = _period_dates("D")
            dt = 1 / 252
            lvl, slope = self._curve_factors(len(dates), dt)
            years, anchor = (tenor[2], tenor[3]) if tenor else (0.0, spec.demo[1])
            w = (1 - math.exp(-years / 2.0)) - 0.5                   # short end and long end load oppositely on slope
            eps = np.empty(len(dates))
            e = 0.0
            for i, zi in enumerate(np.random.default_rng(_seed("MACRO", sid)).standard_normal(len(dates))):
                e += -5.0 * e * dt + 0.10 * math.sqrt(dt) * zi
                eps[i] = e
            x = lvl + slope * w + eps
            ai = bisect.bisect_right(dates, ANCHOR) - 1
            res = (dates, np.round(x - x[ai] + anchor, 4))
            self._cache[sid] = res
            return res
        if spec.demo[0] == "derived":
            long, short = ("DGS10", "DGS2") if sid == "T10Y2Y" else ("DGS10", "DGS3MO")
            d1, v1 = self.full(long)
            _d2, v2 = self.full(short)
            res = (d1, v1 - v2)
            self._cache[sid] = res
            return res
        kind, anchor, mean, vol, kappa = spec.demo
        dates = _period_dates(spec.freq)
        dt = {"D": 1 / 252, "M": 1 / 12, "Q": 1 / 4}[spec.freq]
        z = np.random.default_rng(_seed("MACRO", sid)).standard_normal(len(dates))
        x = np.empty(len(dates))
        if kind == "growth":
            x = np.cumsum((mean - 0.5 * vol * vol) * dt + vol * math.sqrt(dt) * z)
        else:
            lvl = math.log(mean) if kind == "logou" else mean
            cur = lvl
            for i in range(len(dates)):
                cur += kappa * (lvl - cur) * dt + vol * math.sqrt(dt) * z[i]
                x[i] = cur
        ai = bisect.bisect_right(dates, ANCHOR) - 1
        if kind == "growth":
            vals = anchor * np.exp(x - x[ai])
        elif kind == "logou":
            vals = anchor * np.exp(x - x[ai])
        else:
            vals = x - x[ai] + anchor
        res = (dates, np.round(vals, 4))
        self._cache[sid] = res
        return res

    def observations(self, sid: str, today: date, start: date | None = None, vintage: date | None = None) -> list[tuple[str, float | None]]:
        spec = BY_ID[sid]
        dates, vals = self.full(sid)
        known = vintage or today
        lag = RELEASE_LAG[spec.freq]
        out = []
        for d, v in zip(dates, vals):
            released = d + timedelta(days=lag if spec.freq != "Q" else 90 + lag)
            if released > known or (start and d < start):
                continue
            val = float(v)
            if vintage and spec.freq != "D":           # simulated revisions fade over ~3 months after release
                age = (vintage - released).days / 30.0
                shock = _z("REV", sid, d) * math.exp(-age / 3)
                val = val * (1 + 0.002 * shock) if spec.demo[0] == "growth" else val + 0.05 * shock
            out.append((d.isoformat(), round(val, 4)))
        return out


def demo_calendar(start: date, end: date) -> list[tuple[str, int]]:
    """Plausible US release schedule rules (simulated): payrolls first Friday, CPI around the 2nd week, etc."""
    rows = []
    d = date(start.year, start.month, 1)
    while d <= end:
        y, m = d.year, d.month
        days = [date(y, m, k) for k in range(1, 32) if _valid(y, m, k)]
        wd = lambda w, n: [x for x in days if x.weekday() == w][n]  # noqa: E731
        sched = {50: wd(4, 0), 192: wd(1, 0), 10: next(x for x in days if x.day >= 10 and x.weekday() == 2),
                 9: next(x for x in days if x.day >= 15 and x.weekday() < 5), 13: next(x for x in days if x.day >= 16 and x.weekday() < 5),
                 27: next(x for x in days if x.day >= 17 and x.weekday() < 5), 53: [x for x in days if x.weekday() == 3][-1],
                 54: [x for x in days if x.weekday() == 4][-1]}
        sched[46] = sched[10] + timedelta(days=1)
        rows += [(x.isoformat(), rid) for rid, x in sched.items() if start <= x <= end]
        d = date(y + (m == 12), m % 12 + 1, 1)
    return sorted(rows)


def _valid(y: int, m: int, k: int) -> bool:
    try:
        date(y, m, k)
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------- service
class MacroService:
    TTL = {"D": 3600.0, "M": 6 * 3600.0, "Q": 12 * 3600.0}

    def __init__(self, settings: Settings, clock: Callable[[], datetime], *, fred: FredClient | None = None) -> None:
        self.settings, self.clock = settings, clock
        self.demo = DemoMacro() if settings.mode is Mode.DEMO else None
        self.fred = fred or (FredClient(settings.fred_api_key) if settings.fred_api_key else None)
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._names: dict[int, str] = {}
        self.last_error: str | None = None

    @property
    def source(self) -> str:
        return "demo" if self.demo else "fred"

    def status(self) -> dict:
        return {"source": self.source, "fred_configured": bool(self.fred), "calls": self.fred.calls if self.fred else 0,
                "last_error": self.last_error}

    def _prov(self, status: DataStatus, note: str, as_of: str | None = None) -> Provenance:
        ts = datetime.fromisoformat(as_of).replace(tzinfo=timezone.utc) if as_of else None
        return Provenance(provider=self.source, status=status, observed_at=self.clock(), exchange_ts=ts, note=note)

    def catalog(self) -> dict:
        groups: dict[str, list[dict]] = {}
        for s in SERIES:
            groups.setdefault(s.group, []).append({"id": s.id, "title": s.title, "units": s.units, "freq": s.freq,
                                                   "transform": s.transform})
        note = ("Simulated series (DEMO) - not economic data" if self.demo else
                "FRED / ALFRED (Federal Reserve Bank of St. Louis)" if self.fred else
                "FRED_API_KEY not configured: add a free key to .env to load these series")
        return {"groups": [{"name": k, "series": v} for k, v in groups.items()], "source": self.source,
                "available": bool(self.demo or self.fred), "note": note}

    async def raw(self, sid: str, *, start: str | None = None, vintage: str | None = None) -> list[tuple[str, float | None]]:
        if sid not in BY_ID:
            raise KeyError(sid)
        today = self.clock().date()
        if self.demo:
            return self.demo.observations(sid, today, date.fromisoformat(start) if start else None,
                                          date.fromisoformat(vintage) if vintage else None)
        if not self.fred:
            raise FredError("FRED_API_KEY not configured")
        ck = ("obs", sid, start, vintage)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < self.TTL[BY_ID[sid].freq]:
            return hit[1]  # type: ignore[return-value]
        try:
            obs = await self.fred.observations(sid, start=start, vintage=vintage)
        except FredError as exc:
            self.last_error = str(exc)
            raise
        self._cache[ck] = (_time.monotonic(), obs)
        self.last_error = None
        return obs

    async def series(self, sid: str, *, transform: str | None = None, start: str | None = None, vintage: str | None = None) -> dict:
        spec = BY_ID[sid]
        tf = transform or spec.transform
        if tf not in ("level", "yoy", "diff"):
            raise ValueError("transform must be level, yoy or diff")
        fetch_start = None
        if start:                                   # YoY needs a year of history before the first point shown
            fetch_start = (date.fromisoformat(start) - timedelta(days=400 if tf == "yoy" else 40)).isoformat()
        base = {"id": sid, "title": spec.title, "units": "%" if tf == "yoy" else spec.units, "freq": spec.freq,
                "transform": tf, "vintage": vintage}
        try:
            obs = apply_transform(await self.raw(sid, start=fetch_start, vintage=vintage), tf)
        except FredError as exc:
            return {**base, "observations": [], "latest": None,
                    "prov": self._prov(DataStatus.UNAVAILABLE, str(exc)).model_dump(mode="json")}
        if start:
            obs = [(d, v) for d, v in obs if d >= start]
        pts = [{"date": d, "value": None if v is None else round(v, 4)} for d, v in obs]
        latest = next((p for p in reversed(pts) if p["value"] is not None), None)
        if self.demo:
            prov = self._prov(DataStatus.SIMULATED, "Simulated series with simulated release lags and revisions - not economic data",
                              latest["date"] if latest else None)
        else:
            prov = self._prov(DataStatus.DELAYED, f"FRED{' / ALFRED vintage ' + vintage if vintage else ''}: {spec.freq} observations, "
                                                  f"latest {latest['date'] if latest else 'n/a'}", latest["date"] if latest else None)
        return {**base, "observations": pts, "latest": latest, "prov": prov.model_dump(mode="json")}

    async def latest(self, sid: str) -> tuple[str, float, float | None] | None:
        """(date, value, previous value) of the newest observation, or None."""
        start = (self.clock().date() - timedelta(days=45 if BY_ID[sid].freq == "D" else 800)).isoformat()
        try:
            pts = [(d, v) for d, v in await self.raw(sid, start=start) if v is not None]
        except FredError:
            return None
        if not pts:
            return None
        return pts[-1][0], pts[-1][1], pts[-2][1] if len(pts) > 1 else None

    async def curve(self) -> dict:
        today = self.clock().date()
        rows, as_of = [], None
        for label, sid, years, _a in CURVE:
            try:
                pts = [(date.fromisoformat(d), v) for d, v in await self.raw(sid, start=(today - timedelta(days=400)).isoformat()) if v is not None]
            except FredError as exc:
                return {"available": False, "tenors": [], "spreads": {}, "prov": self._prov(DataStatus.UNAVAILABLE, str(exc)).model_dump(mode="json")}
            if not pts:
                rows.append({"tenor": label, "years": years, "id": sid, "value": None, "chg_1d_bp": None, "chg_1m_bp": None,
                             "chg_1y_bp": None, "m1": None, "y1": None})
                continue
            d_last, v_last = pts[-1]
            as_of = max(as_of or d_last, d_last)

            def ago(days: int) -> float | None:
                target = d_last - timedelta(days=days)
                cands = [v for d, v in pts if d <= target]
                return cands[-1] if cands else None

            prev = pts[-2][1] if len(pts) > 1 else None
            m1, y1 = ago(30), ago(365)
            bp = lambda old: None if old is None else round((v_last - old) * 100, 1)  # noqa: E731
            rows.append({"tenor": label, "years": years, "id": sid, "value": v_last, "chg_1d_bp": bp(prev),
                         "chg_1m_bp": bp(m1), "chg_1y_bp": bp(y1), "m1": m1, "y1": y1})
        val = {r["tenor"]: r["value"] for r in rows}
        spread = lambda a, b: None if val.get(a) is None or val.get(b) is None else round((val[a] - val[b]) * 100, 1)  # noqa: E731
        s2s10s, s3m10y = spread("10Y", "2Y"), spread("10Y", "3M")
        states = [f"{name} {'inverted' if v < 0 else 'positive'} ({v:+.0f} bp)" for name, v in (("2s10s", s2s10s), ("3m10y", s3m10y)) if v is not None]
        note = ("Simulated curve - not market data" if self.demo else f"FRED H.15 constant-maturity yields, end of day {as_of}")
        return {"available": True, "as_of": as_of.isoformat() if as_of else None, "tenors": rows,
                "spreads": {"2s10s_bp": s2s10s, "3m10y_bp": s3m10y}, "states": states,
                "prov": self._prov(DataStatus.SIMULATED if self.demo else DataStatus.DELAYED, note,
                                   as_of.isoformat() if as_of else None).model_dump(mode="json")}

    async def calendar(self, days_back: int = 7, days_ahead: int = 42) -> dict:
        today = self.clock().date()
        start, end = today - timedelta(days=days_back), today + timedelta(days=days_ahead)
        names = dict(RELEASES)
        if self.demo:
            rows = [{"date": d, "release_id": rid, "name": names[rid], "past": d < today.isoformat()}
                    for d, rid in demo_calendar(start, end)]
            return {"available": True, "rows": rows, "today": today.isoformat(),
                    "prov": self._prov(DataStatus.SIMULATED, "Simulated schedule from typical release rules - not the official calendar").model_dump(mode="json")}
        if not self.fred:
            return {"available": False, "rows": [], "today": today.isoformat(),
                    "prov": self._prov(DataStatus.UNAVAILABLE, "FRED_API_KEY not configured").model_dump(mode="json")}
        ck = ("calendar", start, end)
        hit = self._cache.get(ck)
        if hit and _time.monotonic() - hit[0] < 12 * 3600:
            return hit[1]  # type: ignore[return-value]
        rows = []
        try:
            for rid, fallback in RELEASES:
                if rid not in self._names:
                    self._names[rid] = await self.fred.release_name(rid) or fallback
                for d in await self.fred.release_dates(rid, start.isoformat(), end.isoformat()):
                    rows.append({"date": d, "release_id": rid, "name": self._names[rid], "past": d < today.isoformat()})
        except FredError as exc:
            self.last_error = str(exc)
            return {"available": False, "rows": [], "today": today.isoformat(),
                    "prov": self._prov(DataStatus.UNAVAILABLE, str(exc)).model_dump(mode="json")}
        res = {"available": True, "rows": sorted(rows, key=lambda r: (r["date"], r["name"])), "today": today.isoformat(),
               "prov": self._prov(DataStatus.DELAYED, "FRED release calendar (US releases; dates as scheduled by the sources)").model_dump(mode="json")}
        self._cache[ck] = (_time.monotonic(), res)
        return res

    # ----------------------------------------------------- live N/A fill
    async def fill_macro(self, items: list[MacroItem]) -> list[MacroItem]:
        if self.demo or not self.fred:
            return items
        out = []
        for it in items:
            sid = LIVE_MACRO.get(it.id)
            hit = await self.latest(sid) if sid and it.value is None else None
            if hit:
                d, v, prev = hit
                it = it.model_copy(update={"value": v, "change": (v - prev) if prev is not None else None,
                                           "prov": self._prov(DataStatus.DELAYED, f"FRED {sid}, end of day {d}", d),
                                           "source_note": f"FRED series {sid}"})
            elif it.id == "GOLD":
                it = it.model_copy(update={"source_note": "No licensed gold price source configured (FRED dropped LBMA gold in 2022)"})
            out.append(it)
        return out

    async def fill_ribbon(self, items: list[RibbonItem]) -> list[RibbonItem]:
        if self.demo or not self.fred:
            return items
        out = []
        for it in items:
            sid = LIVE_RIBBON.get(it.id)
            hit = await self.latest(sid) if sid and it.value is None else None
            if hit:
                d, v, prev = hit
                it = it.model_copy(update={"value": v, "change_pct": (v / prev - 1) * 100 if prev else None,
                                           "prov": self._prov(DataStatus.DELAYED, f"FRED {sid}, end of day {d}", d)})
            out.append(it)
        return out

    async def aclose(self) -> None:
        if self.fred:
            await self.fred.aclose()
