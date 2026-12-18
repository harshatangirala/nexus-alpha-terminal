"""AI Workflow Studio: formulas, leakage guards, engine validation/cache, datasets and the gateway routes.

Runs in the gateway environment (numpy/pandas only); ML libraries are imported lazily by the ops that need them.
"""
from __future__ import annotations

import ast
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.flow import engine, ops_bt, ops_data, ops_features, ops_ml, ops_nlp, ops_nn  # noqa: F401 - registers ops
from nexus.flow.catalog import BY_TYPE, catalog, defaults
from nexus.flow.datasets import Sources, split_repair
from nexus.flow.ops_bt import bs, cost_rates, perf_stats, strategy_legs
from nexus.flow.ops_features import forward_returns, triple_barrier
from nexus.flow.ops_ml import auc, row_ic, within_date_auc
from nexus.flow.ops_nlp import lexicon_score, session_index
from nexus.flow.ops_nn import infer_shapes
from nexus.flow.panel import RESERVED, FlowError, Panel, epoch_s
from nexus.flow.templates import templates

from .conftest import make_settings

FLOW_DIR = Path(__file__).resolve().parents[1] / "nexus" / "flow"
DAY = 86400


def _panel(close: np.ndarray, **extra) -> Panel:
    T, N = close.shape
    f = {"close": close.astype(np.float32), "open": close.astype(np.float32), "high": close.astype(np.float32),
         "low": close.astype(np.float32), "volume": np.full((T, N), 1e5, np.float32)}
    f.update({k: np.asarray(v, np.float32) for k, v in extra.items()})
    return Panel(np.arange(T, dtype=np.int64) * DAY + 1_700_000_000 // DAY * DAY, [f"S{i}" for i in range(N)], f, {}, {}, {})


# ====================================================================== safety
def test_flow_package_has_no_broker_network_or_ai_imports():
    banned = ("nexus.dhan", "dhanhq", "httpx", "requests", "websockets", "anthropic", "urllib.request", "socket")
    for py in FLOW_DIR.glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                names = [("nexus." + mod) if node.level == 2 else mod]
                if node.level >= 1 and mod.startswith("dhan"):
                    names.append("nexus.dhan")
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{py.name} imports {n}"


def test_worker_env_strips_secrets(monkeypatch, tmp_path):
    from nexus.flow import service
    captured = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            captured.update(kw, cmd=cmd)
            self.stdout = iter(())
            self.pid = 1

        def poll(self):
            return None

        def wait(self):
            return 0
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "y")
    monkeypatch.setenv("NEXUS_HOLDOUT_UNLOCK", "z")
    monkeypatch.setattr(service.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(service.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    svc = service.FlowService(data_dir=tmp_path, drive_dir=None, services_root=FLOW_DIR.parents[1])
    monkeypatch.setattr(svc, "_uv", lambda: "uv")
    svc._spawn(service.CORE_LIBS)
    env = captured["env"]
    assert not any(k.startswith(("DHAN", "ANTHROPIC", "NEXUS_HOLDOUT")) for k in env)
    assert captured["cmd"][-2:] == ["-I", str(FLOW_DIR / "worker.py")] or captured["cmd"][-1].endswith("worker.py")


def test_future_fields_are_never_features():
    for k in ("label", "fwd_ret", "hold", "score", "score_live", "weight", "rebal", "is_test", "fold", "tradable"):
        assert k in RESERVED
    p = _panel(np.ones((5, 3)), hold=np.ones((5, 3)), fwd_ret=np.ones((5, 3)), rsi=np.ones((5, 3)), _tmp=np.ones((5, 3)))
    assert p.features() == ["rsi"]


# ====================================================================== formulas
def test_forward_returns_close_and_next_open():
    c = np.array([[100.0], [110.0], [121.0], [133.1]])
    p = _panel(c)
    fwd = forward_returns(p, 1, "close")
    assert np.allclose(fwd[:3, 0], 0.1) and np.isnan(fwd[3, 0])
    p.f["open"] = np.array([[1.0], [105.0], [120.0], [130.0]], np.float32)
    fwd2 = forward_returns(p, 2, "next_open")      # buy at t+1 open, hold to close t+2
    assert fwd2[0, 0] == pytest.approx(121 / 105 - 1, rel=1e-6)
    assert fwd2[1, 0] == pytest.approx(133.1 / 120 - 1, rel=1e-6)
    assert np.isnan(fwd2[2:, 0]).all()


def test_triple_barrier_take_profit_stop_tie_and_timeout():
    vol = np.full((6, 4), 0.01)
    c = np.full((6, 4), 100.0)
    hi, lo = c.copy(), c.copy()
    # col 0: high reaches the take-profit on day 2; col 1: low reaches the stop on day 1; col 2: both on day 1 (tie -> stop)
    hi[2, 0] = 200
    lo[1, 1] = 50
    hi[1, 2], lo[1, 2] = 200, 50
    c[3, 3] = 101                                   # col 3: no barrier; the close at h=3 is higher
    lab, ret, hold = triple_barrier(c, hi, lo, vol, pt=2, sl=1, h=3, timeout="zero")
    assert lab[0, 0] == 1 and hold[0, 0] == 2 and ret[0, 0] == pytest.approx(math.exp(2 * 0.01 * math.sqrt(3)) - 1)
    assert lab[0, 1] == 0 and hold[0, 1] == 1 and ret[0, 1] < 0
    assert lab[0, 2] == 0 and hold[0, 2] == 1
    assert lab[0, 3] == 0 and hold[0, 3] == 3 and ret[0, 3] == pytest.approx(0.01)
    lab_s, _, _ = triple_barrier(c, hi, lo, vol, 2, 1, 3, timeout="sign")
    assert lab_s[0, 3] == 1
    lab_d, _, hold_d = triple_barrier(c, hi, lo, vol, 2, 1, 3, timeout="drop")
    assert np.isnan(lab_d[0, 3]) and hold_d[0, 3] == 3


def test_barrier_op_does_not_expose_holding_period_as_feature():
    rng = np.random.default_rng(0)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, (120, 5)), 0))
    p = _panel(c)
    p.f["high"], p.f["low"] = (c * 1.01).astype(np.float32), (c * 0.99).astype(np.float32)
    ctx = engine.Ctx(engine.Engine(None), "y", "y", lambda e: None)
    out = engine.OPS["label.barrier"](ctx, {"in": p}, engine.coerce(BY_TYPE["label.barrier"], {}))["out"]
    assert "hold" in out.f and "hold" not in out.features() and "label" not in out.features()


