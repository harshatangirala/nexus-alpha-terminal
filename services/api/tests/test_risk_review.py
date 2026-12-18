"""Risk desk additions (2026-12-17): historical replay, ES contributions, Christoffersen, data quality."""
from __future__ import annotations

import numpy as np
import pytest

from nexus.masterai import risk as R


def _eq(und, qty):
    return {"inst": {"und": und, "kind": "EQ", "key": f"k:{und}"}, "qty": qty}


def test_replay_moves_a_long_book_by_beta_times_the_episode_and_prefers_own_history():
    legs = [_eq("AAA", 100), _eq("BBB", -50)]
    spots = {"AAA": 1000.0, "BBB": 400.0}
    out = R.replay_episodes(legs, spots, {"AAA": 1.2, "BBB": 0.8}, 0.0, 0.06, lambda lg: 0.0)
    covid = next(x for x in out if x["name"] == "COVID crash 2020")
    assert covid["pnl"] == pytest.approx(1000 * 100 * 1.2 * -0.3724 + 400 * -50 * 0.8 * -0.3724)
    own = R.replay_episodes(legs, spots, {}, 0.0, 0.06, lambda lg: 0.0, own_moves={"COVID crash 2020": {"AAA": -0.5}})
    c2 = next(x for x in own if x["name"] == "COVID crash 2020")
    assert c2["pnl"] == pytest.approx(1000 * 100 * -0.5 + 400 * -50 * -0.3724) and c2["basis"] == "own history"
    assert all(-0.5 <= x["vol_shock"] <= 1.5 for x in out)


def test_es_contributions_add_up_to_the_book_es():
    rng = np.random.default_rng(0)
    m = rng.normal(0, 0.01, 501)
    closes = {u: 100 * np.exp(np.cumsum(b * m + rng.normal(0, s, 501))) for u, b, s in (("AAA", 1.0, 0.01), ("BBB", 0.5, 0.02), ("CCC", 1.5, 0.005))}
    legs = [_eq("AAA", 100), _eq("BBB", 200), _eq("CCC", -80)]
    spots = {u: float(c[-1]) for u, c in closes.items()}
    res = R.es_contributions(legs, spots, closes, 0.0, 0.06, lambda lg: 0.0)
    assert sum(p["es"] for p in res["parts"]) == pytest.approx(res["es"], rel=1e-9)
    assert res["diversification"] >= -1e-9                                 # ES is subadditive


def test_christoffersen_flags_clustered_breaches_but_not_scattered_ones():
    scattered = [False] * 250
    for i in (20, 70, 130, 190, 240):
        scattered[i] = True
    clustered = [False] * 250
    for i in (100, 101, 102, 103, 104):
        clustered[i] = True
    a, b = R.christoffersen(scattered), R.christoffersen(clustered)
    assert a["p_ind"] > 0.3 and b["p_ind"] < 0.01
    assert a["breaches"] == b["breaches"] == 5
    assert R.christoffersen([False] * 10) is None


def test_data_quality_flags_but_keeps_crashes_and_counts_missing_sessions():
    t = np.arange(10, dtype=float) * 86400
    idx = np.column_stack([t, np.full(10, 100.0), np.full(10, 101.0), np.full(10, 99.0), np.full(10, 100.0), np.zeros(10)])
    c = np.array([100, 101, 102, 70, 71, 72, 73, 74, 75, 76], float)
    a = np.column_stack([t, c, c * 1.01, c * 0.99, c, np.full(10, 1e5)])
    a = np.delete(a, [5, 6, 7], axis=0)                                    # three sessions missing
    a[0, 1] = 200.0                                                        # open above the high
    dq = R.data_quality({"IDX": idx, "AAA": a}, index_key="IDX")
    row = dq["flagged"][0]
    assert row["key"] == "AAA" and row["ohlc_bad"] == 1 and row["missing"] == 3 and len(row["jumps"]) == 1
    assert row["jumps"][0]["move"] == pytest.approx(-0.3137, abs=1e-3)
