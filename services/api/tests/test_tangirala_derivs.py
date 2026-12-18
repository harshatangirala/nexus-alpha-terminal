"""Tangirala Terminal derivatives: instrument-master parsing, futures metrics and buildup, option-chain analytics
(max pain, PCR, straddle, 25-delta skew, smile), the options desk scheduler and the option-chain rate gate."""
from __future__ import annotations

import asyncio
import csv
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from nexus.dhan.ratelimit import OptionChainGate
from nexus.tangirala.board import Row
from nexus.tangirala.derivs import Underlying, expiry_ts, load_derivs, month_label
from nexus.tangirala.optdesk import OptionsDesk, max_pain, parse_chain, smile, summarise

from tests.test_tangirala import _board

COLS = ["EXCH_ID", "SEGMENT", "SECURITY_ID", "INSTRUMENT", "UNDERLYING_SECURITY_ID", "UNDERLYING_SYMBOL", "SYMBOL_NAME",
        "LOT_SIZE", "SM_EXPIRY_DATE", "STRIKE_PRICE", "OPTION_TYPE"]


def _master(tmp_path: Path, rows: list[list]) -> Path:
    p = tmp_path / "master.csv"
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        w.writerows(rows)
    return p


# ------------------------------------------------------------------ master
def test_load_derivs_keeps_three_futures_and_drops_noise(tmp_path: Path):
    rows = [
        # NIFTY: four futures (only three kept, near first), two option expiries
        ["NSE", "D", "101", "FUTIDX", "26000", "NIFTY", "", "65", "2027-02-23", "", ""],
        ["NSE", "D", "100", "FUTIDX", "26000", "NIFTY", "", "65", "2026-12-29", "", ""],
        ["NSE", "D", "102", "FUTIDX", "26000", "NIFTY", "", "65", "2027-01-25", "", ""],
        ["NSE", "D", "103", "FUTIDX", "26000", "NIFTY", "", "65", "2027-03-30", "", ""],
        ["NSE", "D", "110", "OPTIDX", "26000", "NIFTY", "", "65", "2026-12-22", "26000", "CE"],
        ["NSE", "D", "111", "OPTIDX", "26000", "NIFTY", "", "65", "2026-12-15", "26000", "PE"],
        ["NSE", "D", "112", "OPTIDX", "26000", "NIFTY", "", "65", "2026-12-08", "26000", "PE"],   # expired
        # SENSEX trades on BSE only: an NSE row is ignored
        ["NSE", "D", "200", "FUTIDX", "1", "SENSEX", "", "20", "2026-12-24", "", ""],
        ["BSE", "D", "201", "FUTIDX", "1", "SENSEX", "", "20", "2026-12-24", "", ""],
        # stocks: NSE only, underlying must be a known equity, no far-dated test scrips
        ["NSE", "D", "300", "FUTSTK", "2885", "RELIANCE", "", "500", "2026-12-29", "", ""],
        ["NSE", "D", "301", "OPTSTK", "2885", "RELIANCE", "", "500", "2026-12-29", "1500", "CE"],
        ["BSE", "D", "302", "FUTSTK", "2885", "RELIANCE", "", "500", "2027-01-25", "", ""],
        ["NSE", "D", "400", "FUTSTK", "9999", "UNKNOWN", "", "100", "2026-12-29", "", ""],
        ["NSE", "D", "500", "FUTSTK", "2885", "TESTSCRIP", "", "1", "2036-12-29", "", ""],
        ["NSE", "D", "600", "FUTIDX", "1", "NOTANINDEX", "", "1", "2026-12-29", "", ""],
    ]
    unds = load_derivs(_master(tmp_path, rows), "2026-12-15", {"2885": "RELIANCE"})
    assert set(unds) == {"NIFTY", "SENSEX", "RELIANCE"}
    n = unds["NIFTY"]
    assert n.kind == "I" and n.spot_key == "dhan:IDX_I:13" and n.lot == 65
    assert [f.expiry for f in n.futs] == ["2026-12-29", "2027-01-25", "2027-02-23"]
    assert [f.series for f in n.futs] == [1, 2, 3]
    assert n.futs[0].key == "dhan:NSE_FNO:100"
    assert n.opt_expiries == ["2026-12-15", "2026-12-22"]
    s = unds["SENSEX"]
    assert s.exch == "BSE" and s.futs[0].key == "dhan:BSE_FNO:201"
    r = unds["RELIANCE"]
    assert r.kind == "S" and r.spot_key == "dhan:NSE_EQ:2885" and r.oc_seg == "NSE_FNO" and r.lot == 500
    assert [f.key for f in r.futs] == ["dhan:NSE_FNO:300"]


