"""Build notebooks/colab/GENESIS_G0_Colab.ipynb (hardware inventory, GPU smoke benchmarks, cross-platform
reproduction of G0-R1). Run: python tools/alpha_x/make_colab_notebook.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}


def code(text: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": text.strip("\n").splitlines(keepends=True)}


CELLS = [
    md("""
# NEXUS Alpha X / GENESIS - G0 on Colab

**What this does (about 10 minutes on any GPU runtime):**
1. Records the real hardware of this Colab session (GPU model, VRAM, CUDA, CPU, RAM, disk).
2. Runs smoke benchmarks: CUDA matrix multiply at fp32 / tf32 / fp16 / bf16, a ResNet-50 training step with mixed
   precision, host-to-GPU copy speed, LightGBM on CPU and (if available) GPU.
3. Re-runs reproduction **G0-R1** (the v3 numbers-only baselines) on Colab's Linux stack, to check that the result
   matches the laptop run bit for bit.

Everything is written to `MyDrive/antigravity_workspace/nexus_alpha_x/runs/`. Nothing is trained on protected data:
the research package refuses rows after 2026-11-30 for US stocks (v3.1 forward test).

**How to run:** Runtime -> Change runtime type -> any GPU (A100 / L4 / T4) -> Runtime -> Run all. When it says DONE,
tell Claude; it reads the results from Drive.
"""),
    code("""
from google.colab import drive
drive.mount('/content/drive')
import os, pathlib, subprocess, sys, json, datetime
BASE = pathlib.Path('/content/drive/MyDrive/antigravity_workspace/nexus_alpha_x')
CODE = BASE / 'code'
assert (CODE / 'packages/research/pyproject.toml').exists(), 'Code not staged on Drive: ask Claude to run tools/alpha_x/sync_to_drive.py'
os.environ['NEXUS_RESEARCH_ROOT'] = str(CODE)          # the vault reads research/protocols/protected_boundary.json from here
print(json.loads((CODE / 'STAGED.json').read_text())['staged_utc'])
"""),
    code("""
# Install the research package from the Drive copy (plus duckdb, which Colab does not ship).
!pip -q install duckdb "{CODE}/packages/research"
import nexus_research, nexus_research.vault as V
print('nexus_research from', nexus_research.__file__)
print([r['id'] for r in V.Vault.load().status() if r['enforced']])
"""),
    code("""
# 1-2. Hardware inventory + benchmarks
STAMP = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
out = BASE / 'runs' / 'hardware' / f'colab_{STAMP}.json'
!python -m nexus_research.hardware --gpu --out "{out}"
"""),
    code("""
# 3. Cross-platform reproduction of G0-R1 (data: the v3 zip and SPY extension already on Drive; reference tables from
#    the public v3 repository pinned at commit 37ff094)
V3 = pathlib.Path('/content/nexus-alpha-v3')
if not V3.exists():
    subprocess.run(['git', 'clone', '-q', 'https://github.com/harshatangirala/nexus-alpha-v3-university-of-wollongong-in-dubai', str(V3)], check=True)
subprocess.run(['git', '-C', str(V3), 'checkout', '-q', '37ff0940e34bbda0bd9929cff5dc2d8c51777b77'], check=True)
DATA = pathlib.Path('/content/drive/MyDrive/antigravity_workspace/nexus_alpha_v3/data')
from nexus_research.reproduction.v3_numeric import run
res = run(DATA / 'nav3_bars_66.zip', DATA / 'spy_extension.parquet', V3, BASE / 'runs' / f'GX-R001_colab_{STAMP}')
print(json.dumps({k: res[k] for k in ('panel', 'verdicts', 'max_abs_diff_by_model', 'environment', 'runtime_s')}, indent=1))
"""),
    md("""
## DONE
Tell Claude: "Colab G0 finished". It will read `runs/hardware/colab_*.json` and `runs/GX-R001_colab_*` from Drive,
compare them with the laptop run and record both in the evidence register (including any failure).
"""),
]


RL_CELLS = [
    md("""
# GENESIS GX-E004 - PPO vs deterministic portfolio baselines (simulation only)

