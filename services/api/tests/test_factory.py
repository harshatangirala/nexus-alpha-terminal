"""Strategy factory (nexus/strategies/factory.py): registry and trial accounting, point-in-time signals, the gate."""
from __future__ import annotations

import numpy as np
import pytest

from nexus.strategies import factory as F


def _panel(T=900, N=40, drift_sd=0.0, mkt_sd=0.008, seed=0, drift_until=None):
    rng = np.random.default_rng(seed)
    mu = rng.normal(0.0, drift_sd, N)                                    # persistent per-stock drift = momentum
    m = rng.normal(0.0003, mkt_sd, T)
    on = np.ones((T, 1)) if drift_until is None else (np.arange(T) < drift_until)[:, None].astype(float)
    r = on * mu + m[:, None] + rng.normal(0, 0.015, (T, N))
    c = 100 * np.exp(np.cumsum(r, axis=0))
    o = c * np.exp(rng.normal(0, 0.003, (T, N)))
    t = (1_600_000_000 + 86400 * np.arange(T)).astype(float)
    idx = np.column_stack([t, *(100 * np.exp(np.cumsum(m))[None, :].repeat(4, 0)), np.ones(T)])
    stocks = {f"S{j:02d}": np.column_stack([t, o[:, j], c[:, j], c[:, j], c[:, j], rng.uniform(1e5, 2e5, T)]) for j in range(N)}
    return F.Panel.from_arrays(idx, stocks, {f"S{j:02d}": f"IND{j % 5}" for j in range(N)})


def test_registry_counts_every_variant_including_those_without_data():
    reg = F.registry()
    assert len(reg) == sum(len(f.variants()) for f in F.FAMILIES)
    assert len({v.id for v in reg}) == len(reg)
    missing = [v for v in reg if not v.available]
    assert missing and all(v.needs for v in missing)                     # carry, VRP, skew, OI, events, fundamentals
    assert {"CARRY_BASIS", "VRP", "QUALITY_VALUE"} <= {v.family for v in missing}


@pytest.mark.parametrize("v", [v for v in F.registry() if v.available and v.family not in ("IDX_TSMOM", "TOM", "PRE_HOLIDAY")],
                         ids=lambda v: v.id)
def test_signals_are_point_in_time(v):
    """Changing every price AFTER session t0 must not change any signal at or before t0."""
    p = _panel(T=420, N=24, seed=1)
    t0 = 330
    s1 = F.signal(p, v)
    p2 = _panel(T=420, N=24, seed=1)
    p2.c[t0 + 1:] *= 1.7
    p2.o[t0 + 1:] *= 0.6
    p2.v[t0 + 1:] *= 9.0
    s2 = F.signal(p2, v)
    assert np.allclose(s1[:t0 + 1], s2[:t0 + 1], equal_nan=True)


def test_book_is_dollar_neutral_and_lagged():
    w = F._rank_weights(np.arange(20, dtype=float), 0.2)
    assert w.sum() == pytest.approx(0.0) and np.abs(w).sum() == pytest.approx(1.0)
    assert (w[-4:] > 0).all() and (w[:4] < 0).all()
    # a signal that would be perfect with no lag (tomorrow's return) earns nothing once lagged correctly
    p = _panel(T=500, N=30, seed=2)
    v = F.Variant("ST_REV", (("hold", 1), ("look", 1), ("q", 0.2)))
    bt = F.backtest(p, v, cost=0.0)
    assert abs(float(np.mean(bt["gross"][260:]))) < 5e-4


def test_noise_produces_no_candidates():
    res = F.evaluate(_panel(T=900, N=40, seed=3), s_blocks=8)
    assert res["n_trials"] == len(F.registry())
    assert res["candidates"] == []
    assert all(r["verdict"] in ("REJECTED", "NO DATA") for r in res["rows"])
    assert res["hurdle_t"] >= 3.0


