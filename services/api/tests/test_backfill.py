"""Daily-candle store, backfill jobs and the vectorised full-catalog screener."""
import asyncio
import math
import time

import numpy as np
import pytest

from nexus.backfill import BackfillService, day_of, epoch_day, last_completed_session
from nexus.catalog import InstrumentCatalog
from nexus.contracts import Candle, CandleSeries, DataStatus, Provenance
from nexus.demo import DemoMarket
from nexus.research import screen_matrix, screen_row
from nexus.sessions import IST
from nexus.storage import Database

from .conftest import FIXED

FIELDS = ("ret_20d", "ret_60d", "vol_20d", "rsi_14", "dist_52w_high_pct")


def walk(n, seed):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    h = c * np.exp(np.abs(rng.normal(0, 0.006, n)))
    return c, h


def test_screen_matrix_matches_the_reference_screen_row():
    lengths = [260, 201, 120, 61, 30, 15, 2]
    series = [walk(n, s) for s, n in enumerate(lengths)]
    C = np.full((len(lengths), 260), np.nan)
    H = np.full((len(lengths), 260), np.nan)
    for i, (c, h) in enumerate(series):
        C[i, 260 - len(c):], H[i, 260 - len(h):] = c, h
    m = screen_matrix(C, H)
    for i, (c, h) in enumerate(series):
        ref = screen_row([Candle(t=86400 * j, o=x, h=y, l=x, c=x) for j, (x, y) in enumerate(zip(c, h))])
        for f in FIELDS:
            got = None if np.isnan(m[f][i]) else float(m[f][i])
            if ref.get(f) is None:
                assert got is None, (lengths[i], f)
            else:
                assert got == pytest.approx(ref[f], rel=1e-9, abs=1e-9), (lengths[i], f)
        for n in (50, 200):
            s = m[f"sma_{n}"][i]
            assert (None if np.isnan(s) else bool(c[-1] > s)) == ref.get(f"above_sma_{n}"), (lengths[i], n)


def test_storage_bars_jobs_and_restart():
    db = Database(":memory:")
    db.upsert_bars("k1", [(20000, 1, 2, 0.5, 1.5, 10), (20001, 1.5, 2, 1, 1.8, 12)], "demo")
    db.upsert_bars("k1", [(20001, 1.5, 2, 1, 1.9, 12)], "demo")                 # replace, not duplicate
    db.upsert_bars("k2", [(20001, 5, 5, 5, 5, None)], "dhan")
    assert db.last_bar_days() == {"k1": 20001, "k2": 20001}
    assert [r["c"] for r in db.bars("k1")] == [1.5, 1.9]
    assert len(db.bars_since(20001)) == 2 and len(db.bars_since(0, {"k2"})) == 1
    st = db.store_stats()
    assert st["bars"] == 3 and st["keys"] == 2 and st["keys_by_source"] == {"demo": 1, "dhan": 1}
    jid = db.create_job("backfill", {"universe": "X"}, 5)
    db.update_job(jid, state="running", done=2, bogus=1)
    assert db.jobs()[0]["state"] == "running" and db.jobs()[0]["params"] == {"universe": "X"}
    assert db.interrupt_running_jobs() == 1 and db.jobs()[0]["state"] == "interrupted"


def test_demo_backfill_stores_completed_sessions_and_screens():
    cat = InstrumentCatalog.curated()
    db = Database(":memory:")
    svc = BackfillService(db, cat, provider=None, clock=lambda: FIXED, demo=True)

    async def run():
        job = await svc.start("US_CURATED")
        with pytest.raises(RuntimeError):
            await svc.start("US_CURATED")                                     # one job at a time
        while svc.running():
            await asyncio.sleep(0.05)
        return job

    job = asyncio.run(run())
    final = db.jobs()[0]
    assert final["id"] == job["id"] and final["state"] == "done" and final["done"] == 10 and final["total"] == 10
    market = DemoMarket(cat)
    key = "dhan:INX_EQ:10000025"
    replay, _m, _f = market.sim_position("US", FIXED)
    stored = db.bars(key)
    assert day_of(stored[-1]["d"]) < replay                                    # the session in progress is not stored
    res = svc.screen("US_ALL")
    assert res["source"] == "store" and res["coverage"]["stored"] == 10 and res["as_of"] == day_of(stored[-1]["d"]).isoformat()
    row = next(r for r in res["rows"] if r["key"] == key)
    ref = screen_row([Candle(t=r["d"] * 86400, o=r["o"], h=r["h"], l=r["l"], c=r["c"]) for r in stored[-260:]])
    assert row["rsi_14"] == pytest.approx(ref["rsi_14"], abs=1e-3) and row["ret_20d"] == pytest.approx(ref["ret_20d"], abs=1e-3)
    assert svc.screen("IN_ALL_EQ")["coverage"]["stored"] == 0 and "backfill" in svc.screen("IN_ALL_EQ")["note"]


def test_live_backfill_skips_fresh_and_reports_failures():
    cat = InstrumentCatalog.curated()
    db = Database(":memory:")
    keys = [i.key for i in cat.universe("US_CURATED")]
    fresh, broken = keys[0], keys[1]
    target = epoch_day(last_completed_session(FIXED, IST))
    db.upsert_bars(fresh, [(target + 5, 1, 1, 1, 1, 1)], "dhan")              # already newer than needed
    calls = []

    class FakeProvider:
        async def candles(self, key, interval, days):
            calls.append(key)
            prov = Provenance(provider="dhan", status=DataStatus.UNAVAILABLE if key == broken else DataStatus.CLOSED,
                              observed_at=FIXED, note="no data" if key == broken else None)
            today = epoch_day(FIXED.date())
            bars = [] if key == broken else [Candle(t=(today - i) * 86400, o=1, h=1, l=1, c=1 + i / 100) for i in range(3, -1, -1)]
            return CandleSeries(key=key, interval="D", tz="America/New_York", candles=bars, prov=prov)

    svc = BackfillService(db, cat, FakeProvider(), lambda: FIXED, demo=False)

    async def run():
        await svc.start("US_CURATED")
        while svc.running():
            await asyncio.sleep(0.01)

    asyncio.run(run())
    job = db.jobs()[0]
    assert job["skipped"] == 1 and job["failed"] == 1 and job["done"] == len(keys) - 2
    assert fresh not in calls and broken in calls
    assert all(day_of(r["d"]) < FIXED.date() for k in keys[2:] for r in db.bars(k))   # today's bar is never stored


def test_backfill_and_store_api(demo_client):
    r = demo_client.post("/api/v1/backfill", json={"universe": "US_CURATED"})
    assert r.status_code == 201
    assert demo_client.post("/api/v1/backfill", json={"universe": "US_CURATED"}).status_code == 409
    assert demo_client.post("/api/v1/backfill", json={"universe": "NOPE"}).status_code == 422
    deadline = time.time() + 30
    while time.time() < deadline:
        ov = demo_client.get("/api/v1/store").json()
        if ov["running"] is None and ov["jobs"][0]["state"] == "done":
            break
        time.sleep(0.2)
    assert ov["jobs"][0]["done"] == 10 and ov["stats"]["keys"] == 10
    assert next(u for u in ov["universes"] if u["name"] == "US_CURATED")["stored"] == 10
    res = demo_client.get("/api/v1/screener", params={"universe": "US_ALL"}).json()
    assert res["source"] == "store" and len(res["rows"]) == 10 and not math.isnan(res["rows"][0]["last"])
