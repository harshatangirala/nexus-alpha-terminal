# Alpha X / GENESIS progress and evidence register

Generated from `research/evidence/register.jsonl` (append-only, hash-chained; `python -m nexus_research.evidence verify`).
Do not edit by hand: run `python -m nexus_research.progress`.

## Owner actions needed
1. ~~Paste a fresh Dhan token~~ done 2026-12-03, with PIN + TOTP: renewal and re-login are now automatic.
2. Sign or amend the proposed locks (AX-IN-HIST, AX-IN-FWD, AX-REC), `docs/alpha-x/RESEARCH_CHARTER.md` (now with
   scope amendment A1: India + global economics, US equities paused), `docs/alpha-x/RESEARCH_PROTOCOL.md` and the
   India pre-registrations `research/protocols/india/preregistration_drafts.json` before any India data is pulled.
3. Optional: run `GENESIS_G0_Colab.ipynb` (GPU inventory, still useful). Do NOT run `GENESIS_RL_PPO_Colab.ipynb`:
   it trains on US data, which amendment A1 pauses; an India version follows once India data exists.
4. V1 forward test: stalled since 2026-11-27 (scheduled task / laptop power) - your decision; GENESIS does not touch it.
5. Review `research/protocols/genesis/budget.json` (the exploratory budget drafted from your instruction).

## Completed (22)

