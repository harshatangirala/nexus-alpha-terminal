import json
import random
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from nexus_research.genesis import dsl
from nexus_research.genesis.dsl import Node, assert_causal, evaluate, random_expr, validate
from nexus_research.genesis.orchestrator import BudgetError, load_budget, review, run_hypothesis
from nexus_research.genesis.sandbox import scrubbed_env
from nexus_research.genesis.search import FactorProblem, genetic_search, random_search, rowwise_rank_ic
from nexus_research.manifests import TrialLedger


def panel(n=300, k=20, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2018-01-01", periods=n)
    cols = [f"S{i}" for i in range(k)]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, (n, k)), 0)), index=idx, columns=cols)
    o = close.shift(1).fillna(close.iloc[0])
    return dsl.base_panel(o, close * 1.01, close * 0.99, close, pd.DataFrame(1e6, index=idx, columns=cols))


def test_random_expressions_are_valid_and_causal():
    p = panel()
    rng = random.Random(1)
    checked = 0
    for _ in range(60):
        n = random_expr(rng, 4)
        try:
            validate(n)
        except ValueError:
            continue
        assert_causal(n, p, at=200)
        checked += 1
    assert checked > 30


def test_validate_rejects_bad_windows_ops_and_size():
    with pytest.raises(ValueError):
        validate(Node("ts_mean", (Node("close"),), 3))           # window not whitelisted
    with pytest.raises(ValueError):
        validate(Node("lead", (Node("close"),), 5))              # no future operator exists
    deep = Node("close")
    for _ in range(6):
        deep = Node("neg", (deep,))
    with pytest.raises(ValueError):
        validate(deep)


def test_rank_ic_matches_scipy():
    from scipy.stats import spearmanr
    rng = np.random.default_rng(2)
    f = pd.DataFrame(rng.normal(size=(5, 30)))
    y = f * 0.3 + rng.normal(size=(5, 30))
    ic = rowwise_rank_ic(f, y)
    assert np.allclose(ic.values, [spearmanr(f.iloc[i], y.iloc[i]).statistic for i in range(5)])


def test_search_is_deterministic_and_budget_exact():
    p = FactorProblem(panel(), horizon=5, stride=5)
    r1, t1 = random_search(p, 40, "2018-01-01", "2018-12-31", seed=3)
    r2, t2 = random_search(p, 40, "2018-01-01", "2018-12-31", seed=3)
    assert len(t1) == 40 and [x["expr"] for x in t1] == [x["expr"] for x in t2]
    g, tg = genetic_search(p, 40, "2018-01-01", "2018-12-31", seed=3, pop=10)
    assert len(tg) == 40


def test_planted_signal_is_found():
    """A causal planted effect (short-term reversal) must show up as a positive IC for neg(ret)."""
    p = panel(n=400, seed=5)
    rng = np.random.default_rng(5)
    noise = rng.normal(0, 0.01, p["close"].shape)
    r = np.zeros_like(noise)
    for t in range(1, len(r)):
        r[t] = -0.3 * r[t - 1] + noise[t]                    # short-term reversal
    close = pd.DataFrame(100 * np.exp(np.cumsum(r, 0)), index=p["close"].index, columns=p["close"].columns)
    q = dsl.base_panel(close.shift(1).fillna(close.iloc[0]), close, close, close, p["volume"])
    prob = FactorProblem(q, horizon=1, stride=1)
    fit, ic = prob.fitness(Node("neg", (Node("ret"),)), "2018-01-01", "2019-06-30")
    assert ic.mean() > 0.15


def test_budget_gate_and_auditor_never_approves(tmp_path, monkeypatch):
    with pytest.raises(BudgetError):
        load_budget(tmp_path / "missing.json")
    res = {"eval_windows": {"a": 1}, "max_abs_t_expected_under_null": 4.0,
           "methods": {"genetic": {"top": [{"expr": "x", "a": {"p_holm": 0.001, "ic": 0.05, "nw_t": 5.0}}]}},
           "economics_best_factor": {"genetic:a": {"lo": 0.01}}}
    assert review(res, {})[0] == "HUMAN REVIEW"              # best possible outcome still needs a human
    res["economics_best_factor"]["genetic:a"]["lo"] = -0.01
    assert review(res, {})[0] == "REJECT"


def test_orchestrator_rejects_confirmatory_and_out_of_budget_work(tmp_path):
    budget = {"markets": {"US": {"information_date_max": "2026-11-30"}}, "limits": {"max_trials_per_run": 100, "max_wall_clock_s_per_run": 60}}
    h = {"id": "T1", "title": "t", "programme": "evolutionary", "kind": "confirmatory", "hypothesis": "h",
         "dataset": {"name": "d", "market": "US", "information_date_max": "2026-12-15"}, "split": {"scheme": "s"},
         "target": "x", "params": {"budget": 500}}
    out = run_hypothesis(h, budget, "0" * 64, tmp_path, TrialLedger(tmp_path / "l.jsonl"))
    assert out["state"] == "REJECTED"
    assert any("exploratory" in p for p in out["problems"]) and any("budget" in p for p in out["problems"])


def test_orchestrator_never_runs_india_drafts(tmp_path):
    import json
    from nexus_research.paths import repo_root
    budget = {"markets": {"IN": {"information_date_max": "2024-12-31"}}, "limits": {"max_trials_per_run": 100, "max_wall_clock_s_per_run": 60}}
    drafts = json.loads((repo_root() / "research/protocols/india/preregistration_drafts.json").read_text(encoding="utf-8"))
    assert drafts["hypotheses"]
    for h in drafts["hypotheses"]:
        assert h["status"] == "DRAFT" and h["dataset"]["market"] == "IN"
        assert h["dataset"]["information_date_max"] <= "2024-12-31"       # development data only
        out = run_hypothesis(h, budget, "0" * 64, tmp_path, TrialLedger(tmp_path / "l.jsonl"))
        assert out["state"] == "REJECTED" and any("draft" in p for p in out["problems"])


def test_sandbox_refuses_credentials(tmp_path, monkeypatch):
    env = scrubbed_env()
    assert "DHAN_ACCESS_TOKEN" not in env and env["NEXUS_SANDBOX"] == "1"
    env["DHAN_ACCESS_TOKEN"] = "x"
    m = tmp_path / "m.json"
    m.write_text(json.dumps({"kind": "exploratory", "params": {"experiment": "factor_search"}}))
    proc = subprocess.run([sys.executable, "-m", "nexus_research.genesis.sandbox", str(m), str(tmp_path)], env=env,
                          capture_output=True, text=True)
    assert proc.returncode != 0 and "credentials present" in (proc.stdout + proc.stderr)