def test_perf_stats_known_paths():
    dates = np.arange(253) * DAY
    r = np.full(253, 0.001)
    s = perf_stats(r, dates)
    yrs = 252 / 365.25
    assert s["cagr"] == pytest.approx((1.001 ** 253) ** (1 / yrs) - 1, rel=1e-9)
    assert s["total"] == pytest.approx(1.001 ** 253 - 1)
    assert s["max_dd"] == pytest.approx(0.0)
    r2 = np.array([0.1, -0.5, 0.2, 0.0])
    s2 = perf_stats(r2, np.arange(4) * DAY)
    assert s2["max_dd"] == pytest.approx(-0.5)
    rng = np.random.default_rng(1)
    b = rng.normal(0, 0.01, 500)
    s3 = perf_stats(2 * b, np.arange(500) * DAY, b)
    assert s3["beta"] == pytest.approx(2.0) and abs(s3["alpha"]) < 1e-9


def test_cost_rates_match_fee_schedule():
    from nexus import fees_in as F
    for seg in ("delivery", "intraday", "futures"):
        buy, sell, flat, dp = cost_rates(seg)
        notional = 10_000_000.0                          # large, so rounding is negligible
        assert buy * notional + flat == pytest.approx(F.fees("buy", 1000, notional / 1000, seg), rel=2e-3)
        assert sell * notional + flat + dp == pytest.approx(F.fees("sell", 1000, notional / 1000, seg), rel=2e-3)
    assert cost_rates("none") == (0.0, 0.0, 0.0, 0.0)


def test_black_scholes_parity_and_strategy_legs():
    s, k, t, v, r = 22000.0, 22100.0, 30 / 365, 0.14, 0.065
    c, p = bs("C", s, k, t, v, r), bs("P", s, k, t, v, r)
    assert c - p == pytest.approx(s - k * math.exp(-r * t), rel=1e-9)
    assert bs("C", s, k, 0, v) == 0 and bs("P", s, k, 0, v) == 100
    legs = strategy_legs("iron_condor", s, em=500, otm=1, wing=0.5, step=50)
    shorts = sorted(k for kind, k, q in legs if q < 0)
    longs = sorted(k for kind, k, q in legs if q > 0)
    assert len(legs) == 4 and longs[0] < shorts[0] < s < shorts[1] < longs[1]
    with pytest.raises(FlowError):
        strategy_legs("nope", s, 500, 1, 0.5, 50)


