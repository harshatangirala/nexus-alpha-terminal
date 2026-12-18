"""Review 2026-12-18: the dashboard views (Evidence, Risk review, exposure) and the methods triage catalog."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_masterai import _fund  # noqa: E402

from nexus.masterai import governor as G  # noqa: E402
from nexus.masterai import methods as M  # noqa: E402

T0 = datetime(2026, 11, 2, 4, 40, tzinfo=timezone.utc)                 # Mon 10:10 IST
EQ = {"key": "dhan:NSE_EQ:1", "sym": "AAA", "kind": "EQ", "product": "CNC", "lot": 1, "und": "AAA", "index": False,
      "spot_key": "dhan:NSE_EQ:1"}
FUT = {"key": "dhan:NSE_FNO:77", "sym": "AAA FUT", "kind": "FUT", "product": "FUT", "lot": 500, "und": "AAA", "index": False,
       "spot_key": "dhan:NSE_EQ:1"}


def _closed(bk, wall, agent, r, day):
    """One closed trade worth ``r`` R (risk Rs 10,000, gross = r x 10,000 + charges) opened on ``day``."""
    wall[0] = (T0 + timedelta(days=day)).timestamp()
    t = bk.new_trade(agent, "AAA", "EQ_CNC", 1, risk_inr=10_000.0)
    bk.fill(t, EQ, "buy", 100, 500.0, 500.0)
    chg = sum(lg.charges for lg in t.legs.values())
    exit_px = 500.0 + (r * 10_000.0 + 2 * chg) / 100                 # roughly r after both sides' charges
    bk.fill(t, EQ, "sell", 100, exit_px, exit_px)
    bk.finish(t, "test")


def test_evidence_view_on_a_fresh_fund_has_a_row_per_agent_and_a_clean_ledger(tmp_path):
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path, wall)
    ev = fund.evidence_view()
    assert len(ev["agents"]) == len(fund.agents) == ev["family"]
    assert all(r["n"] == 0 and r["promote_need"] is None and r["kill"] is False for r in ev["agents"])
    assert ev["fund"]["tear"] is None                                   # fewer than 3 sessions: no statistics, not zeros
    assert ev["ledger"]["live"]["ok"] and ev["ledger"]["shadow"]["ok"]
    assert ev["rl"]["gate_t"] > 2.0                                     # the family hurdle, not the single-test t of 2


def test_evidence_view_measures_a_shadow_record_on_sessions_and_a_live_loser_on_the_kill_bar(tmp_path):
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path, wall)
    for d in range(40):                                                 # 40 sessions, two trades each
        _closed(fund.shadow, wall, "ORB", 0.9, d)
        _closed(fund.shadow, wall, "ORB", 0.1, d)
    fund.gov.set_licence("VWAP_REV", G.LIVE, "test", 0.0)
    for d in range(60):
        _closed(fund.book, wall, "VWAP_REV", -1.6 if d % 2 else -0.4, d)
    wall[0] += 3600
    ev = {r["id"]: r for r in fund.evidence_view()["agents"]}
    orb, vw = ev["ORB"], ev["VWAP_REV"]
    assert orb["book"] == "shadow" and orb["n"] == 80 and orb["sessions"] == 40 and orb["next"] == G.PROBATION
    assert orb["mean_r"] == pytest.approx(0.5, abs=0.05) and orb["promote_need"] is not None and orb["promote_need_s"] is not None
    assert vw["book"] == "live" and vw["n"] == 60 and vw["kill"] is True and vw["kill_sum"] < 0
    assert vw["cusum"]["alarm"] is True and vw["psr"] < 0.05
    ledger = fund.evidence_view()["ledger"]
    assert ledger["live"]["ok"] and ledger["live"]["n_fills"] == 120 and ledger["shadow"]["n_fills"] == 160


def test_fund_tear_sheet_uses_daily_nav_against_nifty(tmp_path):
    from nexus.masterai.agents import INDEX_KEY
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path, wall)
    days = [(T0 + timedelta(days=i)).date() for i in range(30)]
    rng = np.random.default_rng(4)
    nifty = 26000 * np.cumprod(1 + rng.normal(0, 0.01, len(days)))
    nav = 5e6 * np.cumprod(1 + 0.5 * (nifty / np.r_[nifty[0], nifty[:-1]] - 1) + 0.0005)
    for d, v in zip(days, nav):
        ts = datetime(d.year, d.month, d.day, 10, tzinfo=timezone.utc).timestamp()
        fund.book.record_nav(ts, float(v), 0.0, 0.0, d.isoformat())
    t = [datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() for d in days]
    fund.hist.daily[INDEX_KEY] = np.column_stack([t, nifty, nifty, nifty, nifty, np.ones(len(t))])
    tear = fund.evidence_view()["fund"]["tear"]
    assert tear is not None and tear["beta"] == pytest.approx(0.5, abs=0.05)      # half the index move, recovered


def test_exposure_nets_a_hedged_pair_and_groups_gross_by_sector(tmp_path):
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path, wall)
    t = fund.book.new_trade("CARRY_ARB", "AAA", "CARRY", 1)
    fund.book.fill(t, EQ, "buy", 1000, 500.0, 500.0)
    fund.book.fill(t, FUT, "sell", 1000, 500.0, 500.0)
    x = fund.exposure()
    assert x["by_und"]["AAA"] == pytest.approx(1e6)                     # gross: both legs count against the 25% cap
    assert x["by_und_net"]["AAA"] == pytest.approx(0.0) and x["net"] == pytest.approx(0.0)
    assert x["by_sector"] == {"Tech": pytest.approx(1e6)}


def test_risk_review_prices_liquidation_and_reads_range_volatility(tmp_path):
    from nexus.masterai.agents import INDEX_KEY
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path, wall)
    n = 90
    rng = np.random.default_rng(5)
    c = 500.0 * np.cumprod(1 + rng.normal(0, 0.015, n))
    ts = np.arange(n) * 86400.0 + 1.7e9
    fund.hist.daily["dhan:NSE_EQ:1"] = np.column_stack([ts, c, c * 1.01, c * 0.99, c, np.full(n, 2e4)])
    fund.hist.daily[INDEX_KEY] = np.column_stack([ts, c * 52, c * 52.5, c * 51.5, c * 52, np.ones(n)])
    t = fund.book.new_trade("MOM_12_1", "AAA", "EQ_CNC", 1)
    fund.book.fill(t, EQ, "buy", 20_000, 500.0, 500.0)                 # Rs 1 crore against about Rs 1 crore of ADV
    rv = fund._risk_review([], {})
    row = rv["liquidity"]["rows"][0]
    assert row["sym"] == "AAA" and row["days_to_liquidate"] > 1.0 and row["impact_bps"] > 50
    assert rv["liquidity"]["lvar_extra_inr"] == pytest.approx(row["notional"] * row["impact_bps"] / 1e4, rel=0.01)
    assert rv["ohlc_vol"]["NIFTY"]["yz"] is not None and "BANKNIFTY" not in rv["ohlc_vol"]
    assert rv["christoffersen"] is None                                 # no VaR history: N/A, not a pass
    assert rv["data_quality"]["totals"] is not None


# ------------------------------------------------------------------ methods triage
def test_every_vocabulary_term_has_exactly_one_verdict_with_a_reason():
    rows = M.catalog()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) == len(M._terms()) == 499
    assert set(ids) == set(M._terms())
    for r in rows:
        assert r["status"] in M.STATUSES, r
        assert r["why"] and "@" not in r["why"], r                     # every reason code resolved to text
        if r["status"] in ("BUILT", "ADDED", "TESTED"):
            assert r["where"], r


def test_every_built_or_added_claim_points_at_a_file_and_symbol_that_exist():
    for r in M.catalog():
        for w in r["where"]:
            path, _, sym = w.partition(":")
            f = M.REPO / path
            assert f.is_file(), (r["id"], path)
            if sym:
                assert sym in f.read_text(encoding="utf-8", errors="replace"), (r["id"], path, sym)


def test_factory_verdicts_are_read_from_the_stored_run():
    ref = M.factory_reference()
    assert ref is not None and ref["fno"]["n_trials"] == 80
    for uni in ("fno", "all"):
        passed = sorted(r["id"] for r in ref[uni]["rows"] if r["verdict"] == "SHADOW CANDIDATE")
        assert passed == sorted(ref[uni]["candidates"])
    over = M.factory_summary("OVERNIGHT", ref)
    assert over.startswith("fno (214 stocks") and "0/2 pass" in over and "dead lately" in over
    assert "3/4 pass" in M.factory_summary("VOL_SHOCK", ref)
    assert M.factory_summary("VRP", ref).startswith("fno: no data")
    assert M.factory_summary("OVERNIGHT", {}) is None                   # no stored run: no result, never a filler
    rows = {r["id"]: r for r in M.catalog()}
    assert rows["S1.1.19"]["status"] == "TESTED" and rows["S1.1.19"]["result"] == over


def test_methods_view_counts_add_up():
    v = M.methods_view()
    assert sum(v["counts"].values()) == v["n"] == 499
    assert v["factory_ref"]["file"] == "docs/strategies/factory_2026-12-18.json"


def _conversion(fund, wall):
    """PARITY_ARB's shape: long NIFTY future, long put, short call at the same strike (delta about zero)."""
    from nexus.masterai.fund import YEAR_S, expiry_ts
    from nexus.options import bs_price
    fut = {"key": "dhan:NSE_FNO:500", "sym": "NIFTY DEC FUT", "kind": "FUT", "product": "FUT", "lot": 75, "und": "NIFTY",
           "index": True, "spot_key": "dhan:IDX_I:13", "expiry": "2026-12-29"}
    opt = {"product": "OPT", "lot": 75, "und": "NIFTY", "index": True, "spot_key": "dhan:IDX_I:13", "expiry": "2026-12-22",
           "strike": 26000.0}
    ce = {**opt, "key": "dhan:NSE_FNO:901", "sym": "NIFTY 26000 CE", "kind": "CE"}
    pe = {**opt, "key": "dhan:NSE_FNO:902", "sym": "NIFTY 26000 PE", "kind": "PE"}
    t_y = (expiry_ts("2026-12-22") - wall[0]) / YEAR_S
    px = {k: bs_price(26000.0, 26000.0, t_y, fund.rate, fund._q(ce), 0.13, k[0]) for k in ("C", "P")}
    t = fund.book.new_trade("PARITY_ARB", "NIFTY", "PARITY", 1)
    fund.book.fill(t, fut, "buy", 75, 26100.0, 26100.0)
    fund.book.fill(t, pe, "buy", 75, px["P"], px["P"])
    fund.book.fill(t, ce, "sell", 75, px["C"], px["C"])
    return t


