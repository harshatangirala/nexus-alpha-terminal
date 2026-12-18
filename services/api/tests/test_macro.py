"""FRED client, macro transforms, demo series, curve, calendar and the live N/A fill."""
import asyncio
from datetime import date, datetime, timezone

import httpx
import pytest

from nexus.config import Secret, load_settings
from nexus.contracts import DataStatus, MacroItem, Provenance, RibbonItem
from nexus.fred import FredClient, FredError
from nexus.macro import ANCHOR, DemoMacro, MacroService, apply_transform, demo_calendar

from .conftest import FIXED, NO_ENV

KEY = "fredkey0123456789abcdef"
OBS = {"DGS10": [("2026-11-26", "4.05"), ("2026-11-27", "."), ("2026-12-01", "4.12")],
       "SP500": [("2026-11-28", "6780.5"), ("2026-12-01", "6812.0")],
       "DEXINUS": [("2026-11-28", "88.40"), ("2026-12-01", "88.52")]}


def fred_mock(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, dict(request.url.params)
        seen.append((path, params))
        if path.endswith("/series/observations"):
            rows = OBS.get(params["series_id"], [])
            return httpx.Response(200, json={"observations": [{"realtime_start": "2026-12-02", "realtime_end": "2026-12-02",
                                                                "date": d, "value": v} for d, v in rows]})
        if path.endswith("/release/dates"):
            return httpx.Response(200, json={"release_dates": [{"release_id": int(params["release_id"]), "date": "2026-12-05"}]})
        if path.endswith("/release"):
            return httpx.Response(200, json={"releases": [{"id": int(params["release_id"]), "name": f"Release {params['release_id']}"}]})
        return httpx.Response(400, json={"error_code": 400, "error_message": f"Bad Request. api_key={KEY} is not registered."})
    return handler


def live_service(seen, **extra):
    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY", "FRED_API_KEY": KEY, **extra}, env_file=NO_ENV)
    fred = FredClient(settings.fred_api_key, transport=httpx.MockTransport(fred_mock(seen)))
    return MacroService(settings, lambda: FIXED, fred=fred)


def test_transforms_are_hand_checkable():
    obs = [("2024-01-01", 100.0), ("2024-02-01", None), ("2025-01-01", 103.0), ("2025-02-01", 104.0)]
    assert apply_transform(obs, "diff") == [("2025-01-01", 3.0), ("2025-02-01", 1.0)]
    yoy = apply_transform(obs, "yoy")
    assert yoy[0] == ("2025-01-01", pytest.approx(3.0)) and yoy[1] == ("2025-02-01", pytest.approx(4.0))
    with pytest.raises(ValueError):
        apply_transform(obs, "log")


def test_fred_client_allowlist_missing_values_and_redaction():
    seen = []
    fred = FredClient(Secret(KEY), transport=httpx.MockTransport(fred_mock(seen)))

    async def run():
        with pytest.raises(ValueError):
            await fred.get("series/updates")                                  # not allowlisted: no I/O
        obs = await fred.observations("DGS10", start="2026-11-01", vintage="2026-11-30")
        with pytest.raises(FredError) as err:
            await fred.get("series", series_id="NOPE")
        await fred.aclose()
        return obs, err.value

    obs, err = asyncio.run(run())
    assert obs == [("2026-11-26", 4.05), ("2026-11-27", None), ("2026-12-01", 4.12)]   # "." is missing, not 0
    path, params = seen[0]
    assert path.endswith("/series/observations") and params["realtime_start"] == params["realtime_end"] == "2026-11-30"
    assert params["file_type"] == "json" and len(seen) == 2
    assert KEY not in str(err) and "HTTP 400" in str(err)


def test_live_series_and_na_fill():
    seen = []
    svc = live_service(seen)

    async def run():
        s = await svc.series("DGS10")
        items = [MacroItem(id=i, label=i, value=None, unit="", prov=Provenance(provider="none", status=DataStatus.UNAVAILABLE,
                                                                                observed_at=FIXED)) for i in ("US10Y", "GOLD")]
        macro = await svc.fill_macro(items)
        ribbon = await svc.fill_ribbon([RibbonItem(id="demo:GLOBAL:SPX", label="S&P 500", prov=Provenance(
            provider="none", status=DataStatus.UNAVAILABLE, observed_at=FIXED))])
        return s, macro, ribbon

    s, (us10y, gold), (spx,) = asyncio.run(run())
    assert s["latest"] == {"date": "2026-12-01", "value": 4.12} and s["prov"]["status"] == "DELAYED"
    assert us10y.value == 4.12 and us10y.change == pytest.approx(0.07) and us10y.prov.status is DataStatus.DELAYED
    assert "2026-12-01" in us10y.prov.note and gold.value is None and "gold" in gold.source_note.lower()
    assert spx.value == 6812.0 and spx.change_pct == pytest.approx((6812 / 6780.5 - 1) * 100)


def test_live_without_key_says_so_everywhere():
    settings = load_settings(environ={"NEXUS_MODE": "LIVE_READ_ONLY"}, env_file=NO_ENV)
    svc = MacroService(settings, lambda: FIXED)

    async def run():
        return await svc.series("CPIAUCSL"), await svc.curve(), await svc.calendar()

    s, curve, cal = asyncio.run(run())
    assert s["prov"]["status"] == "UNAVAILABLE" and "FRED_API_KEY" in s["prov"]["note"] and s["observations"] == []
    assert curve["available"] is False and cal["available"] is False and svc.catalog()["available"] is False


def test_demo_series_anchor_lag_and_revisions():
    demo = DemoMacro()
    dates, vals = demo.full("DGS10")
    assert vals[dates.index(ANCHOR)] == pytest.approx(4.10)
    today = date(2026, 12, 2)
    cpi = demo.observations("CPIAUCSL", today)
    assert date.fromisoformat(cpi[-1][0]) <= date(2026, 10, 18)               # monthly values appear ~45 days late
    old = demo.observations("CPIAUCSL", today, vintage=date(2026, 6, 1))
    assert old[-1][0] < cpi[-1][0] and old[0] == cpi[0]                        # old history is not revised
    assert old[-1][1] != dict(cpi)[old[-1][0]]                                 # the newest values were revised later
    yoy = [v for _d, v in apply_transform(cpi, "yoy")][-24:]
    assert all(-1 < v < 7 for v in yoy)
    t10y2y = dict(demo.observations("T10Y2Y", today))
    assert t10y2y["2026-11-20"] == pytest.approx(4.10 - 3.55, abs=1e-6)


def test_demo_curve_and_calendar_rules():
    svc = MacroService(load_settings(environ={"NEXUS_MODE": "DEMO"}, env_file=NO_ENV), lambda: FIXED)
    curve = asyncio.run(svc.curve())
    vals = {t["tenor"]: t["value"] for t in curve["tenors"]}
    assert len(vals) == 11 and curve["prov"]["status"] == "SIMULATED"
    assert curve["spreads"]["2s10s_bp"] == pytest.approx(round((vals["10Y"] - vals["2Y"]) * 100, 1))
    rows = demo_calendar(date(2026, 12, 1), date(2026, 12, 31))
    payrolls = [d for d, rid in rows if rid == 50]
    cpi = [date.fromisoformat(d) for d, rid in rows if rid == 10]
    assert payrolls == ["2026-12-04"] and cpi[0].weekday() == 2 and cpi[0].day >= 10


def test_live_calendar_uses_api_names():
    seen = []
    cal = asyncio.run(live_service(seen).calendar())
    assert cal["available"] and {r["name"] for r in cal["rows"]} >= {"Release 50", "Release 10"}
    assert all(r["date"] == "2026-12-05" and r["past"] is False for r in cal["rows"])


def test_macro_endpoints(demo_client):
    cat = demo_client.get("/api/v1/macro/catalog").json()
    assert cat["available"] and any(g["name"] == "US rates" for g in cat["groups"])
    s = demo_client.get("/api/v1/macro/series", params={"id": "CPIAUCSL", "start": "2020-01-01"}).json()
    assert s["transform"] == "yoy" and s["units"] == "%" and s["observations"][0]["date"] >= "2020-01-01"
    assert demo_client.get("/api/v1/macro/series", params={"id": "NOPE"}).status_code == 404
    assert demo_client.get("/api/v1/macro/series", params={"id": "DGS10", "vintage": "12/01/2026"}).status_code == 422
    assert demo_client.get("/api/v1/macro/curve").json()["available"]
    assert demo_client.get("/api/v1/macro/calendar").json()["rows"]
    assert demo_client.get("/api/v1/providers/health").json()["macro"]["source"] == "demo"
