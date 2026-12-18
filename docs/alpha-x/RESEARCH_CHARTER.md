# GENESIS research charter (draft for owner sign-off)

> **Scope amendment A1 (owner instruction, 2026-12-03).** "The full research or whole project should only focus on
> Indian market and global economics but ignore the USA equities for now." From this date: research questions are
> answered on Indian instruments (NSE/BSE cash, index and stock F&O); global economic and market series (US rates,
> US index levels, FX, crude, volatility) are allowed as **inputs**; US-equity strategies, the US PPO notebook and
> new US experiments are paused. Completed US work (GX-R001, GX-E001..E003) stays on record as legacy and is not
> extended. India strategy selection and the pre-registration drafts: `docs/alpha-x/research/INDIA_STRATEGY_RESEARCH.md`
> and `research/protocols/india/preregistration_drafts.json`. Multiple-testing rule added: the Harvey-Liu Sharpe
> haircut (BHY over the ledger family) is reported for every strategy, with a hurdle of haircut t >= 3.

The research questions of the GENESIS spec (section 2), each with its primary estimand, the data it needs and
whether that data exists today, the baseline it must beat, and how it fails. Thresholds marked *TBD-audit* are
fixed after the liquidity/cost audit and **before** any test data is opened; they are never chosen after seeing
results. Status is updated only through the evidence register.

Common rules: same rows, dates, costs and trade opportunities for every candidate; purged walk-forward with
embargo ≥ the longest label; paired month-block bootstrap (5,000 draws for confirmatory tests); Holm within each
family, Benjamini-Hochberg for exploratory screens; every trial counted in the trial ledger; Deflated Sharpe Ratio
and PBO for any strategy search; costs from a dated schedule at 1x/2x/3x stress; ≥ 5 seeds for finalist deep/RL
models; null and negative results reported.

| ID | Question | Primary estimand | Data (status today) | Must beat | Fails if | Status |
|---|---|---|---|---|---|---|
| R1 | Which features predict executable net returns beyond strong numeric and calendar baselines? | Δ cross-sectional rank IC of net (after-cost) forward returns, and Δ net long-short return, vs numeric champion | India daily bars via Dhan (to fetch; dev ≤ 2024-12-31); US history (dev only) | momentum/reversal, ridge, LightGBM on technicals, calendar controls | CI of Δ includes 0 after Holm, or edge vanishes at 2x costs | G0: numeric baselines reproduced (US v3) |
| R2 | Which signals improve calibrated risk and tail forecasts? | Δ QLIKE (volatility), Δ Brier skill and ECE (drawdown) | same | HAR-RV, EWMA/GARCH, trailing-vol logistic | no QLIKE/Brier gain or calibration worse | planned (G2) |
| R3 | Do images add value beyond the price/depth tensors they are drawn from? | Δ primary metric of chart model vs raw-sequence model on identical rows | v3 data (US, dev); India bars later | raw OHLCV sequence model (TCN/LSTM), numeric champion | Δ ≤ 0 or within TOST margin | planned (G2/G3, GPU) |
| R4 | Does event text add value beyond event dates, entity identity, numerical surprises and history? | Δ beyond calendar+company+numeric (v3 H8f design) | SEC filings (US, dev); Indian exchange announcements (rights TBD) | calendar + company + numeric controls | v3 already: +0.007 R² beyond calendar+company (post-hoc); must replicate on fresh data | planned (G3) |
| R5 | Do order-book features survive spread, latency and impact? | net P&L of a book-feature signal after measured spread, delay and impact | **does not exist yet**: Dhan depth must be recorded prospectively | simple imbalance rule, no-trade | no positive net value under pessimistic fills | blocked on recorder (G1) |
| R6 | Do options surfaces improve cash-equity decisions and risk estimates? | Δ R2/R1 metrics when IV/skew/OI features are added | option-chain snapshots (record); expired-options history via Dhan (5 y, ATM-relative) | R1/R2 champions | no gain | planned (G3) |
| R7 | Do macro vintages and cross-market data improve allocation? | Δ portfolio Sharpe / drawdown with PIT macro (ALFRED vintages) | FRED/ALFRED (key configured), India macro sources TBD | no-macro control | no gain (V1 D-033 found none at stock level) | planned |
| R8 | Can RL beat equally constrained deterministic portfolio construction or execution? | Δ net Sharpe and max drawdown on identical simulated trajectories, same hard limits | needs a validated simulator first | cash, equal weight, momentum, vol-target, constrained mean-variance, TWAP | any exploit, single seed, higher leverage/turnover, or no gain | gated: no RL before simulator economics pass (G4) |
| R9 | Does continual learning beat periodic frozen retraining without forgetting? | Δ forward metric vs fixed/expanding/rolling refit; backward transfer | matured labels over time | periodic refit | worse or forgets past regimes | planned (G4) |
| R10 | Does automated factor search add robust value after correcting for search? | DSR and PBO of the discovered set; OOS IC | India/US bars (dev) | random search and Optuna at equal budget | PBO ≥ 0.5 or DSR < 0.95 or no edge over random search | planned (G4) |
| R11 | Does the combined system beat its strongest simpler champion? | Δ net performance vs champion on the locked test | AX-IN-HIST + AX-IN-FWD | the champion | CI includes 0 | G5 only |
| R12 | Does it survive regime, market and execution shifts? | worst-slice performance across regimes, markets, 3x costs | all | — | any slice materially negative | G5 only |

Primary confirmatory venue: India (AX-IN-HIST + AX-IN-FWD), because every US period is already spent
(`docs/alpha-x/PROTECTED_BOUNDARY.md`). US work replicates and develops.

Signature: _owner, date_ — not signed yet.
