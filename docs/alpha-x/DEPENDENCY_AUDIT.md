# Dependency audit (G0)

## Legacy V1 (`nexus-alpha` @ 03d4a3e)
Pinned in `requirements.lock`, `requirements-colab.txt`, `requirements-colab-repro.txt` (e.g. lightgbm 4.7.0,
numpy 2.5.4, pandas 3.1.1, pyarrow 26.0.1, scikit-learn 1.9.1, scipy 1.18.1, statsmodels 0.15.0, torch 2.15.0,
transformers 5.22.1, timm 1.0.31, streamlit 1.66.1, yfinance 1.8.0, optuna 5.0.0). Separate envs for qlib, OpenBB,
TradingAgents and a browser under `artifacts/envs/` (not in git). Runs only in its own environment (LEGACY-ADAPTER).

## Legacy v3 (`nexus-alpha-v3-…` @ 37ff094)
No lockfile: the notebook installs packages at runtime on Colab (Python 3.13 in the last runs). Exact versions of
the final run are recorded only inside the executed notebook history. Reproducing v3 GPU results therefore needs
the notebook's own install cell; G0-R1 shows the numbers-only part reproduces exactly with today's versions.

## GENESIS research package (`packages/research`)
`pyproject.toml` (Python ≥ 3.12, < 3.15) with `uv.lock` pinning: numpy, pandas, pyarrow, duckdb, scipy,
scikit-learn, lightgbm, pydantic (+ pytest, scikit-learn for tests). All permissive licences (BSD/MIT/Apache).
Separate from the terminal's API environment, so research upgrades cannot break the live service.
Optional `gpu` extra (torch) is installed only on Colab.

## NEXUS Terminal API (`services/api`)
Unchanged by GENESIS except where noted in commits; the recorder writes Parquet through pyarrow when installed.

## Open items
* No vulnerability scan has been run yet (pip-audit / osv-scanner): planned before any always-on service is added.
* LightGBM's sklearn wrapper warns that `eval_set` is deprecated in the installed version; G0-R1 still reproduces
  exactly. Migrate to `eval_X`/`eval_y` together with a reproduction check.
