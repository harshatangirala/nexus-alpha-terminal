"""Tangirala Terminal: formulas, universe mapping, board stream handling and scanner rules."""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from nexus.contracts import DataStatus, Provenance, Quote
from nexus.tangirala import calc
from nexus.tangirala.board import FIELDS, Row, TangiralaBoard, aggregate, day_open_ts, ist_minutes, is_session_ts
from nexus.tangirala.registry import BUCKETS, INDICES, slug
from nexus.tangirala.universe import Universe, read_constituents


# ------------------------------------------------------------------ calc
def test_cum_volume_share_is_monotone_and_bounded():
    xs = [calc.cum_volume_share(m) for m in range(-5, 400, 5)]
    assert xs[0] == 0.0 and xs[-1] == 1.0
    assert all(b >= a for a, b in zip(xs, xs[1:]))
    assert calc.cum_volume_share(15) == pytest.approx(0.11)
    assert calc.cum_volume_share(22.5) == pytest.approx(0.14)


def test_rsi_matches_wilder_reference():
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    assert calc.rsi(closes, 14) == pytest.approx(70.46, abs=0.05)       # Wilder's classic worked example
    assert calc.rsi(closes[:10], 14) is None
    assert calc.rsi([1.0] * 20, 14) == 50.0
    assert calc.rsi([float(i) for i in range(20)], 14) == 100.0


def test_ema_series():
    e = calc.ema_series([1.0, 2.0, 3.0], 3)
    assert e == pytest.approx([1.0, 1.5, 2.25])


def test_split_cut_and_daily_context_ignore_old_basis():
    bars = []
    t = 1_700_000_000
    for i in range(30):                           # 1,000 then a 1:5 split to 200
        px = 1000.0 + i if i < 20 else 200.0 + i
        bars.append((t + i * 86400, px, px * 1.01, px * 0.99, px, 1000.0 + i))
    assert calc.split_cut([b[4] for b in bars]) == 20
    ctx = calc.daily_context(bars)
    assert ctx["basis_break"] is True
    assert ctx["hi52"] < 300                      # pre-split highs are not comparable and are excluded
    assert ctx["pdc"] == bars[-1][4] and ctx["pdh"] == bars[-1][2]
    assert ctx["avg_vol20"] == pytest.approx(sum(b[5] for b in bars[20:]) / 10)


def test_daily_context_atr_and_returns():
    bars = [(i * 86400, 100.0, 102.0, 98.0, 100.0 + (i % 2), 10.0) for i in range(40)]
    ctx = calc.daily_context(bars)
    assert ctx["atr_pct"] == pytest.approx(4.0 / bars[-1][4] * 100, rel=0.05)
    assert ctx["r5d"] == pytest.approx((bars[-1][4] / bars[-6][4] - 1) * 100)
    assert ctx["sma20"] is not None and ctx["sma200"] is None


def test_sigma_move_scales_with_sqrt_time():
    a = calc.sigma_move(1.0, 2.0, 15)
    b = calc.sigma_move(1.0, 2.0, 60)
    assert a == pytest.approx(b * 2)
    assert calc.sigma_move(None, 2.0, 5) is None and calc.sigma_move(1.0, None, 5) is None


def test_pct_and_rnd():
    assert calc.pct(110, 100) == pytest.approx(10.0)
    assert calc.pct(1, 0) is None and calc.pct(None, 1) is None
    assert calc.rnd(float("nan")) is None and calc.rnd(1.23456, 2) == 1.23


# ------------------------------------------------------------------ time helpers
def test_ist_session_helpers():
    t = datetime(2026, 12, 14, 3, 45, tzinfo=timezone.utc).timestamp()          # 09:15 IST, Monday
    assert ist_minutes(t) == 0 and is_session_ts(t)
    assert is_session_ts(t + 374 * 60) and not is_session_ts(t + 375 * 60)
    assert day_open_ts(t + 3600) == t
    sat = datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc).timestamp()
    assert not is_session_ts(sat)


