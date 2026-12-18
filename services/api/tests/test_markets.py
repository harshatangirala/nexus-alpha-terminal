"""Market overview pages, index futures board, holding flows and the tick recorder."""
import asyncio
from datetime import date, timedelta

import pytest

from nexus.catalog import InstrumentCatalog
from nexus.contracts import DataStatus, Provenance, Quote
from nexus.markets import breadth, monthly_expiries
from nexus.recorder import Recorder
from nexus.storage import Database

from .conftest import FIXED


def q(key, pct, status=DataStatus.SIMULATED, at=FIXED, last=100.0):
    return Quote(key=key, symbol=key, currency="INR", last=last, change_pct=pct, prov=Provenance(provider="demo", status=status, observed_at=at))


def test_breadth_counts_only_evaluable_quotes():
    b = breadth([q("a", 1), q("b", -2), q("c", 0), q("d", 3, DataStatus.UNAVAILABLE), q("e", None)])
    assert (b["advancers"], b["decliners"], b["unchanged"], b["unavailable"]) == (1, 1, 1, 2)
    assert b["ad_ratio"] == 1.0 and b["mean_change_pct"] == pytest.approx(-1 / 3, abs=1e-4)


def test_monthly_expiry_rule_and_master_futures(tmp_path):
    exps = monthly_expiries(1, date(2026, 12, 2))                         # last Tuesday
    assert exps == [date(2026, 12, 29), date(2027, 1, 26), date(2027, 2, 23)]
    csv = tmp_path / "m.csv"
    csv.write_text("EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SYMBOL_NAME,DISPLAY_NAME,SM_EXPIRY_DATE,LOT_SIZE,TICK_SIZE,INSTRUMENT_TYPE\n"
                   "NSE,D,52175,FUTIDX,NIFTY,NIFTY-Dec2026-FUT,NIFTY DEC FUT,2026-12-29 14:30:00,65,10,FUTIDX\n"
                   "NSE,D,52176,FUTIDX,NIFTY,NIFTY-Jan2027-FUT,NIFTY JAN FUT,2027-01-26 14:30:00,65,10,FUTIDX\n"
                   "NSE,D,99999,FUTIDX,SOMESTOCK,X,X,2026-12-29,100,5,FUTSTK\n", encoding="utf-8")
    cat = InstrumentCatalog.curated()
    assert cat.load_india_master(csv) == 2
    assert [c["expiry"] for c in cat.future_expiries("NIFTY")] == ["2026-12-29", "2027-01-26"]
    assert cat.get("dhan:NSE_FNO:52175").instrument_type == "FUTIDX" and cat.get("dhan:NSE_FNO:52175").lot_size == 65


def test_market_pages_futures_and_flows_api(demo_client):
    inn = demo_client.get("/api/v1/markets/overview", params={"market": "IN"}).json()
    assert inn["breadth"]["members"] == 50 and len(inn["leaders"]) == 5 and inn["sectors"]
    assert [i["label"] for i in inn["indices"]] == ["NIFTY 50", "SENSEX", "BANK NIFTY", "INDIA VIX"]
    us = demo_client.get("/api/v1/markets/overview", params={"market": "US"}).json()
    assert us["breadth"]["members"] == 10 and us["session"]["market"] == "US"
    gl = demo_client.get("/api/v1/markets/overview", params={"market": "GL"}).json()
    assert gl["macro"] and "2s10s_bp" in gl["curve"]["spreads"]
    fb = demo_client.get("/api/v1/futures", params={"underlying": "dhan:IDX_I:13"}).json()
    assert len(fb["contracts"]) == 3 and "calendar rule" in fb["contract_source"]
    near = fb["contracts"][0]
    assert near["status"] == "SIMULATED" and abs(near["mispricing_bps"]) < 30
    assert near["basis"] == pytest.approx(near["price"] - fb["spot"], abs=0.02)
    assert near["carry_pct"] == pytest.approx((0.06 - 0.012) * 100, abs=6)          # ~r - q plus small simulated noise
    assert len(fb["calendar_spreads"]) == 2
    assert demo_client.get("/api/v1/futures", params={"underlying": "dhan:NSE_EQ:2885"}).status_code == 422
    fl = demo_client.get("/api/v1/flows").json()
    assert fl["covered"] == 50 and fl["fii_added"][0]["d_fii"] >= fl["fii_cut"][0]["d_fii"] and "not daily" in fl["basis"]


def test_recorder_throttles_buffers_and_purges():
    db = Database(":memory:")
    rec = Recorder(db, lambda: {"k"}, lambda: FIXED)

    async def run():
        await rec.on_quote(q("k", 1, last=10))                             # disabled by default: ignored
        rec.configure(enabled=True, retention_days=2)
        await rec.on_quote(q("k", 1, last=10))
        await rec.on_quote(q("k", 1, last=11, at=FIXED + timedelta(milliseconds=300)))   # < 1 s later: dropped
        await rec.on_quote(q("k", 1, last=11, at=FIXED + timedelta(seconds=2)))
        await rec.on_quote(q("k", 1, last=11, at=FIXED + timedelta(seconds=4)))          # unchanged: dropped
        await rec.on_quote(q("other", 1, last=5))                                         # not in the set
        await rec.on_quote(q("k", 1, last=12, at=FIXED + timedelta(seconds=6), status=DataStatus.STALE))
        n = await rec.flush()
        db.insert_ticks([("k", (FIXED - timedelta(days=5)).isoformat(), 9.0, None, "SIMULATED")])
        purged = await rec.purge()
        return n, purged

    n, purged = asyncio.run(run())
    assert n == 2 and purged == 1 and [t["last"] for t in db.ticks("k", "2000")] == [10.0, 11.0]
    assert Recorder(db, set, lambda: FIXED).settings == {"enabled": True, "retention_days": 2}   # persisted


def test_recorder_api(demo_client):
    assert demo_client.get("/api/v1/recorder").json()["enabled"] is False
    assert demo_client.put("/api/v1/recorder", json={"enabled": True, "retention_days": 3}).json() == {"enabled": True, "retention_days": 3}
    assert demo_client.put("/api/v1/recorder", json={"retention_days": 0}).status_code == 422
    assert demo_client.get("/api/v1/recorder/ticks", params={"key": "dhan:NSE_EQ:2885"}).json()["ticks"] == []