def test_a_planted_momentum_edge_is_found():
    res = F.evaluate(_panel(T=900, N=40, drift_sd=0.0015, seed=4), s_blocks=8)
    mom = [c for c in res["candidates"] if c.startswith("XS_MOM")]
    assert mom, [(r["id"], r.get("why")) for r in res["rows"] if r["family"] == "XS_MOM"]
    assert res["pbo"]["XS_MOM"] < 0.5


def test_an_edge_that_died_halfway_mostly_fails_the_recency_gate():
    """Momentum that stops before the latest half of the evaluated sample (rows 260-1300, half from 780). The full
    sample passes the hurdle; the latest half is pure noise, so t >= 2 there happens by chance only (about 2-3% per
    independent variant, more often for a family of near-duplicates that move together). The gate is a filter: the
    error control after it is the shadow ladder's always-valid test."""
    passed = total = 0
    for seed in (6, 7, 8):
        res = F.evaluate(_panel(T=1300, N=40, drift_sd=0.0015, seed=seed, drift_until=700), s_blocks=8)
        mom = [r for r in res["rows"] if r["family"] == "XS_MOM"]
        assert max(r["t_nw"] for r in mom) > res["hurdle_t"]              # the full sample alone would have passed
        passed += sum(r["verdict"] == "SHADOW CANDIDATE" for r in mom)
        total += len(mom)
    assert passed / total <= 0.25


def test_gap_reversal_is_not_testable_on_daily_bars():
    gap = [v for v in F.registry() if v.family == "GAP_REV"]
    assert gap and not any(v.available for v in gap) and "5-minute" in gap[0].needs


def test_costs_are_charged_on_turnover():
    p = _panel(T=500, N=30, seed=5)
    v = F.Variant("ST_REV", (("hold", 1), ("look", 1), ("q", 0.1)))
    a, b = F.backtest(p, v, cost=0.0), F.backtest(p, v, cost=0.001)
    assert np.allclose(a["r"] - b["r"], 0.001 * a["turnover"])
    assert F.oneway_cost("futures") > 0


# ---------------------------------------------------------------- families added 2026-12-18 (methods triage)
def _weekday_sessions(start: str, end: str, holidays: tuple = ()) -> np.ndarray:
    d = np.arange(np.datetime64(start), np.datetime64(end))
    d = d[np.is_busday(d) & ~np.isin(d, np.array(holidays, dtype="datetime64[D]"))]
    return d.astype("datetime64[s]").astype(np.int64).astype(float)


def test_calendar_families_mark_month_turns_and_holiday_eves_from_the_published_calendar():
    t = _weekday_sessions("2025-01-01", "2025-03-08", holidays=("2025-01-27", "2025-02-26"))
    day = lambda x: str(np.datetime64(int(x), "s").astype("datetime64[D]"))      # noqa: E731
    tom = {day(x) for x, h in zip(t, F.calendar_weights(t, "TOM", {"post": 2})) if h}
    assert tom == {"2025-01-02", "2025-01-31", "2025-02-03", "2025-02-04", "2025-02-28", "2025-03-03", "2025-03-04"}
    # 2025-01-01 is the first row: there is no prior close to earn from
    eve = {day(x) for x, h in zip(t, F.calendar_weights(t, "PRE_HOLIDAY", {"hold": 1})) if h}
    assert eve == {"2025-01-24", "2025-02-25"}                     # Friday before a Monday holiday; Tuesday before Wed
    assert F.calendar_weights(t, "PRE_HOLIDAY", {"hold": 1})[-1] == 0.0          # tomorrow unknown on the last row