def test_a_hedged_option_package_nets_out_on_deltas_from_its_own_prices(tmp_path):
    wall = [T0.timestamp()]
    fund, _s, n, _f = _fund(tmp_path, wall)
    _conversion(fund, wall)
    fund.leg_iv.clear()                                                 # after a restart: no implied vols cached yet
    x = fund.exposure()
    assert x["net_unknown"] == [] and abs(x["by_und_net"]["NIFTY"]) < 0.02 * 75 * 26100     # about zero, not +Rs 19.6 L
    assert fund.leg_iv["dhan:NSE_FNO:901"] == pytest.approx(0.13, abs=1e-3)               # vol implied from the leg's price
    n.last = 0.0                                                        # no live spot (pre-market after a restart)
    fund.leg_iv.clear()
    y = fund.exposure()
    assert y["by_und_net"]["NIFTY"] is None and y["net_unknown"] == ["NIFTY"]             # N/A, never "all future"
    assert y["net"] == pytest.approx(0.0)


def test_risk_snapshot_without_live_spots_reports_replay_and_es_as_missing(tmp_path):
    import asyncio
    wall = [T0.timestamp()]
    fund, s, n, _f = _fund(tmp_path, wall)
    t = fund.book.new_trade("MOM_12_1", "AAA", "EQ_CNC", 1)
    fund.book.fill(t, EQ, "buy", 100, 500.0, 500.0)
    s.last = n.last = 0.0
    asyncio.run(fund._compute_risk(wall[0]))
    snap = fund.risk_snap
    assert snap["priced_legs"] == 0 and snap["book_legs"] == 1
    assert snap["replay"] is None and snap["es_split"] is None          # not ten rows of Rs 0
    assert fund._risk_interval(False) == 120.0                          # unpriced legs: try again soon, not in an hour
    fund.risk_snap = {**snap, "priced_legs": 1}
    assert fund._risk_interval(False) == 3600.0 and fund._risk_interval(True) == 120.0


