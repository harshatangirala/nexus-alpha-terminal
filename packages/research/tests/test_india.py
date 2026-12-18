"""India programme: Harvey-Liu haircut, trade EV, signals. Synthetic data only (no India data before the locks)."""
import math

import numpy as np
import pandas as pd
import pytest

from nexus_research.evaluators import stats
from nexus_research.india import signals as sg
from nexus_research.india.trade_ev import expected_exit_years, first_passage_up_probability, trade_ev


# --------------------------------------------------------------------------- Harvey-Liu
def test_bhy_matches_definition():
    p = np.array([0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216])
    c = sum(1 / i for i in range(1, len(p) + 1))
    expected = np.minimum(1, stats.benjamini_hochberg(p) * c)
    assert np.allclose(stats.benjamini_hochberg_yekutieli(p), expected)
    assert (stats.benjamini_hochberg_yekutieli(p) >= stats.benjamini_hochberg(p)).all()


def test_harvey_liu_worked_example():
    # Paper: SR 0.92 over 10 years -> t 2.91; best of 200; Bonferroni t hurdle 3.66.
    assert stats.sharpe_t_stat(0.92, 10) == pytest.approx(2.91, abs=0.005)
    assert stats.multiple_test_t_hurdle(200) == pytest.approx(3.66, abs=0.01)
    # The paper rounds p to 0.004 -> adjusted 0.80 -> t 0.25 -> haircut Sharpe 0.08.
    t_adj, sr_adj = stats.haircut_from_pvalue(0.92, 10, 0.004 * 200)
    assert t_adj == pytest.approx(0.25, abs=0.01) and sr_adj == pytest.approx(0.08, abs=0.005)
    # Unrounded p (0.0036) gives 0.11: still a ~88% haircut.
    h = stats.sharpe_haircut(0.92, 10, 200, method="bonferroni")
    assert h.p_single == pytest.approx(0.0036, abs=0.0002)
    assert 0.85 < h.haircut < 0.92


def test_haircut_methods_order_and_inputs():
    rng = np.random.default_rng(0)
    others = rng.uniform(size=199)
    b = stats.sharpe_haircut(0.92, 10, 200, "bonferroni")
    ho = stats.sharpe_haircut(0.92, 10, 200, "holm", other_pvals=others)
    by = stats.sharpe_haircut(0.92, 10, 200, "bhy", other_pvals=others)
    assert ho.sharpe_adjusted >= b.sharpe_adjusted - 1e-12          # Holm never harsher than Bonferroni
    assert 0 <= by.haircut <= 1
    assert stats.sharpe_haircut(0.92, 10, 200, "holm").method.startswith("holm(bonferroni")
    with pytest.raises(ValueError):
        stats.sharpe_haircut(0.92, 10, 200, "bhy")                    # BHY needs the other p-values
    one = stats.sharpe_haircut(0.92, 10, 1, "bonferroni")
    assert one.haircut == pytest.approx(0.0, abs=1e-9)                # a single test is not haircut


# --------------------------------------------------------------------------- trade EV
def test_first_passage_zero_log_drift_is_distance_ratio():
    s = 0.25
    p = first_passage_up_probability(100, 110, 95, mu=0.5 * s * s, sigma=s)   # nu = 0
    assert p == pytest.approx(math.log(100 / 95) / math.log(110 / 95), abs=1e-9)


def test_first_passage_matches_monte_carlo():
    rng = np.random.default_rng(1)
    mu, sigma, s0, up, lo = 0.5, 0.30, 100.0, 106.0, 96.0
    n, dt = 20000, 1 / 25200
    x = np.zeros(n)
    alive = np.ones(n, bool)
    hit_up = np.zeros(n, bool)
    lu, ll = math.log(up / s0), math.log(lo / s0)
    for _ in range(6000):
        x[alive] += (mu - 0.5 * sigma ** 2) * dt + sigma * math.sqrt(dt) * rng.standard_normal(alive.sum())
        up_now = alive & (x >= lu)
        dn_now = alive & (x <= ll)
        hit_up |= up_now
        alive &= ~(up_now | dn_now)
        if not alive.any():
            break
    assert hit_up.mean() == pytest.approx(first_passage_up_probability(s0, up, lo, mu, sigma), abs=0.02)
    assert expected_exit_years(s0, up, lo, mu, sigma) > 0


def test_martingale_gross_ev_is_zero_and_net_is_minus_costs():
    ev = trade_ev(1000, 1080, 960, quantity=100, sigma=0.3, mu=0.0, segment="delivery")
    assert ev.gross_ev_rupees == pytest.approx(0.0, abs=1e-6)
    assert ev.ev_rupees < 0
    assert ev.breakeven_p > ev.p_target
    assert 15 < ev.round_trip_cost_bps < 35                     # ~24 bps delivery round trip


