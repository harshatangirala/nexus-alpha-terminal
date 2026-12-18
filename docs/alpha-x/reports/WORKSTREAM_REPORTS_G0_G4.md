# GENESIS workstream reports: first cycle (2026-12-03)

All runs are reproducible from the commands given; result files and hashes are in the evidence register
(`research/evidence/register.jsonl`). Every evaluation window below was already seen by earlier NEXUS studies, so
**every result is exploratory**. US data only (the Indian history is locked in AX-IN-HIST, and live India data is
blocked until a new Dhan token is installed).

---

## 1. Reproduction workstream: GX-R001, v3 numbers-only baselines

**Question.** Do the published v3 baseline scores follow from the stated data, labels, purge and models?
**Method.** Independent re-implementation (`nexus_research.reproduction.v3_numeric`) of notebook sections 3-8 on the
original data (`nav3_bars_66.zip`, SHA-256 in the run summary, plus the FULL run's cached SPY extension).
Pre-declared criterion: |ours − v3| ≤ 0.005 per score.
**Result.** 72/72 scores reproduced (3 models × 12 tasks × validation and test). Maximum absolute difference:
prior 0, `tech_gbm` 2.2e-16, `baseline_simple` 5.7e-7. Panel 64,550 rows (51,250 / 2,150 / 4,600 / 6,550), as in v3.
**Meaning.** v3's data lineage, label definitions, purge, row strides and baselines are exactly as reported.
**Limits.** Only the numbers-only part; the CV/NLP models need the GPU notebook (planned).
**Reproduce.** `uv run python -m nexus_research.reproduction.v3_numeric ...` (8.9 s on the laptop); regression gate
`packages/research/tests/test_reproduction.py`.

---

## 2. Numerical/economics workstream: GX-E001, do the v3 numeric signals earn money after costs?

**Question.** Do `tech_gbm` and `baseline_simple` direction scores, or fit-free momentum, reversal and low-volatility
signals, beat an equal-weight book of the same 50 stocks after costs?
**Design.** Weekly decisions at the close, execution at the next open; top-5 and top-10 equal-weight long-only books;
US fees (SEC/FINRA), 2 bps assumed spread, square-root impact, 1x/2x/3x stress; excess daily return vs equal weight
with a 20-day circular block bootstrap (5,000 draws); Holm across the 10 variants; PSR, DSR (10 trials), PBO (CSCV).

| Period | Rank IC of `tech_gbm` (NW t) | Equal-weight 50 (ann., Sharpe) | Best variant (excess ann.) | Any Holm p < 0.05? | Max DSR | PBO |
|---|---|---|---|---|---|---|
| 2022-01..2023-12 | +0.005 (+0.22) | +6.7%, 0.43 | `tech_gbm` top-5: +6.4% [−10.2%, +24.2%] | no (all 1.00) | 0.37 | 0.77 |
| 2024-01..2026-08 | −0.012 (−0.55) | +18.2%, 1.26 | `baseline_simple` top-5: +10.6% [−7.6%, +28.8%] | no (min 0.12) | 0.22 | 0.85 |

**Result: negative.** No signal beats equal weight net of costs with statistical support; the winning variant changes
between periods; PBO 0.77-0.85 says choosing the in-sample winner predicts a below-median outcome. Low volatility
lost to equal weight in 2024-26 (−14.2%/yr, CI [−26.8%, −2.6%] unadjusted; Holm 0.12).
**Consistent with** v3 (direction skill ≈ chance) and V1 (rank IC 0.02-0.03, not profitable after costs).
**Reproduce.** `uv run python -m nexus_research.experiments.gx_e001_economics` (57 s).

---

## 3. Evolutionary workstream: GX-E002, genetic programming vs random factor search (automated GENESIS run)

**Question (R10).** Does genetic programming over a typed, causal expression language find 5-session cross-sectional
factors that survive later windows better than random search at an equal budget?
**Design.** 1,500 evaluations per method (3,000 trials, all logged in `trials.jsonl`), fitness = mean rank IC on
2016-10..2020 minus a size penalty, distinct top-10 per method (correlation cap 0.7), evaluated on 2021, 2022-23 and
2024-01..2026-08 with Newey-West t and Holm; search-size hurdle for |t| ≈ √(2 ln 3000) = 4.0. Run end to end by the
orchestrator (screening → owner-budget approval → sandbox with a scrubbed environment → automated review).
**Result: REJECT.** No factor is positive with Holm p < 0.05 and |t| > 4 in every window. Fit-window ICs of
+0.03..+0.05 fall to −0.03..+0.06 out of sample. Genetic vs random: mean 2024-26 IC of the top-10 +0.0145 vs
+0.0136, i.e. **no advantage at equal budget**. Best-factor economics: every net excess CI includes 0 (e.g. genetic
best `lag(lag(ts_mean(range, 2), 60), 60)`: +11.4%/yr in 2024-26, CI [−6.9%, +30.2%], p 0.25). The only recurring
theme, trading-range level, looks like a volatility premium, not a stable signal.
**Reproduce.** `python -m nexus_research.genesis.orchestrator run` (48 s; deterministic seeds).

---

## 4. Reinforcement-learning workstream: GX-E003, deterministic baselines in the simulator

**Question.** What must any RL policy beat on identical trajectories?
**Design.** `PortfolioEnv` (Gymnasium API check passes), 20 most liquid v3 stocks, weekly decisions, next-open
execution, max weight 0.2, 6 bps one-way costs, 1x and 3x stress.

| Window | Equal weight (ann., Sharpe, MDD) | Momentum top-5 | Inverse vol | Cash |
|---|---|---|---|---|
| Train 2016-10..2020 | +24.8%, 1.20, −25.9% | +15.5%, 0.71 | +21.1%, 1.12 | 0 |
| 2022-23 | +0.5%, 0.14, −36.4% | +5.0%, 0.31 | −2.3%, −0.01 | 0 |
| 2024-01..2026-08 | +29.5%, 1.50, −20.3% | +35.7%, 1.38 | +23.3%, 1.38 | 0 |
| 2024-26 at 3x costs | +29.2%, 1.49 | +29.3%, 1.18 | +22.2%, 1.33 | 0 |

**Status.** The bar is set; PPO (5 seeds, fixed hyper-parameters, fitted on 2016-20 only) is in
`GENESIS_RL_PPO_Colab.ipynb` with a pre-declared rejection rule. Offline RL (TD3+BC/CQL/IQL) needs logged
behaviour trajectories with action support; not started.

---

## 5. Workstreams not yet run (honest status)

| Workstream | Blocker / next step |
|---|---|
| Multimodal (CV/NLP re-runs, fixed-scale charts, SSL) | GPU: Colab notebook to be built from the v3 pipeline after the G0 Colab run reports the GPU |
| Microstructure (R5) | No depth history exists; the archive records it once a valid Dhan token is installed |
| Derivatives (R6) | Option-chain snapshots recorded from the same moment; expired-options history (5 y) adapter planned |
| India numeric/economics (R1/R2 on Track B) | Needs a valid token to download Indian daily/intraday history (development ≤ 2024-12-31) |
| Continual learning (R9) | Needs matured forward labels; design in the protocol |