def _export_setup(tmp_path, n=20):
    from types import SimpleNamespace
    wall = [T0.timestamp()]
    fund, *_ = _fund(tmp_path / "fund", wall)
    fund.board.universe.stocks = {f"dhan:NSE_EQ:{i}": SimpleNamespace(sym=f"S{i:02d}", industry="Tech", bucket="mid") for i in range(n)}
    base = tmp_path / "drive"
    (base / "data").mkdir(parents=True)
    return fund, base


def test_a_failed_long_export_never_overwrites_the_previous_one(tmp_path):
    import asyncio
    import json as _json

    from nexus.masterai.history import HistoryStore
    fund, base = _export_setup(tmp_path)
    good = {f"S{i:02d}": np.ones((3000, 6)) for i in range(20)}
    HistoryStore._save(base / "data" / "daily_long.npz", good)
    (base / "data" / "meta_long.json").write_text(_json.dumps({k: {"kind": "S"} for k in good}), encoding="utf-8")
    before = (base / "data" / "daily_long.npz").read_bytes()

    async def offline(key, daily, days):                                # the morning of 2026-12-18: no DNS
        raise OSError("No such host is known")
    fund.hist.fetch = offline
    fund.long_state = {"state": "running", "done": 0, "total": 0, "errors": 0, "last_error": None}
    asyncio.run(fund._long_export(base, asyncio.Event()))
    assert (base / "data" / "daily_long.npz").read_bytes() == before    # the 17-year file survives
    assert fund.long_state["state"] == "failed" and "kept" in fund.long_state["last_error"]

    async def partial(key, daily, days):                                # half the names come back: still refused
        if key.endswith(("1", "3", "5", "7", "9")):
            raise OSError("timeout")
        return [[1.7e9 + 86400 * i, 1, 1, 1, 1, 1] for i in range(10)]
    fund.hist.fetch = partial
    fund.long_state = {"state": "running", "done": 0, "total": 0, "errors": 0, "last_error": None}
    asyncio.run(fund._long_export(base, asyncio.Event()))
    assert (base / "data" / "daily_long.npz").read_bytes() == before and fund.long_state["state"] == "failed"


def test_a_complete_long_export_replaces_the_files(tmp_path):
    import asyncio
    import json as _json
    fund, base = _export_setup(tmp_path)

    async def ok(key, daily, days):
        return [[1.7e9 + 86400 * i, 1, 1, 1, 1, 1] for i in range(10)]
    fund.hist.fetch = ok
    fund.long_state = {"state": "running", "done": 0, "total": 0, "errors": 0, "last_error": None}
    asyncio.run(fund._long_export(base, asyncio.Event()))
    assert fund.long_state["state"] == "done" and fund.long_state["stocks"] == 20
    meta = _json.loads((base / "data" / "meta_long.json").read_text(encoding="utf-8"))
    assert sum(1 for m in meta.values() if m["kind"] == "S") == 20
