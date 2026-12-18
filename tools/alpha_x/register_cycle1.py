"""Evidence entries for the first research cycle (GX-E001, GX-E003, notebooks, reports). GX-E002 was recorded by
the orchestrator itself."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/research/src"))
from nexus_research import evidence  # noqa: E402

titles = {e["title"] for e in evidence.read()}
E = evidence.append


def once(title, *a, **k):
    if title not in titles:
        E(a[0], title, *a[1:], **k)


once("GX-E001: v3 numeric signals vs equal weight after costs (US, exploratory) - NEGATIVE", "EXPERIMENT", "COMPLETED",
     "10 variants; no Holm p < 0.05 (min 0.12); max DSR 0.37; PBO 0.77 (2022-23) and 0.85 (2024-26); winner flips "
     "between periods; tech_gbm rank IC +0.005 / -0.012.",
     artifacts=["research/reports/G2/GX-E001_economics/results.json",
                "packages/research/src/nexus_research/experiments/gx_e001_economics.py"])
once("GX-E003: deterministic portfolio baselines in the RL simulator (US)", "EXPERIMENT", "COMPLETED",
     "Equal weight Sharpe 1.20 / 0.14 / 1.50 (train / 2022-23 / 2024-26); momentum top-5 loses its edge at 3x costs.",
     artifacts=["research/reports/G4/GX-E003_rl_baselines/results.json", "packages/research/src/nexus_research/rl.py",
                "packages/research/tests/test_rl.py"])
once("GENESIS orchestrator, sandbox, typed factor DSL and search (bounded autonomous loop)", "SOFTWARE", "COMPLETED",
     "Owner budget gate, exploratory-only, duplicate/failed-before screening, scrubbed-env child process with timeout, "
     "automated auditor that can only REJECT or ask for HUMAN REVIEW; first run GX-E002.",
     artifacts=["packages/research/src/nexus_research/genesis/orchestrator.py",
                "packages/research/src/nexus_research/genesis/dsl.py", "packages/research/tests/test_genesis.py",
                "research/protocols/genesis/budget.json", "research/protocols/genesis/catalog.json"])
once("Bar-level portfolio simulator with next-open fills, fees, spread, impact, participation cap", "SOFTWARE", "COMPLETED",
     "Validated against hand values; costs and stress monotone; refuses missing prices and leverage.",
     artifacts=["packages/research/src/nexus_research/backtest.py", "packages/research/tests/test_backtest.py"])
once("GX-E004: PPO (5 seeds) vs deterministic baselines - Colab notebook ready", "EXPERIMENT", "PLANNED",
     "Pre-declared: fixed hyper-parameters, fitted on 2016-20 only; reject unless the mean beats equal weight in both "
     "later windows at 3x costs.", artifacts=["notebooks/colab/GENESIS_RL_PPO_Colab.ipynb"])
once("Workstream, economic profitability and validation reports (cycle 1)", "NOTE", "COMPLETED",
     "No economic advantage demonstrated; all results exploratory.",
     artifacts=["docs/alpha-x/reports/WORKSTREAM_REPORTS_G0_G4.md", "docs/alpha-x/reports/ECONOMIC_PROFITABILITY.md",
                "docs/alpha-x/reports/VALIDATION_REPORT.md"])
once("Multimodal (CV/NLP) GPU re-runs, India history download, LOB/derivatives studies", "NOTE", "PLANNED",
     "Waiting for: Colab GPU inventory; a valid Dhan token (India history, recording); owner signature on the India locks.")
print(len(evidence.read()), "entries;", evidence.verify() or "chain OK")