def test_aggregate_buckets_on_utc_grid():
    bars = [(t, 1.0 + i, 2.0 + i, 0.5, 1.5 + i, 10.0) for i, t in enumerate(range(0, 3600, 900))]
    out = aggregate(bars, 1800)
    assert [b[0] for b in out] == [0, 1800]
    assert out[0][1] == 1.0 and out[0][4] == 2.5 and out[0][5] == 20.0 and out[0][2] == 3.0


# ------------------------------------------------------------------ registry / universe
def test_registry_is_consistent():
    names = [r[0] for r in INDICES]
    assert len(names) == len(set(names))
    ids = [r[3] for r in INDICES if r[3]]
    assert len(ids) == len(set(ids))
    assert len({slug(n) for n in names}) == len(names)
    assert {b[2] for b in BUCKETS} <= set(names)
    fams = {r[2] for r in INDICES if r[1] == "strategy"}
    assert {"Alpha", "Momentum", "Quality", "Value", "Low volatility"} <= fams


def _inst(sym, sid, isin=""):
    return SimpleNamespace(segment="NSE_EQ", symbol=sym, isin=isin, key=f"dhan:NSE_EQ:{sid}", name=sym)


def test_universe_maps_symbols_buckets_and_isin(tmp_path: Path):
    hdr = "Company Name,Industry,Symbol,Series,ISIN Code\n"
    (tmp_path / "ind_nifty100list.csv").write_text(hdr + "Alpha Ltd.,IT,AAA,EQ,INE1\nBeta Ltd.,Banks,BBB,EQ,INE2\n")
    (tmp_path / "ind_niftymidcap150list.csv").write_text(hdr + "Gamma Ltd.,Auto,CCC,EQ,INE3\n")
    (tmp_path / "ind_niftysmallcap250list.csv").write_text(hdr + "Renamed Ltd.,Auto,NEWNAME,EQ,INE4\nGhost,X,ZZZ,EQ,INE9\n")
    (tmp_path / "ind_niftymicrocap250_list.csv").write_text(hdr + "Sme Ltd.,X,SME1,SM,INE5\n")
    (tmp_path / "ind_nifty_Alpha_Index.csv").write_text(hdr + "Alpha Ltd.,IT,AAA,EQ,INE1\nGamma Ltd.,Auto,CCC,EQ,INE3\n")
    u = Universe(tmp_path)
    u.build([_inst("AAA", 1, "INE1"), _inst("BBB", 2, "INE2"), _inst("CCC", 3, "INE3"), _inst("OLDNAME", 4, "INE4"),
             _inst("SME1", 5, "INE5")])
    st = u.stocks
    assert st["dhan:NSE_EQ:1"].bucket == "LARGE" and st["dhan:NSE_EQ:3"].bucket == "MID"
    assert st["dhan:NSE_EQ:4"].bucket == "SMALL"                     # matched by ISIN after a symbol change
    assert "dhan:NSE_EQ:5" not in st                                 # SME series is not streamed
    assert "ZZZ" in u.unmapped
    alpha = u.by_id[slug("NIFTY ALPHA 50")]
    assert alpha.key == "dhan:IDX_I:12" and alpha.members == ["dhan:NSE_EQ:1", "dhan:NSE_EQ:3"]
    assert "dhan:IDX_I:12" in u.stream_keys() and "dhan:NSE_EQ:2" in u.stream_keys()
    meta = u.meta()
    assert any(i["family"] == "Momentum" for i in meta["indices"])


def test_read_constituents_handles_bom(tmp_path: Path):
    p = tmp_path / "x.csv"
    p.write_bytes("﻿Company Name,Industry,Symbol,Series,ISIN Code\nA,B,SYM,EQ,INE\n".encode("utf-8"))
    assert read_constituents(p)[0]["sym"] == "SYM"