def test_auc_and_rank_ic():
    y = np.array([0, 0, 1, 1.0])
    assert auc(y, np.array([1, 2, 3, 4.0])) == 1.0
    assert auc(y, np.array([4, 3, 2, 1.0])) == 0.0
    assert auc(y, np.ones(4)) == 0.5
    assert auc(np.ones(4), np.arange(4.0)) is None
    sc = np.tile(np.arange(10.0), (3, 1))
    assert np.allclose(row_ic(sc, sc * 2), 1.0)
    assert np.allclose(row_ic(sc, -sc), -1.0)
    m, se, n = within_date_auc((sc > 4).astype(float), sc)
    assert m == 1.0 and n == 3


def test_split_repair_back_adjusts_a_two_for_one():
    rows = [[i * DAY, 100, 101, 99, 100, 1000] for i in range(5)] + [[(5 + i) * DAY, 50, 51, 49, 50, 2000] for i in range(5)]
    out, n = split_repair(np.array(rows, float))
    assert n == 1 and np.allclose(out[:5, 4], 50) and np.allclose(out[:5, 5], 2000) and np.allclose(out[5:, 4], 50)
    calm = np.array([[i * DAY, 100, 101, 99, 100 + i, 1000] for i in range(10)], float)
    assert split_repair(calm)[1] == 0


def test_epoch_seconds_any_resolution_and_news_session_rollover():
    ts = pd.to_datetime([1_700_000_000, 1_700_086_400], unit="s")
    assert epoch_s(ts).tolist() == [1_700_000_000, 1_700_086_400]
    assert epoch_s(ts.as_unit("ns")).tolist() == [1_700_000_000, 1_700_086_400]
    assert epoch_s(ts.tz_localize("UTC").tz_convert("Asia/Kolkata")).tolist() == [1_700_000_000, 1_700_086_400]
    d0 = int(pd.Timestamp("2026-12-14").timestamp())
    dates = np.array([d0, d0 + DAY, d0 + 2 * DAY])
    before = int(pd.Timestamp("2026-12-14 15:00", tz="Asia/Kolkata").timestamp())
    after = int(pd.Timestamp("2026-12-14 15:45", tz="Asia/Kolkata").timestamp())
    assert session_index(np.array([before, after]), dates).tolist() == [0, 1]


def test_lexicon_sentiment_sign():
    assert lexicon_score("Profit jumps, record order win, upgrade") > 0
    assert lexicon_score("Shares plunge after loss and downgrade; probe ordered") < 0


def test_network_shape_inference_rejects_bad_stacks():
    spec = [{"layer": "input", "kind": "sequence", "window": 20}, {"layer": "lstm", "units": 32, "layers": 1, "bidir": False, "seq_out": False},
            {"layer": "dense", "units": 8, "act": "relu"}]
    assert infer_shapes(spec, 6)[-1] == "8"
    with pytest.raises(FlowError):
        infer_shapes([{"layer": "input", "kind": "flat", "window": 1}, {"layer": "lstm", "units": 8, "layers": 1, "bidir": False, "seq_out": False}], 6)


# ====================================================================== catalog / engine
def test_catalog_is_consistent_and_templates_validate():
    c = catalog()
    types = {n["type"] for n in c["nodes"]}
    assert len(types) == len(c["nodes"]) >= 60
    assert all(t in engine.OPS for t in types), sorted(types - set(engine.OPS))
    for t in templates():
        g, errs = engine.validate(t["graph"])
        assert not errs, (t["id"], errs)
        assert engine.order(g, None)


def test_validate_reports_unknown_types_port_mismatch_and_cycles():
    g = {"nodes": [{"id": "a", "type": "src.daily"}, {"id": "b", "type": "nope"}], "edges": []}
    _, errs = engine.validate(g)
    assert any("nope" in e for e in errs)
    g = {"nodes": [{"id": "a", "type": "src.news"}, {"id": "b", "type": "feat.returns"}],
         "edges": [{"source": "a", "target": "b", "sourceHandle": "out", "targetHandle": "in"}]}
    _, errs = engine.validate(g)
    assert errs                                       # a news table cannot feed a panel port
    g = {"nodes": [{"id": "a", "type": "feat.returns"}, {"id": "b", "type": "feat.volatility"}],
         "edges": [{"source": "a", "target": "b", "sourceHandle": "out", "targetHandle": "in"},
                   {"source": "b", "target": "a", "sourceHandle": "out", "targetHandle": "in"}]}
    _, errs = engine.validate(g)
    assert any("cycle" in e.lower() for e in errs)


def test_param_coercion_clamps_and_defaults():
    spec = BY_TYPE["label.forward"]
    p = engine.coerce(spec, {"horizon": "99999", "target": "bogus"})
    assert p["horizon"] <= 250 and p["target"] == defaults("label.forward")["target"]