def test_expiry_is_1530_ist_and_month_label():
    assert datetime.fromtimestamp(expiry_ts("2026-12-29"), timezone.utc) == datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    assert month_label("2027-01-25") == "JAN"


# ------------------------------------------------------------------ chain analytics
def _side(ltp=None, iv=None, oi=None, vol=0, delta=None, pc=None, oic=None):
    return {"ltp": ltp, "iv": iv, "oi": oi, "vol": vol, "delta": delta, "pc": pc, "oic": oic}


def test_max_pain_matches_brute_force():
    rng = random.Random(7)
    for _ in range(40):
        ks = sorted(rng.sample(range(50, 151, 5), 12))
        rows = [(float(k), _side(oi=rng.choice([0, rng.randint(1, 900)])), _side(oi=rng.choice([0, rng.randint(1, 900)]))) for k in ks]
        if not any((r[1]["oi"] or r[2]["oi"]) for r in rows):
            continue

        def pay(x):
            return sum(max(0.0, x - k) * (c["oi"] or 0) + max(0.0, k - x) * (p["oi"] or 0) for k, c, p in rows)
        brute = min(ks, key=lambda x: (pay(x), x))
        assert pay(max_pain(rows)) == pytest.approx(pay(brute))
    assert max_pain([]) is None
    assert max_pain([(100.0, _side(oi=0), None)]) is None


def test_parse_chain_reads_sides_and_oi_change():
    payload = {"data": {"last_price": 101.5, "oc": {
        "100.000000": {"ce": {"last_price": 3.0, "previous_close_price": 2.5, "implied_volatility": 20.1, "oi": 500, "previous_oi": 300,
                              "volume": 40, "greeks": {"delta": 0.55}},
                       "pe": {"last_price": 1.5, "implied_volatility": 21.0, "oi": 700, "previous_oi": 900, "volume": 10}},
        "95.000000": {"ce": None, "pe": {"last_price": 0.4, "implied_volatility": 0}},
        "junk": {}}}}
    spot, rows = parse_chain(payload)
    assert spot == 101.5 and [r[0] for r in rows] == [95.0, 100.0]
    ce = rows[1][1]
    assert ce["chg"] == 20.0 and ce["oic"] == 200 and ce["delta"] == 0.55 and ce["iv"] == 20.1
    assert rows[1][2]["oic"] == -200 and rows[0][1] is None and rows[0][2]["iv"] is None


def _und(kind="I"):
    return Underlying("NIFTY", kind, "Nifty 50", "dhan:IDX_I:13", 13, "IDX_I", "NSE")


def test_summarise_levels_pcr_straddle_and_skew():
    now = expiry_ts("2026-12-22") - 7 * 86400
    rows = [
        (90.0, _side(ltp=11, iv=30, oi=100, vol=5, delta=0.85), _side(ltp=0.5, iv=26, oi=900, vol=50, delta=-0.24)),
        (95.0, _side(ltp=6.5, iv=24, oi=200, vol=5, delta=0.7), _side(ltp=1.4, iv=23, oi=400, vol=50, delta=-0.3)),
        (100.0, _side(ltp=3.0, iv=20, oi=600, vol=90, delta=0.52), _side(ltp=2.6, iv=22, oi=500, vol=80, delta=-0.48)),
        (105.0, _side(ltp=1.0, iv=19, oi=1200, vol=60, delta=0.26), _side(ltp=6.0, iv=24, oi=100, vol=5, delta=-0.72)),
        (110.0, _side(ltp=0.3, iv=21, oi=300, vol=0, delta=0.24), _side(ltp=10.5, iv=28, oi=50, vol=0, delta=-0.9)),
    ]
    s = summarise(_und(), "2026-12-22", 100.4, rows, now, 0.065, None)
    assert s["atm"] == 100.0 and s["atm_iv"] == 21.0
    assert s["straddle"] == 5.6 and s["em"] == pytest.approx(5.6 / 100.4 * 100, abs=0.01)
    assert s["pcr"] == pytest.approx(1950 / 2400, abs=1e-3)
    assert s["res"] == 105.0 and s["sup"] == 90.0
    # 25-delta strikes must have traded today: the 110 call (delta 0.24, no volume) is skipped for the 105 call
    assert s["rr25"] == pytest.approx(19 - 26) and s["fly25"] == pytest.approx((19 + 26) / 2 - 21)
    assert s["dte"] == pytest.approx(7.0, abs=1e-3) and s["iv_chg"] is None


