import numpy as np
import pandas as pd
import pytest
from gymnasium.utils.env_checker import check_env

from nexus_research.rl import BASELINES, EnvConfig, PortfolioEnv, project, run_policy


def data(n=200, k=4, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    c = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, (n, k)), 0)), index=idx, columns=list("ABCD")[:k])
    return c.shift(1).fillna(c.iloc[0]), c


def test_gymnasium_api_contract():
    o, c = data()
    check_env(PortfolioEnv(o, c), skip_render_check=True)


@pytest.mark.parametrize("raw", [[-1, 5, 0, 0, 0], [np.nan, 1, 1, 1, 1], [0, 0, 0, 0, 0], [1e9, 1, 1, 1, 1], [0, 1, 0, 0, 0]])
def test_projection_always_valid(raw):
    w = project(np.array(raw, float), max_weight=0.25)
    assert np.all(w >= -1e-12) and abs(w.sum() - 1) < 1e-9 and np.all(w[1:] <= 0.25 + 1e-12)


def test_cash_policy_is_flat_and_costless():
    o, c = data()
    res = run_policy(PortfolioEnv(o, c), BASELINES["cash"])
    assert res["final_nav"] == pytest.approx(1.0) and res["avg_turnover"] == 0.0


def test_equal_weight_matches_manual_open_to_open_returns():
    o, c = data(n=80)
    env = PortfolioEnv(o, c, EnvConfig(cost_bps=0.0, max_weight=1.0, step_sessions=5), start=60)
    env.reset(seed=0)
    _, _, _, _, info = env.step(np.array([0, 1, 1, 1, 1.0]))
    manual = float((o.iloc[66] / o.iloc[61]).mean())
    assert info["nav"] == pytest.approx(manual)


def test_costs_and_stress_reduce_nav_and_info_records_actions():
    o, c = data()
    navs = [run_policy(PortfolioEnv(o, c, EnvConfig(stress=s)), BASELINES["momentum_top5"])["final_nav"] for s in (0.0, 1.0, 3.0)]
    assert navs[0] > navs[1] > navs[2]
    env = PortfolioEnv(o, c)
    env.reset(seed=0)
    _, _, _, _, info = env.step(np.array([0, 9, 0, 0, 0.0]))
    assert info["proposed"][1] == 9 and info["applied"][1] == pytest.approx(0.25) and info["applied"][0] == pytest.approx(0.75)


def test_missing_open_keeps_old_weight():
    o, c = data()
    o.iloc[61, 0] = np.nan
    env = PortfolioEnv(o, c, start=60)
    env.reset(seed=0)
    _, _, _, _, info = env.step(np.array([0, 1, 0, 0, 0.0]))
    assert info["applied"][1] == 0.0 and info["applied"][0] == pytest.approx(1.0)


def test_deterministic_episodes():
    o, c = data()
    a = run_policy(PortfolioEnv(o, c), BASELINES["inverse_vol"], seed=1)
    b = run_policy(PortfolioEnv(o, c), BASELINES["inverse_vol"], seed=1)
    assert a == b