# ====================================================================== end to end on a synthetic cache
@pytest.fixture
def synth(tmp_path):
    rng = np.random.default_rng(7)
    T, N = 420, 24
    t0 = int(pd.Timestamp("2024-01-01").timestamp())
    dates = [t0 + i * DAY for i in range(T)]
    keys, arrs, stocks = [], [], {}
    for j in range(N + 2):
        px = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.018, T)))
        a = np.column_stack([dates, px * 0.998, px * 1.01, px * 0.99, px, rng.integers(50_000, 500_000, T)]).astype(float)
        if j == N:
            key = "dhan:IDX_I:13"
        elif j == N + 1:
            key, a[:, 1:5] = "dhan:IDX_I:21", np.column_stack([np.full(T, 14.0)] * 4)
        else:
            key = f"dhan:NSE_EQ:{1000 + j}"
            stocks[f"STK{j}"] = {"key": key, "name": f"Stock {j}", "industry": "Test", "bucket": "large", "fno": True, "idx": ["nifty-50"]}
        keys.append(key)
        arrs.append(a)
    hist = tmp_path / "hist"
    hist.mkdir()
    np.savez(hist / "daily_2025-03-01.npz", keys=json.dumps(keys), **{f"a{i}": a for i, a in enumerate(arrs)})
    (tmp_path / "universe.json").write_text(json.dumps({"stocks": stocks, "indices": {"nifty-50": {"name": "NIFTY 50", "key": "dhan:IDX_I:13"}}}))
    (tmp_path / "published").mkdir()
    return {"hist_dir": str(hist), "universe": str(tmp_path / "universe.json"), "published": str(tmp_path / "published"),
            "exports": str(tmp_path), "news_db": str(tmp_path / "none.db"), "snapshot": str(tmp_path / "snap.json"),
            "long_npz": "", "long_meta": "", "yahoo_cache": ""}


def _graph():
    n = lambda i, t, **p: {"id": i, "type": t, "params": p, "position": {"x": 0, "y": 0}}  # noqa: E731
    e = lambda a, b, sh="out", th="in": {"id": f"{a}-{b}", "source": a, "target": b, "sourceHandle": sh, "targetHandle": th}  # noqa: E731
    return {"nodes": [n("d", "src.daily", universe="fno", adjust="none", min_bars=100), n("r", "feat.returns", windows="5,20"),
                      n("t", "feat.technical"), n("s", "sig.rank", field="ret_20", mode="top", n=5, rebalance=10),
                      n("b", "bt.portfolio"), n("y", "label.forward", horizon=5, target="topq")],
            "edges": [e("d", "r"), e("r", "t"), e("t", "s"), e("s", "b"), e("t", "y")]}


def test_engine_runs_backtest_and_reuses_cache(synth):
    eng = engine.Engine(Sources(synth))
    evs: list[dict] = []
    res = eng.run(_graph(), None, evs.append)
    errors = [e for e in evs if e.get("status") == "error"]
    assert res["ok"], errors
    done = {e["node"]: e for e in evs if e.get("ev") == "node" and e["status"] == "done"}
    assert set(done) == {"d", "r", "t", "s", "b", "y"}
    assert "CAGR" in done["b"]["summary"]
    json.dumps(done["b"]["views"], allow_nan=False)  # views are JSON-safe
    evs2: list[dict] = []
    res2 = eng.run(_graph(), None, evs2.append)
    assert res2["ok"] and {e["status"] for e in evs2 if e.get("ev") == "node"} == {"cached"}
    g = _graph()
    g["nodes"][3]["params"]["n"] = 8                  # change one node: only it and its downstream rerun
    evs3: list[dict] = []
    eng.run(g, None, evs3.append)
    st = {e["node"]: e["status"] for e in evs3 if e.get("ev") == "node" and e["status"] != "running"}
    assert st["d"] == st["r"] == st["t"] == st["y"] == "cached" and st["s"] == st["b"] == "done"


def test_engine_run_to_target_and_error_isolation(synth):
    eng = engine.Engine(Sources(synth))
    evs: list[dict] = []
    eng.run(_graph(), "r", evs.append)
    assert {e["node"] for e in evs if e.get("ev") == "node"} == {"d", "r"}
    g = _graph()
    g["nodes"][3]["params"]["field"] = "does_not_exist"
    evs = []
    res = eng.run(g, None, evs.append)
    st = {e["node"]: e["status"] for e in evs if e.get("ev") == "node" and e["status"] != "running"}
    assert not res["ok"] and st["s"] == "error" and st["b"] == "skipped" and st["y"] == "done"


