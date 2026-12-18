"""GX-E003 (exploratory): deterministic portfolio baselines in the RL environment on the v3 US data, the bar any
RL policy must clear on identical trajectories. Universe: the 20 most liquid v3 stocks (median dollar volume);
weekly decisions; max weight 0.2; costs 6 bps one-way (fees + half spread) at 1x and 3x stress.
Windows: train 2016-10..2020-12 (where an RL policy would be fitted), val 2022-01..2023-12, test 2024-01..2026-08.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from ..paths import repo_root
from ..reproduction import v3_numeric as R
from ..rl import BASELINES, EnvConfig, PortfolioEnv, run_policy
from ..vault import Vault

WINDOWS = {"train_2016_20": ("2016-10-10", "2020-12-31"), "val_2022_23": ("2022-01-01", "2023-12-31"),
           "test_2024_26": ("2024-01-01", "2026-08-31")}


def load_universe(zip_path: Path, spy_ext: Path, v3: Path, n: int = 20) -> tuple[pd.DataFrame, pd.DataFrame]:
    st = pd.read_csv(v3 / "results/tables/dataset_stocks.csv").sort_values("median_dollar_volume_m", ascending=False)
    tickers = st["ticker"].astype(str).tolist()[:n]
    bars_d, _, _, _ = R.load_data(zip_path, spy_ext, tickers)
    o = pd.DataFrame({t: bars_d[t].set_index("date")["open"] for t in tickers}).sort_index()
    c = pd.DataFrame({t: bars_d[t].set_index("date")["close"] for t in tickers}).sort_index()
    Vault.load().check_dates("US", c.index, context="GX-E003")
    return o, c


def window_env(o: pd.DataFrame, c: pd.DataFrame, a: str, z: str, cfg: EnvConfig) -> PortfolioEnv:
    i0 = max(0, c.index.searchsorted(pd.Timestamp(a)) - 60)
    i1 = c.index.searchsorted(pd.Timestamp(z), side="right") + 6
    return PortfolioEnv(o.iloc[i0:i1], c.iloc[i0:i1], cfg, start=60)


def run(zip_path: Path, spy_ext: Path, v3: Path, out: Path) -> dict:
    o, c = load_universe(zip_path, spy_ext, v3)
    res = {"universe": list(c.columns), "windows": {}}
    for w, (a, z) in WINDOWS.items():
        res["windows"][w] = {}
        for stress in (1.0, 3.0):
            cfg = EnvConfig(step_sessions=5, max_weight=0.2, cost_bps=6.0, stress=stress)
            for name, pol in BASELINES.items():
                res["windows"][w][f"{name}@{int(stress)}x"] = run_policy(window_env(o, c, a, z, cfg), pol)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", default="C:/Users/harsh/Downloads/nav3_bars_66.zip")
    ap.add_argument("--spy-ext", default="G:/My Drive/antigravity_workspace/nexus_alpha_v3/data/spy_extension.parquet")
    ap.add_argument("--v3", default="C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai")
    ap.add_argument("--out", default=str(repo_root() / "research/reports/G4/GX-E003_rl_baselines"))
    a = ap.parse_args()
    res = run(Path(a.zip), Path(a.spy_ext), Path(a.v3), Path(a.out))
    for w, r in res["windows"].items():
        print(f"== {w}")
        for k, v in r.items():
            print(f"   {k:20s} ann {v['ann_return']:+.3f} sharpe {v['sharpe']:+.2f} mdd {v['max_drawdown']:+.3f} turnover {v['avg_turnover']:.2f}")


if __name__ == "__main__":
    main()
