# GENESIS research protocol v1.0 (DRAFT, not yet signed)

Independent of the v3.1 protocol (which stays untouched and protected). Every statistical procedure named here is
implemented and unit-tested in `packages/research/src/nexus_research` (file in brackets).

## 1. Scope and roles
* Exploratory work may run without sign-off inside an owner-approved budget. Confirmatory work needs a
  pre-registered manifest signed by the owner **before** labels in the test period exist or are opened.
* Automated actors (GENESIS, schedulers, agents) cannot approve themselves, set scoring rules, read protected data
  or evaluate held-out labels (`manifests.py`: confirmatory APPROVED_FOR_SANDBOX and CANDIDATE need a named human;
  CANDIDATE also needs an independent reviewer).
* No research job has broker credentials, order routes, production database writes or the ability to change risk
  limits or deployment state. NEXUS Terminal stays read-only; Alpha X has no live execution path.

## 2. Data
* Point-in-time only: every fact carries `event_time` and `available_at`; features use `available_at ≤ decision
  time` ([data/pit.py]; test: future mutation cannot change a past snapshot).
* Information date = max(decision date, label end); protected windows are refused by the vault ([vault.py]).
* Current index membership is never used for past dates; missing history stays missing (no synthetic fills).
* Recorder events carry the canonical envelope ([data/schema.py]); replay is ordered by availability and hashed
  ([data/replay.py]).

## 3. Labels
Declared per study in the manifest: start, end, entry delay, price used (conservative next-bar or feasible bid/ask),
horizon in sessions of the right exchange calendar, and the direction band (volatility-scaled or cost-aware).
Portfolio outcomes are kept separate from model scores.

## 4. Splits ([evaluators/splits.py])
* Chronological expanding or rolling walk-forward; training decisions end `horizon + embargo` sessions before each
  test block (`walk_forward`, `Fold.check_no_overlap`).
* Combinatorial purged CV for strategy-family diagnostics (`cpcv`, `cpcv_paths`).
* Nested tuning: hyper-parameters chosen on inner folds only; calibration on a separate development block.
* Cross-sectional rows from the same date are never split across train/test.

## 5. Tests and corrections ([evaluators/stats.py], [evaluators/metrics.py])
* Paired differences: calendar-month block bootstrap, same blocks for both models, 5,000 draws for confirmatory
  tests (`paired_block_bootstrap_mean`, `paired_block_bootstrap`); two-sided p with the (1+k)/(B+1) rule.
* Families: Holm (FWER) for confirmatory families, Benjamini-Hochberg for exploratory screens.
* Equivalence (claims of "no difference"): TOST with the margin fixed in the manifest.
* Direction skill: macro-F1 minus the model's own within-month shuffled null (keeps class shares).
* Volatility: R² and QLIKE; drawdown: AUC, Brier skill against a training-period constant, ECE.
* Signals: per-date rank IC with Newey-West t; portfolio: net return, Sharpe/Sortino with stated frequency, max
  drawdown, expected shortfall, turnover, capacity.
* Strategy search: every configuration tried is in the trial ledger; report PSR, Deflated Sharpe Ratio with the
  ledger's trial count and Sharpe variance, and PBO by CSCV.
* Seeds: ≥ 5 for finalist deep/RL models; report mean and spread; never select the best seed.

## 6. Economics ([costs/])
* Fees: dated schedule `IN-2026-12-03` (Dhan/Zerodha printed rates, NSE page not yet confirmed) or
  `US-2026-12-03`; a new schedule is added, never edited, when rates change.
* Execution: half-spread + square-root impact (eta stated) + participation cap; results at 1x, 2x and 3x stress.
* A candidate is economically relevant only if its lower confidence bound of net benefit clears the pre-declared
  hurdle (TBD-audit) at 2x costs.

## 7. Rejection rules (any one rejects a challenger)
Wins only through higher leverage or turnover, one instrument, one regime, one seed, impossible execution
(same-bar fills, unavailable mid-price), zero-cost evaluation, or a test that was opened before the freeze.

## 8. Model states and promotion
candidate → research validated → shadow → paper → approved pilot → production → suspended/retired. Every
transition beyond "research validated" needs the owner. Paper validation requires a pre-declared number of
independent trades/regimes and matured labels, not a calendar count. If every challenger fails, the system stays
in cash/paper and the negative result is published internally.

## 9. Reinforcement learning
Offline and simulated only. Deterministic baselines first; contextual bandits; behaviour cloning; offline CQL/IQL/
TD3+BC only with support diagnostics; online RL only inside a calibrated simulator. Identical action masks and hard
projections in training and evaluation; record proposed vs applied actions. No live exploratory RL, ever.

## 10. Evolutionary search
Typed expression trees from a whitelisted operator set (no future operators, bounded depth), complexity/turnover/
correlation penalties, deduplication, equal-budget comparison with random search and Optuna. All trials counted.

## 11. Reporting
Every workstream report: question, pre-registration reference, data and PIT definition, splits, baselines, all
results with intervals (including failures), trial count, deviations, limitations, reproduction commands, artifact
hashes. Reports are evidence-register entries.

## 12. Deviations
Any change after data exposure is a dated entry in the evidence register (kind DECISION) with the reason; the
original manifest is superseded, never edited.

Signature: _owner, date_ — not signed yet.
