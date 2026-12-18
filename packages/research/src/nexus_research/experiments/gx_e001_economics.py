"""GX-E001 (exploratory, US development data): do the v3 numbers-only signals earn net returns after costs?

Signals (decided at the close of every 5th session, v3 evaluation rows): tech_gbm and baseline_simple direction
scores P(UP) - P(DOWN) at 5 sessions (models fitted exactly as reproduced in GX-R001: train 2016-10..2020, inner
2021), plus fit-free momentum (20-day return), short-term reversal (-5-day return) and low volatility (-20-day
realised vol). Books: equal-weight top-k long-only (k = 5, 10) of the 50 v3 stocks, rebalanced weekly, executed at
the next open, versus the equal-weight 50-stock book on the same schedule and costs. Periods: 2022-01..2023-12 and
2024-01..2026-08 (both already seen by v3, so this is exploratory economics, not confirmation).

Pre-declared reporting: every variant (5 signals x 2 k = 10) is a trial; net excess daily return vs equal weight
with a circular block bootstrap (20 days), Holm across the 10; PSR and DSR (n_trials = 10); PBO by CSCV (10 splits);
cost stress 1x/2x/3x at a 2 bps spread plus a 10 bps sensitivity. US fees: SEC/FINRA from US-2026-12-03, zero
commission (assumption), no FX cost modelled (limitation for an India-based account).
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ..backtest import SimConfig, equal_weight, simulate, top_k_weights
from ..evaluators import stats as T
from ..evaluators.metrics import cross_sectional_ic
from ..manifests import ComputeLimit, Dataset, ExperimentManifest, Split, State, TrialLedger
from ..paths import repo_root
from ..reproduction import v3_numeric as R
from ..vault import Vault

PERIODS = {"val_2022_23": ("2022-01-01", "2023-12-31"), "test_2024_26": ("2024-01-01", "2026-08-31")}


def build_scores(zip_path: Path, spy_ext: Path, v3: Path):
    stocks = pd.read_csv(v3 / "results/tables/dataset_stocks.csv")
    tickers = stocks["ticker"].astype(str).tolist()
    bars_d, bars_h, cal, spy = R.load_data(zip_path, spy_ext, tickers)
    P = R.build_panel(bars_d, bars_h, cal, tickers, dict(zip(tickers, stocks["sector"].astype(str))))
    blocks = P["block"].to_numpy(dtype=object)
    TR, IN = blocks == "train", blocks == "inner"
    Y = {t: P[t].to_numpy(dtype=float) for t in R.TASKS}
    feats = {t: R.tech_frame(bars_d[t], bars_h[t], spy) for t in tickers}
    cols = list(next(iter(feats.values())).columns)
    tick = P["ticker"].to_numpy(dtype=object)
    X = np.full((len(P), len(cols)), np.nan, dtype=np.float32)
    for t in tickers:
        m = tick == t
        X[m] = feats[t].values[P.loc[m, "t_idx"].to_numpy()]
    fi = {c: i for i, c in enumerate(cols)}
    gbm, _ = R.calibrate(Y, R.fit_heads(Y, X, TR, IN, "gbm"), IN)
    simple_raw = R.fit_heads(Y, X[:, [fi[c] for c in R.SIMPLE_FEATS["dir"]]], TR, IN, "linear", tasks=[f"dir_{h}" for h in R.HORIZONS])
    for k in ("vol", "dd"):
        for h in R.HORIZONS:
            simple_raw[f"{k}_{h}"] = np.zeros(len(P))
    simple, _ = R.calibrate(Y, simple_raw, IN)
    S = P[["date", "ticker", "block", "ret_5"]].copy()
    S["tech_gbm"] = gbm["dir_5"][:, 2] - gbm["dir_5"][:, 0]
    S["baseline_simple"] = simple["dir_5"][:, 2] - simple["dir_5"][:, 0]
    S["momentum_20d"] = X[:, fi["ret_20d"]]
    S["reversal_5d"] = -X[:, fi["ret_5d"]]
    S["low_vol_20d"] = -X[:, fi["lrv_20d"]]
    S = S[np.isin(blocks, ["val", "test"])]
    wide = {k: pd.DataFrame({t: bars_d[t].set_index("date")[k] for t in tickers}).sort_index() for k in ("open", "close", "volume")}
    return S, wide


def run(zip_path: Path, spy_ext: Path, v3: Path, out_dir: Path, n_boot: int = 5000) -> dict:
    t0 = time.time()
    S, W = build_scores(zip_path, spy_ext, v3)
    Vault.load().check_dates("US", W["close"].index, context="GX-E001 prices")
    signals = ["tech_gbm", "baseline_simple", "momentum_20d", "reversal_5d", "low_vol_20d"]
    out: dict = {"experiment": "GX-E001", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "periods": {}}
    excess_matrix = {}
    for pname, (a, z) in PERIODS.items():
        sub = S[(S["date"] >= a) & (S["date"] <= z)]
        dates = sorted(sub["date"].unique())
        rng_idx = W["close"].loc[pd.Timestamp(dates[0]): pd.Timestamp(z) + pd.Timedelta(days=10)].index
        o, c, v = (W[k].loc[rng_idx] for k in ("open", "close", "volume"))
        per = {"decisions": len(dates), "ic": {}, "books": {}}
        for sgn in signals:
            ic = cross_sectional_ic(sub, "date", sgn, "ret_5")
            t, p = T.newey_west_tstat(ic.values, lags=4)
            per["ic"][sgn] = {"mean_rank_ic": float(ic.mean()), "nw_t": t, "p": p, "dates": int(len(ic))}
        scores = {sgn: sub.pivot(index="date", columns="ticker", values=sgn) for sgn in signals}
        ew_t = equal_weight(scores["tech_gbm"])
        bench = {s: simulate(o, c, v, ew_t, SimConfig(stress=s)) for s in (1.0, 2.0, 3.0)}
        per["books"]["equal_weight_50"] = {f"stress_{int(s)}x": bench[s].summary() for s in bench}
        for sgn in signals:
            for k in (5, 10):
                name = f"{sgn}_top{k}"
                tw = top_k_weights(scores[sgn], k)
                res = {s: simulate(o, c, v, tw, SimConfig(stress=s)) for s in (1.0, 2.0, 3.0)}
                wide10 = simulate(o, c, v, tw, SimConfig(spread_bps=10.0))
                gross = simulate(o, c, v, tw, SimConfig(fees=False, execution_costs=False))
                ex = (res[1.0].returns - bench[1.0].returns).dropna()
                ex2 = (res[2.0].returns - bench[2.0].returns).dropna()
                excess_matrix.setdefault(name, []).append(ex)
                bs = T.circular_block_bootstrap_stat(ex.values, np.mean, block=20, n_boot=n_boot, seed=7)
                per["books"][name] = {
                    "gross": gross.summary(), **{f"stress_{int(s)}x": res[s].summary() for s in res},
                    "spread_10bps": wide10.summary(),
                    "excess_vs_ew_1x": {"mean_daily": bs.estimate, "lo": bs.lo, "hi": bs.hi, "p": bs.p_two_sided,
                                        "ann": float(bs.estimate * 252), "info_ratio": T.sharpe(ex.values, 252),
                                        "psr_vs_0": T.probabilistic_sharpe_ratio(ex.values, 0.0)},
                    "excess_vs_ew_2x_ann": float(ex2.mean() * 252)}
        names = [n for n in per["books"] if n != "equal_weight_50"]
        holm = T.holm([per["books"][n]["excess_vs_ew_1x"]["p"] for n in names])
        for n, ph in zip(names, holm):
            per["books"][n]["excess_vs_ew_1x"]["p_holm"] = float(ph)
        srs = np.array([T.sharpe((per_ex := excess_matrix[n][-1]).values) for n in names])
        var_sr = float(np.var(srs, ddof=1))
        for n in names:
            per["books"][n]["excess_vs_ew_1x"]["dsr_10_trials"] = T.deflated_sharpe_ratio(excess_matrix[n][-1].values, len(names), var_sr)
        M = pd.concat([excess_matrix[n][-1] for n in names], axis=1).dropna().values
        pbo = T.pbo_cscv(M, n_splits=10)
        per["pbo"] = {k: v for k, v in pbo.items() if k != "logits"}
        out["periods"][pname] = per
    out["assumptions"] = {"spread_bps": 2.0, "sensitivity_spread_bps": 10.0, "eta": 0.7, "max_participation": 0.05,
                          "capital_usd": 1_000_000, "fees": "US-2026-12-03, zero commission, no FX cost",
                          "execution": "next open after the decision close"}
    out["runtime_s"] = round(time.time() - t0, 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(out, indent=1, default=float), encoding="utf-8")
    return out


def record(out: dict, out_dir: Path) -> None:
    led = TrialLedger()
    base = dict(programme="baseline", kind="exploratory",
                dataset=Dataset(name="nav3_bars_66.zip", market="US", universe="50 v3 stocks", information_date_max="2026-10-09",
                                pit_definition="decision at close, execution next open"),
                split=Split(scheme="fixed: fit 2016-10..2021 (v3), evaluate 2022-23 and 2024-01..2026-08", purge_sessions=40),
                target="net excess return vs equal weight", horizon_sessions=5, baselines=["equal_weight_50"],
                cost_schedule="US-2026-12-03 + 2 bps spread", compute_limit=ComputeLimit(cpu_hours=0.2),
                failure_criteria="Holm p >= 0.05 or excess <= 0 at 2x costs in either period", metrics=["excess", "ic", "dsr", "pbo"])
    for name in out["periods"]["val_2022_23"]["books"]:
        if name == "equal_weight_50":
            continue
        m = ExperimentManifest(id=f"GX-E001-{name}", title=f"GX-E001 {name}", hypothesis=f"{name} beats equal weight net of costs",
                               candidate=name, **base)
        for s in (State.SCREENED, State.APPROVED_FOR_SANDBOX, State.RUNNING, State.COMPLETED):
            m.advance(s, "genesis" if s != State.APPROVED_FOR_SANDBOX else "owner-delegated (exploratory budget)")
        res = {p: out["periods"][p]["books"][name]["excess_vs_ew_1x"] for p in out["periods"]}
        led.record(m, "COMPLETED", seed=0, metrics=res, family="GX-E001")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", default="C:/Users/harsh/Downloads/nav3_bars_66.zip")
    ap.add_argument("--spy-ext", default="G:/My Drive/antigravity_workspace/nexus_alpha_v3/data/spy_extension.parquet")
    ap.add_argument("--v3", default="C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai")
    ap.add_argument("--out", default=str(repo_root() / "research/reports/G2/GX-E001_economics"))
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    out = run(Path(a.zip), Path(a.spy_ext), Path(a.v3), Path(a.out))
    if a.record:
        record(out, Path(a.out))
    for p, per in out["periods"].items():
        print(f"== {p}  decisions {per['decisions']}  PBO {per['pbo']['pbo']:.2f}")
        for s, v in per["ic"].items():
            print(f"   IC {s:16s} {v['mean_rank_ic']:+.4f} (NW t {v['nw_t']:+.2f})")
        ew = per["books"]["equal_weight_50"]["stress_1x"]
        print(f"   EW50: ann {ew['ann_return']:+.3f} sharpe {ew['sharpe']:.2f} mdd {ew['max_drawdown']:.3f}")
        for n, b in per["books"].items():
            if n == "equal_weight_50":
                continue
            e = b["excess_vs_ew_1x"]
            print(f"   {n:22s} gross {b['gross']['ann_return']:+.3f} net1x {b['stress_1x']['ann_return']:+.3f} "
                  f"net3x {b['stress_3x']['ann_return']:+.3f} | excess {e['ann']:+.3f} [{e['lo']*252:+.3f},{e['hi']*252:+.3f}] "
                  f"p_holm {e['p_holm']:.2f} DSR {e['dsr_10_trials']:.2f} turnover {b['stress_1x']['avg_turnover']:.2f}")
    print("runtime", out["runtime_s"], "s")


if __name__ == "__main__":
    main()
