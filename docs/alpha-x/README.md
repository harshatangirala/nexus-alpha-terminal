# NEXUS Alpha X / GENESIS (research-first build)

Research engine behind NEXUS Terminal. No live execution exists or is planned before the gates in
`NEXUS_ALPHA_X_Master_Plan.md` §12 and `NEXUS_GENESIS_Evolution_Research_Master_Plan.md` §13 pass.

**Scope (amendment A1, 2026-12-03): Indian markets plus global economics. US equities paused** (US work below is
legacy, kept for the record).

| Read first | What it is |
|---|---|
| [research/QUANT_ENGINE.md](research/QUANT_ENGINE.md) | live strategy desk, learning allocator, alerts, economy, Colab GPU engine; the devil's-advocate audit and its findings |
| [research/INDIA_STRATEGY_RESEARCH.md](research/INDIA_STRATEGY_RESEARCH.md) | 14-paper deep dive, Indian costs and rules, strategy scores, the selected programme |
| [research/INDIA_DASHBOARD_BLUEPRINT.md](research/INDIA_DASHBOARD_BLUEPRINT.md) | desks, panels and models of the India dashboard; build order |
| [research/paper_notes.md](research/paper_notes.md) | per-paper notes (method, evidence, flaws, India use) |
| [PROGRESS.md](PROGRESS.md) | completed / failed / blocked / planned, generated from the hash-chained evidence register |
| [reports/WORKSTREAM_REPORTS_G0_G4.md](reports/WORKSTREAM_REPORTS_G0_G4.md) | results of every run so far (reproduction, economics, evolutionary search, RL baselines) |
| [reports/ECONOMIC_PROFITABILITY.md](reports/ECONOMIC_PROFITABILITY.md) | verdict: no economic advantage demonstrated |
| [reports/VALIDATION_REPORT.md](reports/VALIDATION_REPORT.md) | what was checked independently, and how |
| [PROTECTED_BOUNDARY.md](PROTECTED_BOUNDARY.md) | v3.1 and V1 protections, proposed Alpha X locks (owner signature needed) |
| [RESEARCH_CHARTER.md](RESEARCH_CHARTER.md), [RESEARCH_PROTOCOL.md](RESEARCH_PROTOCOL.md) | R1-R12 and GENESIS protocol v1.0 (drafts to sign) |
| [REPO_AUDIT.md](REPO_AUDIT.md), [CLAIMS_EVIDENCE.md](CLAIMS_EVIDENCE.md) | legacy audit (per file) and claim checks |
| [LITERATURE_MATRIX.md](LITERATURE_MATRIX.md) | verified sources, licences, relevance |
| [DATA_CAPABILITY_MATRIX.md](DATA_CAPABILITY_MATRIX.md), [DATA_RIGHTS.md](DATA_RIGHTS.md) | Dhan lanes, recording plan, rights |
| [GPU_BENCHMARK.md](GPU_BENCHMARK.md), [DEPENDENCY_AUDIT.md](DEPENDENCY_AUDIT.md) | compute and dependencies |

## Commands
```
cd packages/research
uv run pytest                                                       # 83 tests
uv run python -m nexus_research.reproduction.v3_numeric ...         # GX-R001
uv run python -m nexus_research.experiments.gx_e001_economics       # GX-E001
uv run python -m nexus_research.genesis.orchestrator run            # GENESIS loop (catalog -> sandbox -> review)
uv run python -m nexus_research.experiments.gx_e003_rl_baselines    # GX-E003
uv run python -m nexus_research.vault status | verify <legacy clone>
uv run python -m nexus_research.evidence verify
uv run python -m nexus_research.progress                            # re-render PROGRESS.md
python tools/alpha_x/sync_to_drive.py                               # stage code for Colab
```
Colab notebooks: `notebooks/colab/GENESIS_G0_Colab.ipynb` (GPU inventory + cross-platform reproduction) and
`GENESIS_RL_PPO_Colab.ipynb` (PPO, 5 seeds). Archive status: `GET /api/v1/archive/status` on the terminal.