def test_trade_ev_short_futures_and_delivery_short_rejected():
    ev = trade_ev(26000, 25700, 26150, quantity=65, sigma=0.14, mu=0.0, side="short", segment="futures",
                  slippage_bps=1.0, stop_gap_bps=5.0)
    assert 0 < ev.p_target < 1
    assert ev.gross_loss > 150 * 65                               # stop gap makes the loss worse than the bracket
    with pytest.raises(ValueError):
        trade_ev(100, 95, 103, 10, 0.2, side="short", segment="delivery")
    with pytest.raises(ValueError):
        trade_ev(100, 95, 103, 10, 0.2, side="long")              # long bracket must have stop < entry < target


# --------------------------------------------------------------------------- momentum
def _prices(n=900, k=6, seed=0, alpha_from=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-01", periods=n)
    mkt = rng.normal(0.0003, 0.01, n)
    drift = np.linspace(-0.0004, 0.0006, k)[None, :] * (np.arange(n) >= alpha_from)[:, None]
    rets = mkt[:, None] * np.linspace(0.6, 1.4, k)[None, :] + drift + rng.normal(0, 0.01, (n, k))
    R = pd.DataFrame(rets, index=idx, columns=[f"S{i}" for i in range(k)])
    return R, pd.Series(mkt, index=idx), (1 + R).cumprod() * 100


def test_momentum_uses_only_past_rows():
    _, _, P = _prices()
    m = sg.momentum(P)
    P2 = P.copy()
    P2.iloc[700:] *= 3.0                                          # change the future
    m2 = sg.momentum(P2)
    pd.testing.assert_frame_equal(m.iloc[:700], m2.iloc[:700])
    t = 400
    assert m.iloc[t, 0] == pytest.approx(P.iloc[t - 21, 0] / P.iloc[t - 252, 0] - 1)


def test_residual_momentum_ranks_alpha_not_beta():
    # Recent alpha (from row 600) rises with the column number; beta rises too. A constant lifetime alpha would be
    # absorbed by the regression intercept, which is how Blitz et al. define the residual.
    R, mkt, _ = _prices(seed=3, alpha_from=600)
    asof = R.index[[800, 850, 899]]
    rm = sg.residual_momentum(R, mkt, asof)
    rho = rm.iloc[-1].rank().corr(pd.Series(range(R.shape[1]), index=R.columns))
    assert rho > 0.7
    R2 = R.copy()
    R2.iloc[851:] = 0.0
    pd.testing.assert_series_equal(rm.loc[asof[1]], sg.residual_momentum(R2, mkt, asof).loc[asof[1]])
    with pytest.raises(ValueError):
        sg.residual_momentum(R, mkt, asof, beta_window=252, lookback=252)


def test_sector_dual_momentum_weights_and_trend_filter():
    _, _, P = _prices(n=600)
    broad = P.mean(axis=1)
    W = sg.sector_dual_momentum(P, broad, top_k=2)
    assert np.allclose(W.sum(axis=1), 1.0)
    assert (W.iloc[:252]["CASH"] == 1.0).all()                    # no momentum history yet
    falling = pd.Series(np.linspace(200, 100, len(P)), index=P.index)
    assert (sg.sector_dual_momentum(P, falling, top_k=2)["CASH"] == 1.0).all()


# --------------------------------------------------------------------------- vol targeting and bands
def test_vol_target_is_lagged_and_capped():
    rng = np.random.default_rng(2)
    r = pd.Series(rng.normal(0, 0.02, 500), index=pd.bdate_range("2020-01-01", periods=500))
    out = sg.apply_vol_target(r, target=0.10, max_leverage=1.0)
    assert out["scale"].max() <= 1.0 + 1e-12
    r2 = r.copy()
    r2.iloc[300] = 0.5                                            # a shock at t=300
    out2 = sg.apply_vol_target(r2, target=0.10)
    assert out2["held_scale"].iloc[300] == pytest.approx(out["held_scale"].iloc[300])   # not seen before t+1
    assert out2["held_scale"].iloc[301] < out["held_scale"].iloc[301]


def test_no_trade_band_trades_less_and_stays_within_band():
    rng = np.random.default_rng(4)
    idx = pd.bdate_range("2020-01-01", periods=250)
    tgt = pd.DataFrame(0.25, index=idx, columns=list("ABCD"))
    rets = pd.DataFrame(rng.normal(0, 0.015, (250, 4)), index=idx, columns=list("ABCD"))
    full = sg.no_trade_band(tgt, band=0.0, returns=rets, rebalance_to="target")
    band = sg.no_trade_band(tgt, band=0.03, returns=rets)
    assert band.turnover.sum() < 0.5 * full.turnover.sum()
    assert (band.weights.sub(tgt).abs() <= 0.03 + 1e-12).all().all()


# --------------------------------------------------------------------------- volatility and VRP
def _garch_returns(n, seed=5, omega=2e-6, a=0.08, b=0.9):
    rng = np.random.default_rng(seed)
    r = np.empty(n)
    s2 = omega / (1 - a - b)
    for i in range(n):
        r[i] = math.sqrt(s2) * rng.standard_t(6) / math.sqrt(1.5)
        s2 = omega + a * r[i] ** 2 + b * s2
    return pd.Series(r, index=pd.bdate_range("2016-01-01", periods=n))


def test_har_forecast_point_in_time_and_informative():
    r = _garch_returns(1500)
    rv = r ** 2
    f = sg.har_rv_forecast(rv, horizon=5, min_train=250, refit_every=21)
    rv2 = rv.copy()
    rv2.iloc[1000:] *= 10
    f2 = sg.har_rv_forecast(rv2, horizon=5, min_train=250, refit_every=21)
    pd.testing.assert_series_equal(f.iloc[:1000], f2.iloc[:1000])
    realised = rv[::-1].rolling(5).mean()[::-1].shift(-1)
    ok = f.notna() & realised.notna()
    assert np.corrcoef(f[ok], realised[ok])[0, 1] > 0.3


def test_vrp_gate_shows_each_condition():
    idx = pd.bdate_range("2024-01-01", periods=4)
    spread = pd.Series([0.05, 0.01, 0.06, 0.07], index=idx)
    ev = pd.Series([False, False, True, False], index=idx)
    g = sg.vrp_gate(spread, margin=0.02, event_in_window=ev)
    assert g["pass"].tolist() == [True, False, False, True]
    assert {"spread_ok", "no_event", "overlay_off", "term_ok"} <= set(g.columns)


def test_garch_fit_recovers_persistence():
    om, a, b = sg.garch11_fit(_garch_returns(3000).to_numpy())
    assert 0.85 < a + b < 1.0 and a > 0.02


def test_var_spread_and_tail_signal_are_point_in_time():
    r = _garch_returns(520, seed=7)
    v = sg.garch_evt_var_spread(r, window=300, refit_every=20)
    assert v["spread"].iloc[:299].isna().all() and v["spread"].iloc[299:].notna().mean() > 0.9
    assert (v["var_normal"].dropna() > 0).all()
    r2 = r.copy()
    r2.iloc[450:] *= 4
    v2 = sg.garch_evt_var_spread(r2, window=300, refit_every=20)
    pd.testing.assert_series_equal(v["spread"].iloc[:450], v2["spread"].iloc[:450])
    sig = sg.tail_risk_signal(v["spread"], slope_days=10, min_history=20)
    assert sig["risk_on"].dtype == bool and set(sig.columns) == {"slope", "threshold", "risk_on"}


# --------------------------------------------------------------------------- correlation stress
def test_correlation_stress_rises_with_common_factor():
    rng = np.random.default_rng(8)
    n, k = 400, 20
    common = rng.normal(0, 0.01, n)
    load = np.r_[np.full(200, 0.2), np.full(200, 1.5)]
    R = pd.DataFrame(common[:, None] * load[:, None] + rng.normal(0, 0.01, (n, k)),
                     index=pd.bdate_range("2020-01-01", periods=n))
    es = sg.max_eigen_share(R, window=100)
    ar = sg.absorption_ratio(R, window=100, n_frac=0.2)
    assert es.iloc[-1] > 2 * es.iloc[150] and ar.iloc[-1] > ar.iloc[150]
    assert es.iloc[:99].isna().all()


# --------------------------------------------------------------------------- timing helpers
def test_asof_align_never_uses_values_published_after_the_decision():
    decision = sg.india_open_utc(["2024-03-05", "2024-03-06"])
    assert str(decision[0]) == "2024-03-05 03:45:00+00:00"            # 09:15 IST
    obs = pd.DataFrame({
        "available_at": pd.to_datetime(["2024-03-04 21:00", "2024-03-05 03:45", "2024-03-05 21:00"], utc=True),
        "spx_ret": [0.01, 0.99, -0.02]})
    out = sg.asof_align(decision, obs)
    assert out["spx_ret"].tolist() == [0.01, -0.02]                   # the 03:45 print is not strictly before
    stale = sg.asof_align(decision, obs.iloc[:1], max_staleness=pd.Timedelta(hours=12))
    assert stale["spx_ret"].iloc[0] == 0.01 and np.isnan(stale["spx_ret"].iloc[1])


def test_intraday_momentum_features():
    days = ["2024-03-04", "2024-03-05"]
    idx = pd.DatetimeIndex([pd.Timestamp(f"{d} {t}") for d in days
                            for t in ("09:20", "09:45", "12:00", "15:00", "15:30")]).tz_localize(sg.IST)
    close = [100, 101, 102, 103, 104, 106, 105, 105, 107, 110]
    f = sg.intraday_momentum_features(pd.DataFrame({"close": close}, index=idx))
    day2 = f.iloc[1]
    assert day2["r_first"] == pytest.approx(105 / 104 - 1)
    assert day2["r_mid"] == pytest.approx(107 / 105 - 1)
    assert day2["r_last"] == pytest.approx(110 / 107 - 1)
    assert np.isnan(f.iloc[0]["r_first"])
    assert sg.overnight_gap(pd.Series([10.0, 11.0]), pd.Series([10.5, 11.5])).iloc[1] == pytest.approx(11 / 10.5 - 1)