def test_overnight_family_earns_a_planted_overnight_clientele_and_trades_close_to_open():
    rng = np.random.default_rng(5)
    T, N = 700, 30
    tilt = np.where(np.arange(N) < 6, 0.002, np.where(np.arange(N) >= N - 6, -0.002, 0.0))   # persistent overnight drift
    on = tilt + rng.normal(0, 0.004, (T, N))
    intra = -tilt + rng.normal(0, 0.012, (T, N))                   # given back intraday: no close-to-close trend
    c = 100 * np.exp(np.cumsum(on + intra, axis=0))
    o = np.vstack([c[:1], c[:-1] * np.exp(on[1:])])
    t = (1_600_000_000 + 86400 * np.arange(T)).astype(float)
    idx = np.column_stack([t, *(np.full((4, T), 100.0)), np.ones(T)])
    stocks = {f"S{j:02d}": np.column_stack([t, o[:, j], c[:, j], c[:, j], c[:, j], np.full(T, 1e5)]) for j in range(N)}
    p = F.Panel.from_arrays(idx, stocks, {})
    bt = F.backtest(p, F.Variant("OVERNIGHT", (("look", 21), ("q", 0.2))), cost=0.0)
    assert np.mean(bt["gross"][100:]) == pytest.approx(0.002, rel=0.25)   # long +0.2%/night, short -0.2%: 0.5*.002*2
    assert np.allclose(bt["turnover"][100:], 2.0)                      # in at the close, out at the open, every day
    mom = F.backtest(p, F.Variant("XS_MOM", (("hold", 21), ("look", 63), ("q", 0.2), ("skip", 0))), cost=0.0)
    assert abs(np.mean(mom["gross"][300:])) < 0.0006                  # close-to-close there is nothing to find


def test_ivol_ranks_by_market_residual_volatility_not_total_volatility():
    rng = np.random.default_rng(6)
    T, N = 200, 20
    m = rng.normal(0, 0.01, T)
    beta = np.linspace(0.2, 2.0, N)                                 # total vol rises with beta ...
    idio = np.linspace(0.02, 0.004, N)                              # ... while idiosyncratic vol falls
    r = m[:, None] * beta + rng.normal(0, 1, (T, N)) * idio
    c = 100 * np.exp(np.cumsum(r, axis=0))
    t = (1_600_000_000 + 86400 * np.arange(T)).astype(float)
    ic = 100 * np.exp(np.cumsum(m))
    idx = np.column_stack([t, ic, ic, ic, ic, np.ones(T)])
    stocks = {f"S{j:02d}": np.column_stack([t, c[:, j], c[:, j], c[:, j], c[:, j], np.full(T, 1e5)]) for j in range(N)}
    p = F.Panel.from_arrays(idx, stocks, {})
    s = F.signal(p, F.Variant("IVOL", (("hold", 21), ("q", 0.2), ("win", 63))))[-1]
    assert np.corrcoef(s, np.arange(N))[0, 1] > 0.9                 # the low-idio (high-beta) names score highest


def test_an_edge_living_only_in_illiquid_names_fails_the_liquid_half_gate():
    p = _panel(T=900, N=40, seed=4, drift_sd=0.0)
    rng = np.random.default_rng(4)
    mu = rng.normal(0.0, 0.0015, 40)
    illiquid = np.argsort(np.nanmedian(p.c * p.v, axis=0))[:20]           # the half with the smaller traded value
    drift = np.zeros(40)
    drift[illiquid] = mu[illiquid]
    p.c = p.c * np.exp(np.cumsum(np.tile(drift, (900, 1)), axis=0))
    p.v[:, illiquid] *= 1e-3                                              # make the split unambiguous
    res = F.evaluate(p, families=[f for f in F.FAMILIES if f.name == "XS_MOM"], s_blocks=8)
    rows = [r for r in res["rows"] if r.get("available")]
    assert rows and all(r["verdict"] == "REJECTED" for r in rows)
    assert any("liquid half" in r["why"] for r in rows)


def test_an_edge_dead_for_the_last_two_years_fails_the_last_days_gate():
    res = F.evaluate(_panel(T=1400, N=40, drift_sd=0.0015, seed=4, drift_until=1400 - 520), s_blocks=8)
    mom = [r for r in res["rows"] if r["family"] == "XS_MOM"]
    assert not [r for r in mom if r["verdict"] == "SHADOW CANDIDATE" and r["mean_last_bps"] <= 0]
    assert all(r["verdict"] == "REJECTED" for r in mom if r["mean_last_bps"] <= 0)
