# Literature and tooling matrix (G0)

Primary-source metadata for every entry was fetched on 2026-12-03 by `tools/alpha_x/fetch_literature.py`
(`research/literature/sources.json`: GitHub licence, last push, pinned default-branch commit, latest release;
arXiv title, first author, date and full abstract). "Claimed result" quotes or closely paraphrases the authors'
abstract; **none of these claims has been reproduced by GENESIS yet** (column "Reproduced"). Relevance is our
judgement for Alpha X, not a property of the work.

## Autonomous research and factor discovery

| Source (verified) | Question | Data / benchmark | Claimed result (authors) | Limits for us | Decision | Reproduced |
|---|---|---|---|---|---|---|
| RD-Agent(Q), arXiv 2505.15155 (Li et al., 2025); `microsoft/RD-Agent` MIT, v1.0.0, commit 484776c | LLM multi-agent loop that jointly evolves factors and models, with a bandit scheduler choosing the research direction | "real markets" (abstract); benchmarks: classical factor libraries, deep time-series models | "up to 2X higher annualized returns than classical factor libraries using 70% fewer factors"; outperforms SOTA deep time-series models | LLM-in-the-loop cost and nondeterminism; search bias must be counted; owner has no paid LLM budget | Design reference for GENESIS roles, state machine and bandit scheduling; run locally only if an LLM budget is approved | no |
| The AI Scientist, arXiv 2408.06292 (Lu et al., 2024); `SakanaAI/AI-Scientist` licence NOASSERTION | Fully automated idea → code → experiment → paper → automated review | ML research templates | Generates full papers, judged by an automated reviewer | Custom licence; executes LLM-written code (sandboxing is essential) | Reference only (tree search, reviewer role); never copy code | no |
| The AI Scientist-v2, arXiv 2504.08066 (Yamada et al., 2025); `SakanaAI/AI-Scientist-v2` NOASSERTION | Agentic tree search over experiments | ML workshop papers | "first entirely AI generated peer-review-accepted workshop paper" | as above | Reference for bounded experiment trees | no |
| AlphaGen, arXiv 2306.12964 (Yu et al., 2023); `RL-MLDM/alphagen` **no licence** | RL that generates a *synergistic set* of formulaic alphas, rewarding the combination's performance | "real-world stock market data" | effective and efficient for trend forecasting; "higher returns compared to previous approaches" in simulation | No licence (all rights reserved); RL search on returns overfits without trial accounting | Re-implement the idea in GENESIS's typed DSL; compare with random search and GP at equal budget (R10) | no |
| Qlib, arXiv 2009.11189 (Yang et al., 2020); `microsoft/qlib` MIT, v0.9.8 | AI-oriented quant platform: data, factors (Alpha158/360), models, backtests | China A-shares/US datasets | platform paper | China/US calendars; costs simplistic; V1 already re-implemented Alpha158 (parity checked vs pyqlib 0.9.7) | Use the V1 Alpha158 port as a feature set; Qlib as a cross-check | partly (V1 D-046 parity) |

## Reinforcement learning and environments

| Source (verified) | Question | Data / benchmark | Claimed result (authors) | Limits for us | Decision | Reproduced |
|---|---|---|---|---|---|---|
| FinRL, arXiv 2011.09607 (Liu et al., 2020); `AI4Finance-Foundation/FinRL` MIT, v0.3.8 | Beginner-friendly DRL library for stock trading | US stocks, DOW 30 tutorials | library paper | Bar-level simulators with simple costs; known backtest-overfitting risk | Benchmark environments only; costs/assumptions replaced by ours | no |
| FinRL-Meta, arXiv 2211.03107 (Liu et al., 2022); MIT, v0.3.6 | Market environments and benchmarks, addressing "low signal-to-noise, survivorship bias, overfitting" | multiple markets | environments + curriculum | same | Reference for environment design | no |
| Gymnasium, arXiv 2407.17032 (Towers et al., 2024); MIT, v1.4.0 | Standard RL environment API | — | API standard | — | **Adopt** as the env interface of the shared simulator | n/a |
| Minari (`Farama-Foundation/Minari`, NOASSERTION, v0.6.0) | Offline-RL dataset format | — | — | licence to check | Adopt the dataset conventions only after licence review | n/a |
| Stable-Baselines3 (`DLR-RM/stable-baselines3`, MIT, v2.9.2) | Reliable online RL implementations | — | — | online RL only in simulation | First simulated-RL baseline (PPO/SAC/DQN) | no |
| d3rlpy, arXiv 2111.03788 (Seno & Imai, 2021); MIT, v2.8.1, last push 2025-09 | Offline RL library | D4RL, Atari benchmark | large-scale benchmark "to ensure implementation quality" | maintenance slowing | CQL/IQL/TD3+BC candidates, pinned version | no |
| RLlib, arXiv 1712.09381 (Liang et al., 2017); `ray-project/ray` Apache-2.0 | Distributed RL abstractions | — | scalable primitives | heavy dependency | Only if single-node experiments need scale | n/a |
| CQL, arXiv 2006.04779 (Kumar et al., 2020) | Conservative value estimates against distribution shift | D4RL-style control | "2-5 times higher final return" than prior offline methods | control benchmarks ≠ markets; needs action support | Offline-RL candidate with support diagnostics | no |
| IQL, arXiv 2110.06169 (Kostrikov et al., 2021) | Offline RL without querying unseen actions | D4RL | state of the art on D4RL | as above | candidate | no |
| TD3+BC, arXiv 2106.06860 (Fujimoto & Gu, 2021) | Minimal offline RL: add a BC term | D4RL | matches SOTA, less than half the run time | as above | **first** offline-RL baseline (simplest) | no |
| ABIDES, arXiv 1904.12066 (Byrd et al., 2019); `abides-sim/abides` NOASSERTION, last push 2023 | Agent-based discrete-event market simulation (ITCH/OUCH) | synthetic | used to develop a market-impact model | stale; synthetic markets prove nothing about real profit | Synthetic robustness scenarios only (spec section 8) | no |