# ------------------------------------------------------------------ board
class FakeHub:
    def __init__(self):
        self.keys = {}

    def set_system_keys(self, owner, keys):
        self.keys[owner] = set(keys)


def _board(tmp_path: Path, wall_ref: list) -> TangiralaBoard:
    catalog = SimpleNamespace(_values=lambda: [], get=lambda k: None)
    provider = SimpleNamespace(_stream_state={})
    clock = lambda: datetime.fromtimestamp(wall_ref[0], tz=timezone.utc)  # noqa: E731
    b = TangiralaBoard(catalog=catalog, provider=provider, hub=FakeHub(), clock=clock, cache_dir=tmp_path,
                       data_dir=tmp_path, masters_ready=lambda: True, wall=lambda: wall_ref[0])
    r = Row(0, "dhan:NSE_EQ:1", "TEST", "S")
    b.rows, b.by_key = [r], {r.key: r}
    from nexus.tangirala.board import AlertStore
    b.store = AlertStore(tmp_path / "tt.db")
    b.day = b._today()
    return b


def _q(price, vol, hi=None, lo=None, pc=100.0, op=100.0, status=DataStatus.LIVE):
    return Quote(key="dhan:NSE_EQ:1", symbol="TEST", currency="INR", last=price, prev_close=pc, open=op,
                 high=hi if hi is not None else price, low=lo if lo is not None else min(price, op), volume=vol,
                 prov=Provenance(provider="dhan", status=status, observed_at=datetime.now(timezone.utc)))


def test_board_builds_bars_from_stream_and_ignores_repeats(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 4, 30, 5, tzinfo=timezone.utc).timestamp()      # 10:00:05 IST
    wall = [t0]
    b = _board(tmp_path, wall)
    r = b.rows[0]
    asyncio.run(b.on_quote(_q(100.0, 1000)))
    v1 = b.version
    asyncio.run(b.on_quote(_q(100.0, 1000)))                       # identical REST re-ingest: no change
    assert b.version == v1
    wall[0] += 10
    asyncio.run(b.on_quote(_q(101.0, 1500)))
    assert len(r.m1) == 1 and r.m1[-1][4] == 101.0 and r.m1[-1][5] == 500.0
    wall[0] += 60
    asyncio.run(b.on_quote(_q(102.0, 1700, hi=102.0)))
    assert len(r.m1) == 2 and r.m1[-1][5] == 200.0 and r.b5[-1][5] == 700.0
    rows, ver = b.delta(v1)
    assert rows and rows[0][0] == 0 and len(rows[0]) == len(FIELDS) + 1


def test_scanner_fires_big_move_once_and_persists(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc).timestamp()          # 10:30 IST
    wall = [t0]
    b = _board(tmp_path, wall)
    r = b.rows[0]
    r.ctx = {"pdc": 100.0, "atr_pct": 2.0, "avg_vol20": 1_000_000.0, "hi52": 200.0, "lo52": 50.0, "pdh": 101.0, "pdl": 99.0}
    asyncio.run(b.on_quote(_q(100.5, 10_000)))
    b.scan()
    wall[0] += 5
    asyncio.run(b.on_quote(_q(105.5, 20_000)))
    b.scan()
    rules = [a["rule"] for a in b.alerts]
    assert "BIG_UP" in rules and "PDH_BRK" in rules
    n = len(b.alerts)
    wall[0] += 5
    asyncio.run(b.on_quote(_q(105.6, 21_000)))
    b.scan()
    big = [a for a in b.alerts if a["rule"] == "BIG_UP"]
    assert len(big) == 1 and big[0]["x"]["step"] == 5                 # 3% and 5% crossed together: one alert, top step
    assert len(b.alerts) == n
    assert len(b.store.day(b.day)) == len(b.alerts)
    wall[0] += 5
    asyncio.run(b.on_quote(_q(108.5, 22_000)))
    b.scan()
    assert [a["x"]["step"] for a in b.alerts if a["rule"] == "BIG_UP"] == [5, 8]
    wall[0] += 5
    asyncio.run(b.on_quote(_q(104.0, 23_000)))                     # falls back through 5%: no new alert
    b.scan()
    assert len([a for a in b.alerts if a["rule"] == "BIG_UP"]) == 2