def test_smile_takes_otm_side_inside_window():
    rows = [
        (50.0, _side(ltp=50, iv=90, vol=1), _side(ltp=0.05, iv=80, vol=1)),   # outside ±4σ window
        (95.0, _side(ltp=6, iv=24, vol=3), _side(ltp=1.2, iv=23, vol=9)),
        (100.0, _side(ltp=3, iv=20, vol=9), _side(ltp=2.6, iv=21, vol=9)),
        (105.0, _side(ltp=1, iv=19, vol=4), _side(ltp=6, iv=81, oi=50)),      # put has OI but no trade today: stale IV
        (108.0, _side(ltp=0.4, iv=None, vol=10), None),                     # no IV anywhere -> skipped
    ]
    sm = smile(rows, 99.0, 20.0, 7.0, "I")
    assert sm["k"] == [95.0, 100.0, 105.0]
    assert sm["otm"] == [23, 20, 19]          # put IV below spot, call IV at/above spot
    assert sm["pe"][2] is None and sm["ce"][0] == 24
    assert smile(rows, None, 20.0, 7.0, "I")["k"] == []


def test_summarise_ignores_untraded_sides_for_atm_iv_and_straddle():
    now = expiry_ts("2026-12-29") - 14 * 86400
    rows = [
        (73300.0, _side(ltp=1771, iv=27.2, oi=25), _side(ltp=4537, iv=81.0)),
        (73400.0, _side(ltp=917, iv=13.3, oi=50, vol=125), {**_side(ltp=4603, iv=81.3), "bid": 700.0, "ask": 760.0}),
        (73500.0, _side(ltp=836, iv=12.3, oi=50, vol=50), _side(ltp=4669, iv=81.5)),
    ]
    s = summarise(_und(), "2026-12-29", 73398.0, rows, now, 0.065, None)
    assert s["atm"] == 73400.0 and s["atm_iv"] == 13.3        # the untraded put's 81% is ignored
    assert s["straddle"] == pytest.approx(917 + 730)           # untraded put priced at its bid/ask mid
    rows[1] = (73400.0, _side(ltp=917, iv=13.3), _side(ltp=4603, iv=81.3))
    s = summarise(_und(), "2026-12-29", 73398.0, rows, now, 0.065, None)
    assert s["atm_iv"] == 12.3 and s["straddle"] is None       # next strike's traded call; no live put price


# ------------------------------------------------------------------ options desk scheduling
def _desk(now: float, session=True):
    board = SimpleNamespace(_tparts=lambda t: (600, session, None), by_key={}, derivs=None)
    d = OptionsDesk(provider=None, board=board, rate=0.065, wall=lambda: now)
    n = _und()
    n.opt_expiries = ["2026-12-15", "2026-12-22", "2026-12-29"]
    r = Underlying("RELIANCE", "S", "RELIANCE", "dhan:NSE_EQ:2885", 2885, "NSE_FNO", "NSE")
    r.opt_expiries = ["2026-12-29"]
    d.set_universe({"NIFTY": n, "RELIANCE": r})
    return d


def test_front_skips_an_expiry_that_settles_today():
    now = datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc).timestamp()      # 10:30 IST on expiry day
    d = _desk(now)
    assert d.front(d.unds["NIFTY"]) == "2026-12-22"
    assert d.expiries(d.unds["NIFTY"])[0] == "2026-12-15"
    assert d.chain("NIFTY", None)["exp"] == "2026-12-22"       # default view = front expiry


def test_due_orders_viewed_then_index_then_stock_and_respects_age():
    now = datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc).timestamp()
    d = _desk(now)
    assert d._due(now) == ("NIFTY", "2026-12-22", 2)          # nothing fetched: index front first
    d.mark_want("RELIANCE", "2026-12-29")
    assert d._due(now) == ("RELIANCE", "2026-12-29", 0)       # a chain someone is looking at jumps the queue
    d.chains[("RELIANCE", "2026-12-29")] = {"ts": now - 1, "closed": False}
    assert d._due(now)[2] == 2                                  # fresh: wait FAST_S before re-reading it
    d.chains[("RELIANCE", "2026-12-29")]["ts"] = now - d.FAST_S - 1
    assert d._due(now) == ("RELIANCE", "2026-12-29", 0)
    d.fail[("RELIANCE", "2026-12-29")] = now + 30               # backing off after an error
    assert d._due(now)[0] == "NIFTY"
    d.want.clear()
    d.fail.clear()
    for e in ("2026-12-15", "2026-12-22", "2026-12-29"):
        d.chains[("NIFTY", e)] = {"ts": now, "closed": False}
    assert d._due(now) is None                                  # stock chain 7 s old: inside its 300 s rotation
    d.chains[("RELIANCE", "2026-12-29")]["ts"] = now - d.STOCK_S - 1
    assert d._due(now) == ("RELIANCE", "2026-12-29", 3)         # indices fresh: the stock rotation runs