## Continual learning and drift

| Source (verified) | Question | Claimed result | Decision | Reproduced |
|---|---|---|---|---|
| EWC, arXiv 1612.00796 (Kirkpatrick et al., 2016) | Avoid catastrophic forgetting by slowing learning on important weights | maintains old-task expertise | replay-regularised fine-tuning candidate (R9) | no |
| Avalanche, arXiv 2104.00405 (Lomonaco et al., 2021); MIT, v0.6.0, last push 2025-03 | End-to-end continual-learning library | reproducible CL benchmarks | Reference/benchmarks; maintenance risk | no |
| River, arXiv 2012.04740 (Montiel et al., 2020); BSD-3, 0.27.0 | Streaming ML and drift detection | library | **Adopt** for drift detectors (ADWIN/Page-Hinkley) in monitoring | n/a |

## Sequence, LOB and foundation models

| Source (verified) | Question | Claimed result | Limits | Decision | Reproduced |
|---|---|---|---|---|---|
| DeepLOB, arXiv 1808.03668 (Zhang et al., 2018); code repo **no licence** | CNN+LSTM on limit-order books | outperforms prior methods on FI-2010; generalises on LSE quotes | needs our own recorded depth; snapshot feeds ≠ full LOB | Re-implement after AX-REC development data exists (R5) | no |
| PatchTST, arXiv 2211.14730 (Nie et al., 2022) | Patching + channel independence for forecasting; self-supervised pre-training | SOTA long-term forecasting; masked pre-training transfers | benchmarks are not returns | Numeric challenger and SSL candidate | no |
| Chronos, arXiv 2403.07815 (Ansari et al., 2024); Apache-2.0, v2.3.2 | Pretrained probabilistic time-series LMs | comparable/superior zero-shot accuracy on new datasets | pretraining corpus/cutoff must be checked for leakage; V1 E24 (Kronos) failed | Candidate only with verified cutoff and fresh test | no |

## Engineering tools (from the Alpha X shortlist)

| Repository | Licence (API) | Latest release | Decision for G0-G2 |
|---|---|---|---|
| nautechsystems/nautilus_trader | LGPL-3.0 | v1.231.0 | Event-driven engine spike candidate (ADR pending) |
| QuantConnect/Lean | Apache-2.0 | v2.4.0.1 | Alternative engine; choose one |
| dhan-oss/DhanHQ-py | MIT | v2.3.0 | Reference; terminal uses its own read-only adapter (SDK prints tokens) |
| mlflow/mlflow | Apache-2.0 | v3.18.0 | Candidate tracker; GENESIS evidence register + trial ledger first |
| optuna/optuna | MIT | v5.1.0 | Nested-fold tuning with trial budgets (counted in the ledger) |
| polakowo/vectorbt | NOASSERTION | v1.2.2 | Licence review before use |
| dcajasn/Riskfolio-Lib | BSD-3 | — | Portfolio construction candidate |
| lballabio/QuantLib | NOASSERTION (BSD-style) | v1.44 | Pricing reference |
| ranaroussi/quantstats | Apache-2.0 | v0.0.86 | Reporting reference; our metrics are tested independently |
| feast-dev/feast | Apache-2.0 | v0.68.0 | Not needed: GENESIS PIT store (DuckDB/Parquet) first |
| timeseriesAI/tsai | Apache-2.0 | v1.0.1 | Sequence-model challengers |
| huggingface/pytorch-image-models | Apache-2.0 | v1.0.31 | CV backbones (per-checkpoint licences) |

## Methodology references (bibliographic, not machine-verified in this pass)

* Bailey & López de Prado, "The Deflated Sharpe Ratio", SSRN 2460551 (2014) — implemented in `stats.deflated_sharpe_ratio`.
* Bailey, Borwein, López de Prado & Zhu, "The Probability of Backtest Overfitting", eScholarship 4w1110bb —
  implemented in `stats.pbo_cscv`.
* Bailey & López de Prado (2012), probabilistic Sharpe ratio — `stats.probabilistic_sharpe_ratio`.
* López de Prado (2018), *Advances in Financial Machine Learning*: purging, embargo, CPCV — `evaluators/splits.py`.
* Holm (1979); Benjamini & Hochberg (1995); Künsch (1989) block bootstrap; Newey & West (1987); Patton (2011)
  QLIKE; Schuirmann (1987) TOST — `evaluators/stats.py`, `metrics.py`.
* Harvey, Liu & Zhu (2016), "...and the Cross-Section of Expected Returns" (multiple-testing hurdle).
* Gu, Kelly & Xiu (2020), "Empirical Asset Pricing via Machine Learning"; Jiang, Kelly & Xiu (2023),
  "(Re-)Imag(in)ing Price Trends" (the chart-CNN design that v3's JKX network follows).
* Almgren et al. (2005) and Tóth et al. (2011) on square-root market impact — `costs/slippage.py`.