| # | When (UTC) | Kind | Status | Title | Artifacts |
|---|---|---|---|---|---|
| 1 | 2026-12-03T11:36 | AUDIT | **COMPLETED** | Authenticated read-only audit of nexus-alpha @03d4a3e and nexus-alpha-v3-uow @37ff094 | `docs/alpha-x/REPO_AUDIT.md` (122ba6be41)<br>`research/legacy/audit/nexus-alpha_files.csv` (64429efa9b)<br>`research/legacy/audit/nexus-alpha-v3-uow_files.csv` (90cffc9d82)<br>`research/legacy/audit/duplicates.csv` (707577c962)<br>`tools/alpha_x/audit_repos.py` (92ff1dbde7) |
| 2 | 2026-12-03T11:36 | AUDIT | **COMPLETED** | Claim-to-evidence matrix for every v3 number in the Alpha X and GENESIS specs | `docs/alpha-x/CLAIMS_EVIDENCE.md` (0d11322694)<br>`research/legacy/claims_evidence.json` (28f2824498)<br>`tools/alpha_x/verify_claims.py` (b23f4df0d6) |
| 4 | 2026-12-03T11:36 | REPRODUCTION | **COMPLETED** | G0-R1: v3 numbers-only baselines reproduced by independent code | `research/reports/G0/GX-R001_v3_numeric_baselines/summary.json` (52e6c6aa4c)<br>`research/reports/G0/GX-R001_v3_numeric_baselines/comparison.csv` (89e758d8f5)<br>`packages/research/src/nexus_research/reproduction/v3_numeric.py` (71980c4bac) |
| 5 | 2026-12-03T11:36 | HARDWARE | **COMPLETED** | Laptop inventory and CPU benchmarks | `research/reports/G0/hardware/laptop.json` (691e612bf7)<br>`docs/alpha-x/GPU_BENCHMARK.md` (7b8efc608d) |
| 7 | 2026-12-03T11:36 | LITERATURE | **COMPLETED** | Primary-source literature and tooling matrix | `research/literature/sources.json` (0b7eab7ef7)<br>`docs/alpha-x/LITERATURE_MATRIX.md` (15e0c65c34) |
| 10 | 2026-12-03T11:36 | DATA | **COMPLETED** | Market archive (canonical recorder) in NEXUS Terminal | `services/api/nexus/archive.py` (1d2e3f8e34)<br>`services/api/tests/test_archive.py` (2f2ff22f31) |
| 13 | 2026-12-03T11:44 | EXPERIMENT | **COMPLETED** | GENESIS GX-E002: Evolutionary vs random factor search on the v3 US universe -> REJECT | `research/reports/genesis/GX-E002/manifest.json` (a3e43c8f40)<br>`research/reports/genesis/GX-E002/results.json` (8477140ee9)<br>`research/reports/genesis/GX-E002/trials.jsonl` (a7e2e9536a)<br>`research/reports/genesis/GX-E002/REPORT.md` (751d09df4b) |
| 14 | 2026-12-03T11:49 | EXPERIMENT | **COMPLETED** | GX-E001: v3 numeric signals vs equal weight after costs (US, exploratory) - NEGATIVE | `research/reports/G2/GX-E001_economics/results.json` (b459eaf002)<br>`packages/research/src/nexus_research/experiments/gx_e001_economics.py` (53eb584cae) |
| 15 | 2026-12-03T11:49 | EXPERIMENT | **COMPLETED** | GX-E003: deterministic portfolio baselines in the RL simulator (US) | `research/reports/G4/GX-E003_rl_baselines/results.json` (a6fda009cd)<br>`packages/research/src/nexus_research/rl.py` (c11034ecb4)<br>`packages/research/tests/test_rl.py` (31dfd3b28d) |
| 17 | 2026-12-03T11:49 | SOFTWARE | **COMPLETED** | Bar-level portfolio simulator with next-open fills, fees, spread, impact, participation cap | `packages/research/src/nexus_research/backtest.py` (7a1c196b78)<br>`packages/research/tests/test_backtest.py` (f9bd13833b) |
| 19 | 2026-12-03T11:49 | NOTE | **COMPLETED** | Workstream, economic profitability and validation reports (cycle 1) | `docs/alpha-x/reports/WORKSTREAM_REPORTS_G0_G4.md` (40c981f420)<br>`docs/alpha-x/reports/ECONOMIC_PROFITABILITY.md` (f118ae0767)<br>`docs/alpha-x/reports/VALIDATION_REPORT.md` (15811e2c72) |
| 21 | 2026-12-03T11:49 | SOFTWARE | **COMPLETED** | Research package: dependencies updated (gymnasium 1.4.0 added for the RL environment); 63 tests pass (supersedes #9) | `packages/research/pyproject.toml` (6f11d88e66)<br>`packages/research/uv.lock` (e423b91c9a) |
| 22 | 2026-12-03T11:50 | DATA | **COMPLETED** | Blocker resolved: owner installed a new Dhan token with PIN + TOTP (unattended re-login enabled); live data and archive recording resumed (supersedes #11) | `services/api/nexus/archive.py` (1d2e3f8e34) |
| 23 | 2026-12-03T11:52 | PROTOCOL | **COMPLETED** | Protected boundary (revision): vault hash checks tolerate git line-ending conversion (supersedes #3) | `research/protocols/protected_boundary.json` (10e33804bd)<br>`docs/alpha-x/PROTECTED_BOUNDARY.md` (07ca54ad8f)<br>`packages/research/src/nexus_research/vault.py` (b1829c1b77)<br>`packages/research/tests/test_vault.py` (fe58893432) |
| 25 | 2026-12-03T16:42 | SOFTWARE | **COMPLETED** | GENESIS orchestrator, sandbox, typed factor DSL and search (revision: DRAFT entries never run) (supersedes #16) | `packages/research/src/nexus_research/genesis/orchestrator.py` (b786227761)<br>`packages/research/src/nexus_research/genesis/dsl.py` (8f39761de5)<br>`packages/research/tests/test_genesis.py` (d15ac124b6)<br>`research/protocols/genesis/budget.json` (c2fb84047b)<br>`research/protocols/genesis/catalog.json` (5cb2c87259) |
| 26 | 2026-12-03T16:42 | PROTOCOL | **COMPLETED** | Charter, protocol, data rights, capability matrix (revision: scope amendment A1, India + global economics) (supersedes #24) | `docs/alpha-x/RESEARCH_CHARTER.md` (5d726bc76e)<br>`docs/alpha-x/RESEARCH_PROTOCOL.md` (19edfa947e)<br>`docs/alpha-x/DATA_RIGHTS.md` (cfe624a549)<br>`docs/alpha-x/DATA_CAPABILITY_MATRIX.md` (51b8738e1b)<br>`docs/alpha-x/DEPENDENCY_AUDIT.md` (7cb1ef0c2a) |
| 27 | 2026-12-03T16:42 | LITERATURE | **COMPLETED** | Deep dive of 14 SSRN papers for Indian strategies (owner-supplied PDFs) | `docs/alpha-x/research/paper_notes.md` (a9b8934764) |
| 28 | 2026-12-03T16:42 | DECISION | **COMPLETED** | India strategy selection and dashboard blueprint | `docs/alpha-x/research/INDIA_STRATEGY_RESEARCH.md` (229d7a6c79)<br>`docs/alpha-x/research/INDIA_DASHBOARD_BLUEPRINT.md` (845aada285) |
| 29 | 2026-12-03T16:42 | SOFTWARE | **COMPLETED** | Harvey-Liu haircut, BHY, trade-EV calculator and India signal library | `packages/research/src/nexus_research/evaluators/stats.py` (7d4b593271)<br>`packages/research/src/nexus_research/india/trade_ev.py` (03253a8c68)<br>`packages/research/src/nexus_research/india/signals.py` (963fd2ca7f)<br>`packages/research/tests/test_india.py` (4480b85d8e) |
| 31 | 2026-12-03T20:12 | SOFTWARE | **COMPLETED** | Quant desk v2: page-based terminal, live paper strategy engine, Thompson-bandit allocator, live alerts, economy, ticker | `docs/alpha-x/research/QUANT_ENGINE.md` (fe98da081e)<br>`services/api/nexus/strategies/engine.py` (f70190d90b)<br>`services/api/nexus/strategies/library.py` (b8d4d0172c)<br>`services/api/nexus/strategies/sim.py` (7b2ef899ba)<br>`services/api/nexus/strategies/allocator.py` (4b6a552103)<br>`services/api/nexus/live_alerts.py` (55469b5eb0)<br>`services/api/nexus/economy.py` (b89e005bfd)<br>`services/api/tests/test_strategy_desk.py` (58d2dfbf83) |
| 32 | 2026-12-03T20:12 | SOFTWARE | **COMPLETED** | NEXUS India engine for Colab GPU (one file) and the Dhan history exporter | `notebooks/NEXUS_INDIA_ENGINE_Colab.py` (8e62985a1d)<br>`tools/alpha_x/export_india_data.py` (e98ab0fd05) |
| 33 | 2026-12-03T20:12 | AUDIT | **COMPLETED** | Devil's-advocate audit of the quant engine (validation runs, not research results) | `docs/alpha-x/research/QUANT_ENGINE.md` (fe98da081e) |

## Failed (1)

| # | When (UTC) | Kind | Status | Title | Artifacts |
|---|---|---|---|---|---|
| 12 | 2026-12-03T11:36 | FAILURE | **FAILED** | Incident: automatic token renewal lost the renewed token | `services/api/nexus/tokens.py` (5ac26db9d9)<br>`services/api/tests/test_tokens.py` (3f71e7cd93) |

## Blocked (1)

| # | When (UTC) | Kind | Status | Title | Artifacts |
|---|---|---|---|---|---|
| 30 | 2026-12-03T16:42 | PROTOCOL | **BLOCKED** | India pre-registration drafts GX-IN-O3, S2, S1, O1, I1, CTRL | `research/protocols/india/preregistration_drafts.json` (a8abe5ed4c) |

## In-Progress (0)

_none_

## Planned (3)

| # | When (UTC) | Kind | Status | Title | Artifacts |
|---|---|---|---|---|---|
| 6 | 2026-12-03T11:36 | HARDWARE | **PLANNED** | Colab Pro+ GPU inventory and cross-platform reproduction | `notebooks/colab/GENESIS_G0_Colab.ipynb` (35d402bf67) |
| 18 | 2026-12-03T11:49 | EXPERIMENT | **PLANNED** | GX-E004: PPO (5 seeds) vs deterministic baselines - Colab notebook ready | `notebooks/colab/GENESIS_RL_PPO_Colab.ipynb` (4f2315469e) |
| 20 | 2026-12-03T11:49 | NOTE | **PLANNED** | Multimodal (CV/NLP) GPU re-runs, India history download, LOB/derivatives studies | - |

## Integrity

Entries: 33; chain check: OK.