def test_due_after_close_fetches_once():
    now = datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc).timestamp()     # 16:30 IST
    d = _desk(now, session=False)
    for e in ("2026-12-15", "2026-12-22", "2026-12-29"):
        d.chains[("NIFTY", e)] = {"ts": now - 3600, "closed": True}
    d.chains[("RELIANCE", "2026-12-29")] = {"ts": now - 3600, "closed": False}    # fetched before the close
    assert d._due(now) == ("RELIANCE", "2026-12-29", 3)
    d.chains[("RELIANCE", "2026-12-29")]["closed"] = True
    assert d._due(now) is None


# ------------------------------------------------------------------ rate gate
def test_option_gate_spaces_calls_and_backs_off_on_805():
    clock = [1000.0]
    slept: list[float] = []

    async def sleep(s):
        slept.append(s)
        clock[0] += s

    g = OptionChainGate(min_gap_s=3.0, clock=lambda: clock[0], sleep=sleep)

    async def go():
        await g.acquire(("13", "2026-12-22"))
        await g.acquire(("25", "2026-12-22"))           # different underlying: still spaced by the global gap
    asyncio.run(go())
    assert clock[0] == pytest.approx(1003.0, abs=0.01)
    assert g.penalize() == 30.0 and g.gap_mult == 2.0
    assert g.penalize() == 60.0                          # repeated within the hour: doubles
    start = clock[0]
    asyncio.run(g.acquire(("27", "2026-12-22")))
    assert clock[0] - start == pytest.approx(60.0, abs=0.01)
    clock[0] += 4000                                     # an hour and more later: strikes and spacing reset
    assert g.penalize() == 30.0
    clock[0] += 1900
    t0 = clock[0]
    asyncio.run(g.acquire(("38", "2026-12-22")))
    asyncio.run(g.acquire(("442", "2026-12-22")))
    assert g.gap_mult == 1.0 and clock[0] - t0 == pytest.approx(3.0, abs=0.01)


# ------------------------------------------------------------------ futures metrics on the board
def _fut(b, last, pc, oi, poi, spot, days, uk="S", vol=1000.0, atp=None):
    now = b.wall()
    sp = Row(1, "dhan:NSE_EQ:2885", "RELIANCE", "S")
    sp.last = spot
    f = Row(2, "dhan:NSE_FNO:300", "RELIANCE DEC", "F")
    f.last, f.pc, f.oi, f.poi, f.vol, f.atp = last, pc, oi, poi, vol, atp if atp is not None else last
    f.fm = {"und": "RELIANCE", "spot": sp.key, "exp": "x", "exp_ts": now + days * 86400, "ser": 1, "lot": 500, "uk": uk, "inst": "FUTSTK"}
    b.rows += [sp, f]
    b.by_key.update({sp.key: sp, f.key: f})
    b._derive_fut(f, now)
    return f.d


@pytest.mark.parametrize("last,oi,bu", [(102, 1100, 1), (98, 1100, 2), (102, 900, 3), (98, 900, 4), (100.02, 1100, 0), (102, 1000.5, 0)])
def test_futures_buildup_quadrants(tmp_path: Path, last, oi, bu):
    wall = [datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc).timestamp()]
    b = _board(tmp_path, wall)
    d = _fut(b, last, 100.0, oi, 1000.0, 99.0, 14)
    assert d["bu"] == bu


def test_futures_basis_carry_and_oi_change(tmp_path: Path):
    wall = [datetime(2026, 12, 15, 5, 0, tzinfo=timezone.utc).timestamp()]
    b = _board(tmp_path, wall)
    d = _fut(b, 1010.0, 1000.0, 1200.0, 1000.0, 1000.0, 36.5, vol=2000.0, atp=1005.0)
    assert d["bas"] == pytest.approx(10.0) and d["basp"] == pytest.approx(1.0)
    assert d["cry"] == pytest.approx(math.log(1.01) / 0.1 * 100, abs=0.01)
    assert d["oic"] == pytest.approx(20.0) and d["chg"] == pytest.approx(1.0)
    assert d["val"] == pytest.approx(2000 * 1005 / 1e7, abs=0.01) and d["dte"] == pytest.approx(36.5)
    d2 = _fut(b, 1010.0, None, 1200.0, None, 1000.0, 1.0)          # no previous session; under two days: no carry
    assert d2["oic"] is None and d2["bu"] is None and d2["cry"] is None


