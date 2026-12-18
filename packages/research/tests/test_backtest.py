import numpy as np
import pandas as pd
import pytest

from nexus_research.backtest import SimConfig, equal_weight, simulate, top_k_weights


def market(n=30, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-01", periods=n)
    closes = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, (n, 2)), 0)), index=idx, columns=["A", "B"])
    opens = closes.shift(1).fillna(closes.iloc[0]) * (1 + rng.normal(0, 0.002, (n, 2)))
    vols = pd.DataFrame(1e7, index=idx, columns=["A", "B"])
    return opens, closes, vols


def test_fills_at_next_open_without_costs():
    o, c, v = market()
    t = pd.DataFrame({"A": [1.0], "B": [0.0]}, index=[c.index[15]])
    r = simulate(o, c, v, t, SimConfig(fees=False, execution_costs=False, capital=1e6))
    shares = 1e6 / o["A"].iloc[16]                               # bought at the NEXT session's open
    assert r.nav.iloc[16] == pytest.approx(shares * c["A"].iloc[16])
    assert r.nav.iloc[15] == pytest.approx(1e6)                   # nothing happens on the decision day itself


def test_costs_and_stress_reduce_nav_monotonically():
    o, c, v = market()
    t = equal_weight(pd.DataFrame(1.0, index=c.index[::5], columns=c.columns))
    t = top_k_weights(pd.DataFrame(np.random.default_rng(1).normal(size=(len(t), 2)), index=t.index, columns=c.columns), 1)
    navs = [simulate(o, c, v, t, SimConfig(stress=s, spread_bps=10)).nav.iloc[-1] for s in (1, 2, 3)]
    free = simulate(o, c, v, t, SimConfig(fees=False, execution_costs=False)).nav.iloc[-1]
    assert free > navs[0] > navs[1] > navs[2]
    r1 = simulate(o, c, v, t, SimConfig(stress=1, spread_bps=10, fees=False))
    r2 = simulate(o, c, v, t, SimConfig(stress=2, spread_bps=10, fees=False))
    assert r2.costs["spread"] == pytest.approx(2 * r1.costs["spread"], rel=0.05)


def test_participation_cap_and_invalid_inputs():
    o, c, v = market()
    v[:] = 100.0                                                   # illiquid: 5% of 100 shares per day
    t = pd.DataFrame({"A": [1.0], "B": [0.0]}, index=[c.index[15]])
    r = simulate(o, c, v, t, SimConfig())
    assert r.unfilled_notional > 0.99e6 * 0.9
    with pytest.raises(ValueError):
        simulate(o, c, v, pd.DataFrame({"A": [-0.5], "B": [0.5]}, index=[c.index[15]]), SimConfig())
    with pytest.raises(ValueError):
        simulate(o, c, v, pd.DataFrame({"A": [0.8], "B": [0.8]}, index=[c.index[15]]), SimConfig())


def test_no_fill_at_missing_open():
    o, c, v = market()
    o.loc[o.index[16], "A"] = np.nan
    t = pd.DataFrame({"A": [1.0], "B": [0.0]}, index=[c.index[15]])
    r = simulate(o, c, v, t, SimConfig(fees=False, execution_costs=False))
    assert r.trades == 0 and r.nav.iloc[-1] == pytest.approx(1e6)


def test_india_fees_apply_whole_shares():
    o, c, v = market()
    t = pd.DataFrame({"A": [1.0], "B": [0.0]}, index=[c.index[15]])
    r = simulate(o * 10, c * 10, v, t, SimConfig(market="IN", execution_costs=False))
    assert r.costs["fees"] > 1000                                   # 0.1% STT + stamp on Rs 10 lakh