def test_liquidity_filter_is_point_in_time(synth):
    eng = engine.Engine(Sources(synth))
    g = {"nodes": [{"id": "d", "type": "src.daily", "params": {"adjust": "none", "min_bars": 100}},
                   {"id": "l", "type": "prep.liquidity", "params": {"min_value_cr": 0.0, "window": 20}}],
         "edges": [{"source": "d", "target": "l", "sourceHandle": "out", "targetHandle": "in"}]}
    assert eng.run(g, None, lambda e: None)["ok"]
    pan = [v["outs"]["out"] for v in eng.cache.values() if "tradable" in v["outs"]["out"].f][0]
    assert np.isnan(pan.f["tradable"][0]).all()       # nothing is known before the first window completes


# ====================================================================== gateway routes
@pytest.fixture
def flow_client(clock, tmp_path):
    app = create_app(make_settings(NEXUS_DATA_DIR=str(tmp_path)), clock=clock, db_path=":memory:", load_masters=False,
                     run_background=False, serve_web=False)
    with TestClient(app) as c:
        c.headers.update({"X-Nexus-Client": "web"})
        yield c


def test_flow_routes_catalog_templates_and_workflow_crud(flow_client):
    c = flow_client
    cat = c.get("/api/v1/flow/catalog").json()
    assert len(cat["nodes"]) >= 60 and "dynamic" in cat
    assert len(c.get("/api/v1/flow/templates").json()) >= 10
    g = templates()[0]["graph"]
    assert c.put("/api/v1/flow/workflows/my_flow-1", json={"name": "Mine", "graph": g}).json()["ok"]
    assert c.get("/api/v1/flow/workflows/my_flow-1").json()["name"] == "Mine"
    assert [w["id"] for w in c.get("/api/v1/flow/workflows").json()] == ["my_flow-1"]
    assert c.put("/api/v1/flow/workflows/bad id!", json={"graph": g}).status_code in (400, 404)
    assert c.get("/api/v1/flow/workflows/..%2Fsecret").status_code == 404
    c.delete("/api/v1/flow/workflows/my_flow-1")
    assert c.get("/api/v1/flow/workflows").json() == []
    assert c.get("/api/v1/flow/worker").json()["state"] == "stopped"
    assert c.get("/api/v1/flow/runs/nope").status_code == 404


def test_flow_writes_need_the_client_header(flow_client):
    r = flow_client.post("/api/v1/flow/run", json={"graph": {}}, headers={"X-Nexus-Client": ""})
    assert r.status_code == 403


def test_start_run_returns_before_a_cold_worker_is_ready(tmp_path):
    """A cold worker takes ~30 s to start: the run id must come back at once, the graph is sent when it is ready,
    and a run cancelled during start-up stays 'cancelled'."""
    import asyncio

    from nexus.flow.service import FlowService

    svc = FlowService(data_dir=tmp_path, drive_dir=None, board=None, services_root=Path(__file__).resolve().parents[1])
    svc.write_universe = lambda *a, **k: None
    svc.write_snapshot = lambda *a, **k: None
    sent, gate, fail = [], None, False

    async def slow_worker():
        await gate.wait()
        if fail:
            raise RuntimeError("worker killed")
        svc.proc = type("P", (), {"stdin": object(), "poll": lambda self: None, "kill": lambda self: None})()

    svc.ensure_worker = slow_worker
    svc._write = lambda data: sent.append(json.loads(data))

    async def go():
        nonlocal gate, fail
        gate = asyncio.Event()
        res = await asyncio.wait_for(svc.start_run({"nodes": [], "edges": []}, None, None), 1.0)
        assert res["ok"] and svc.runs[res["run"]]["status"] == "running" and not sent
        gate.set()
        await svc._launch_task
        assert sent and sent[0]["cmd"] == "run" and sent[0]["run"] == res["run"] and svc.state == "busy"
        # second run, cancelled while the worker is still starting
        svc.runs[res["run"]]["status"] = "done"
        gate = asyncio.Event()
        res2 = await svc.start_run({"nodes": [], "edges": []}, None, None)
        svc.cancel(res2["run"])
        gate.set()
        await svc._launch_task
        assert svc.runs[res2["run"]]["status"] == "cancelled" and len(sent) == 1
        # a worker that fails to start ends the run with an error and frees the slot
        fail, gate = True, asyncio.Event()
        res3 = await svc.start_run({"nodes": [], "edges": []}, None, None)
        gate.set()
        await svc._launch_task
        assert svc.runs[res3["run"]]["status"] == "error" and "could not start" in svc.runs[res3["run"]]["error"] and svc.active is None

    asyncio.run(go())