def test_stale_rest_volume_is_not_counted_twice(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 4, 30, 5, tzinfo=timezone.utc).timestamp()      # 10:00:05 IST
    wall = [t0]
    b = _board(tmp_path, wall)
    r = b.rows[0]
    asyncio.run(b.on_quote(_q(100.0, 1000)))
    wall[0] += 5
    asyncio.run(b.on_quote(_q(100.1, 1500)))                       # stream: +500
    wall[0] += 5
    asyncio.run(b.on_quote(_q(100.05, 1400)))                      # older REST snapshot: ignored for volume
    wall[0] += 5
    asyncio.run(b.on_quote(_q(100.2, 1600)))                       # stream: +100, not +200
    assert sum(bar[5] for bar in r.m1) == 600.0
    wall[0] = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc).timestamp()     # next day 08:30 IST, before the open
    asyncio.run(b.on_quote(_q(100.0, 50)))
    assert r.cum_vol == 50.0                                       # a new day's counter resets the baseline


def test_scanner_momentum_burst_needs_volume_and_vwap(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc).timestamp()
    wall = [t0]
    b = _board(tmp_path, wall)
    r = b.rows[0]
    r.ctx = {"pdc": 100.0, "atr_pct": 1.0, "avg_vol20": 100_000.0, "hi52": 500.0, "lo52": 10.0}
    b.provider._stream_state["dhan:NSE_EQ:1"] = {"atp": 100.2}
    asyncio.run(b.on_quote(_q(100.0, 60_000)))
    b.scan()
    for i in range(1, 7):                                          # +1.2% over six minutes on heavy volume
        wall[0] += 60
        asyncio.run(b.on_quote(_q(100.0 + 0.2 * i, 60_000 + 20_000 * i, hi=100.0 + 0.2 * i)))
        b.scan()
    assert any(a["rule"] == "MOM_UP" for a in b.alerts), [a["rule"] for a in b.alerts]
    mom = next(a for a in b.alerts if a["rule"] == "MOM_UP")
    assert "VWAP" in mom["detail"] and mom["dir"] == 1


def test_scanner_is_quiet_without_context(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc).timestamp()
    wall = [t0]
    b = _board(tmp_path, wall)
    asyncio.run(b.on_quote(_q(100.0, 1000)))
    b.scan()
    wall[0] += 5
    asyncio.run(b.on_quote(_q(130.0, 2000)))
    b.scan()
    assert b.rows[0].d["chg"] == pytest.approx(30.0)
    assert not b.alerts                                            # no daily context yet: never alert on half data


def test_merge_seed_keeps_live_extremes(tmp_path: Path):
    t0 = datetime(2026, 12, 14, 5, 2, tzinfo=timezone.utc).timestamp()
    wall = [t0]
    b = _board(tmp_path, wall)
    r = b.rows[0]
    asyncio.run(b.on_quote(_q(100.0, 1000)))
    wall[0] += 30
    asyncio.run(b.on_quote(_q(103.0, 1100, hi=103.0)))
    forming = int(wall[0] // 300 * 300)
    seed = [(forming - 600, 99.0, 100.0, 98.0, 99.5, 50.0), (forming - 300, 99.5, 100.5, 99.0, 100.0, 60.0),
            (forming, 100.0, 101.0, 99.8, 100.5, 70.0)]
    b._merge_seed(r, seed)
    ts = [x[0] for x in r.b5]
    assert ts == sorted(ts) and len(ts) == 3
    assert r.b5[-1][1] == 100.0 and r.b5[-1][2] == 103.0 and r.b5[-1][5] == 170.0
    assert r.seeded
