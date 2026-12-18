"""Experiment kinds the sandbox may run (a whitelist: the orchestrator cannot execute arbitrary code)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from ..backtest import SimConfig, equal_weight, simulate, top_k_weights
from ..evaluators import stats as T
from ..reproduction import v3_numeric as R
from ..vault import Vault
from .dsl import base_panel, evaluate
from .search import FactorProblem, genetic_search, random_search, select_distinct


def _us_panel(params: dict) -> dict[str, pd.DataFrame]:
    stocks = pd.read_csv(Path(params["v3"]) / "results/tables/dataset_stocks.csv")
    tickers = stocks["ticker"].astype(str).tolist()
    bars_d, _, _, _ = R.load_data(Path(params["zip"]), Path(params["spy_ext"]), tickers)
    w = {k: pd.DataFrame({t: bars_d[t].set_index("date")[k] for t in tickers}).sort_index()
         for k in ("open", "high", "low", "close", "volume")}
    Vault.load().check_dates("US", w["close"].index, context="factor search panel")
    return base_panel(w["open"], w["high"], w["low"], w["close"], w["volume"])


def _economics(panel: dict, f: pd.DataFrame, a: str, z: str) -> dict:
    idx = panel["close"].loc[a: pd.Timestamp(z) + pd.Timedelta(days=10)].index
    dec = idx[(np.arange(len(idx)) % 5) == 0]
    dec = dec[dec <= pd.Timestamp(z)]
    o, c, v = (panel[x].loc[idx] for x in ("open", "close", "volume"))
    sc = f.loc[dec]
    book = simulate(o, c, v, top_k_weights(sc, 10), SimConfig())
    ew = simulate(o, c, v, equal_weight(sc), SimConfig())
    ex = (book.returns - ew.returns).dropna()
    bs = T.circular_block_bootstrap_stat(ex.values, np.mean, block=20, n_boot=2000, seed=1)
    return {"net_ann": book.summary()["ann_return"], "ew_ann": ew.summary()["ann_return"], "excess_ann": bs.estimate * 252,
            "lo": bs.lo * 252, "hi": bs.hi * 252, "p": bs.p_two_sided, "turnover": book.summary()["avg_turnover"]}


def factor_search(params: dict, run_dir: Path) -> dict:
    """R10: genetic programming vs random search at equal budget on a development window, then exploratory
    evaluation of each method's distinct top-k (and the economics of its single best factor) on later windows."""
    panel = _us_panel(params)
    p = FactorProblem(panel, horizon=params.get("horizon", 5), stride=params.get("stride", 5))
    fit_w, budget, k = params["fit_window"], int(params["budget"]), int(params.get("top_k", 10))
    out = {"budget_per_method": budget, "fit_window": fit_w, "eval_windows": params["eval_windows"], "methods": {},
           "economics_best_factor": {}}
    total = 0
    with open(run_dir / "trials.jsonl", "w", encoding="utf-8") as trials_f:
        for method, fn in (("random", random_search), ("genetic", genetic_search)):
            ranked, trials = fn(p, budget, *fit_w, seed=params.get("seed", 0))
            for t in trials:
                trials_f.write(json.dumps(t) + "\n")
            total += len(trials)
            top = select_distinct(p, ranked[:300], k, *fit_w)
            rows = []
            for fit, n in top:
                f = evaluate(n, panel)
                row = {"expr": str(n), "size": n.size, "fit_ic": float(p.ic_series(f, *fit_w).mean())}
                for name, (a, z) in params["eval_windows"].items():
                    ic = p.ic_series(f, a, z)
                    t, pv = T.newey_west_tstat(ic.values, lags=2)
                    row[name] = {"ic": float(ic.mean()), "nw_t": t, "p": pv, "n": int(len(ic))}
                rows.append(row)
            for name in params["eval_windows"]:
                for r, a_ in zip(rows, T.holm([r[name]["p"] for r in rows])):
                    r[name]["p_holm"] = float(a_)
            out["methods"][method] = {"evaluated": len(trials),
                                      "valid": sum(1 for t in trials if t["fitness"] not in (None, float("-inf"))),
                                      "best_fit": ranked[0][0] if ranked else None, "top": rows}
            if top:
                best = evaluate(top[0][1], panel)
                for name, (a, z) in params["eval_windows"].items():
                    out["economics_best_factor"][f"{method}:{name}"] = {"expr": str(top[0][1]), **_economics(panel, best, a, z)}
    out["total_trials"] = total
    out["max_abs_t_expected_under_null"] = float(math.sqrt(2 * math.log(max(total, 2))))
    return out


EXPERIMENTS = {"factor_search": factor_search}