Pre-registered before running (exploratory, simulation only, never real money):
* Environment: `nexus_research.rl.PortfolioEnv`, 20 most liquid v3 US stocks, weekly decisions, next-open execution,
  max weight 0.2, 6 bps one-way costs; identical to GX-E003 (the deterministic baselines already measured locally).
* PPO (Stable-Baselines3, MLP 64x64, default hyper-parameters, 200,000 steps), **5 seeds**, fitted on 2016-10..2020-12
  only. No tuning on 2022-23 or 2024-26.
* Report every seed. **Reject** PPO unless its mean beats equal weight in BOTH later windows at 3x costs.

Runtime: about 15-25 minutes (PPO with small MLPs runs on the CPU; the GPU is not needed for this one).
Run all, then tell Claude "Colab RL finished".
"""),
    code("""
from google.colab import drive
drive.mount('/content/drive')
import os, pathlib, subprocess, json, datetime
BASE = pathlib.Path('/content/drive/MyDrive/antigravity_workspace/nexus_alpha_x'); CODE = BASE / 'code'
os.environ['NEXUS_RESEARCH_ROOT'] = str(CODE)
!pip -q install duckdb "stable-baselines3>=2.4" "{CODE}/packages/research"
V3 = pathlib.Path('/content/nexus-alpha-v3')
if not V3.exists():
    subprocess.run(['git', 'clone', '-q', 'https://github.com/harshatangirala/nexus-alpha-v3-university-of-wollongong-in-dubai', str(V3)], check=True)
subprocess.run(['git', '-C', str(V3), 'checkout', '-q', '37ff0940e34bbda0bd9929cff5dc2d8c51777b77'], check=True)
DATA = pathlib.Path('/content/drive/MyDrive/antigravity_workspace/nexus_alpha_v3/data')
"""),
    code("""
import numpy as np, torch
from stable_baselines3 import PPO
from nexus_research.experiments.gx_e003_rl_baselines import WINDOWS, load_universe, window_env
from nexus_research.rl import BASELINES, EnvConfig, run_policy
o, c = load_universe(DATA / 'nav3_bars_66.zip', DATA / 'spy_extension.parquet', V3)
STAMP = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
OUT = BASE / 'runs' / f'GX-E004_ppo_{STAMP}'; OUT.mkdir(parents=True, exist_ok=True)
results = {'seeds': {}, 'baselines': {}, 'config': {'steps': 200_000, 'policy': 'MlpPolicy', 'net': '64x64 default'},
           'torch': torch.__version__}
a, z = WINDOWS['train_2016_20']
for seed in range(5):
    env = window_env(o, c, a, z, EnvConfig(step_sessions=5, max_weight=0.2, cost_bps=6.0))
    model = PPO('MlpPolicy', env, seed=seed, device='cpu', verbose=0).learn(200_000)
    def pol(obs, n, m=model):
        return m.predict(obs, deterministic=True)[0]
    results['seeds'][seed] = {f'{w}@{int(s)}x': run_policy(window_env(o, c, *WINDOWS[w], EnvConfig(step_sessions=5, max_weight=0.2, cost_bps=6.0, stress=s)), pol)
                              for w in WINDOWS for s in (1.0, 3.0)}
    print(seed, {k: round(v['sharpe'], 2) for k, v in results['seeds'][seed].items()})
for w in WINDOWS:
    for s in (1.0, 3.0):
        results['baselines'][f'{w}@{int(s)}x'] = {n: run_policy(window_env(o, c, *WINDOWS[w], EnvConfig(step_sessions=5, max_weight=0.2, cost_bps=6.0, stress=s)), p)
                                                  for n, p in BASELINES.items()}
(OUT / 'results.json').write_text(json.dumps(results, indent=1))
print('DONE ->', OUT)
"""),
]


def write(cells: list, name: str) -> Path:
    nb = {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"provenance": []},
                                       "kernelspec": {"display_name": "Python 3", "name": "python3"},
                                       "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
    p = ROOT / "notebooks/colab" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(nb, indent=1), encoding="utf-8")
    print(f"wrote {p}")
    return p


def main() -> None:
    write(CELLS, "GENESIS_G0_Colab.ipynb")
    write(RL_CELLS, "GENESIS_RL_PPO_Colab.ipynb")


if __name__ == "__main__":
    main()
