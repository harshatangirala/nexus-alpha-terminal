"""Record the G0 evidence (run once; the register is append-only). Also writes manifest GX-R001 and its trial."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/research/src"))
from nexus_research import evidence  # noqa: E402
from nexus_research.manifests import (ComputeLimit, Dataset, ExperimentManifest, Review, Split, State,  # noqa: E402
                                      TrialLedger)

if evidence.read():
    raise SystemExit("register already has entries; add new ones individually")

E = evidence.append
E("AUDIT", "Authenticated read-only audit of nexus-alpha @03d4a3e and nexus-alpha-v3-uow @37ff094", "COMPLETED",
  "939 files hashed; per-file decisions; 0 secret findings in HEAD and full history; no LICENSE in either repo; "
  "V1 forward test stalled since 2026-11-27 (owner action); v3 has no executable tests.",
  artifacts=["docs/alpha-x/REPO_AUDIT.md", "research/legacy/audit/nexus-alpha_files.csv",
             "research/legacy/audit/nexus-alpha-v3-uow_files.csv", "research/legacy/audit/duplicates.csv",
             "tools/alpha_x/audit_repos.py"])
E("AUDIT", "Claim-to-evidence matrix for every v3 number in the Alpha X and GENESIS specs", "COMPLETED",
  "18 claims: 13 MATCH, 5 QUALIFIED (wording: C06, C08, C09, C15 mapping to H8c, C17 drawdown ranges), 0 mismatches.",
  artifacts=["docs/alpha-x/CLAIMS_EVIDENCE.md", "research/legacy/claims_evidence.json", "tools/alpha_x/verify_claims.py"])
E("PROTOCOL", "Protected boundary registered and enforced in code", "COMPLETED",
  "v3.1 protocol hash verified (601eff4e...); locks V31-FWD, V1-FWD/FROZEN/SEALED active; AX-IN-HIST, AX-IN-FWD, "
  "AX-REC proposed and enforced pending owner signature; 109 V1 files hash-pinned and verified against the clone.",
  artifacts=["research/protocols/protected_boundary.json", "docs/alpha-x/PROTECTED_BOUNDARY.md",
             "packages/research/src/nexus_research/vault.py", "packages/research/tests/test_vault.py"])
E("REPRODUCTION", "G0-R1: v3 numbers-only baselines reproduced by independent code", "COMPLETED",
  "prior, baseline_simple, tech_gbm x 12 tasks x (validation, test): 72/72 within 0.005; max |diff| 0 / 6e-7 / 2e-16. "
  "Panel 64,550 rows identical to v3. CPU, 8.9 s.",
  artifacts=["research/reports/G0/GX-R001_v3_numeric_baselines/summary.json",
             "research/reports/G0/GX-R001_v3_numeric_baselines/comparison.csv",
             "packages/research/src/nexus_research/reproduction/v3_numeric.py"],
  metrics={"reproduced": 72, "max_abs_diff": 5.74e-07})
E("HARDWARE", "Laptop inventory and CPU benchmarks", "COMPLETED",
  "Ryzen 5 5500U, 16.5 GB RAM, no NVIDIA GPU, 19.6 GB free; 355 GFLOPS fp32; LightGBM 400k x 40 x 200 trees in 5.8 s.",
  artifacts=["research/reports/G0/hardware/laptop.json", "docs/alpha-x/GPU_BENCHMARK.md"])
E("HARDWARE", "Colab Pro+ GPU inventory and cross-platform reproduction", "PLANNED",
  "Notebook ready (Downloads/GENESIS_G0_Colab.ipynb, Drive nexus_alpha_x/notebooks); waiting for the owner's run.",
  artifacts=["notebooks/colab/GENESIS_G0_Colab.ipynb"])
E("LITERATURE", "Primary-source literature and tooling matrix", "COMPLETED",
  "32 repositories (licence, pinned commit, release) and 20 arXiv papers (title, authors, abstract) fetched; "
  "AlphaGen and DeepLOB code have no licence (reference only).",
  artifacts=["research/literature/sources.json", "docs/alpha-x/LITERATURE_MATRIX.md"])
E("PROTOCOL", "Research charter, GENESIS protocol v1.0, data rights, capability matrix, dependency audit (drafts)", "COMPLETED",
  "Drafts await owner signature: charter R1-R12 and protocol v1.0.",
  artifacts=["docs/alpha-x/RESEARCH_CHARTER.md", "docs/alpha-x/RESEARCH_PROTOCOL.md", "docs/alpha-x/DATA_RIGHTS.md",
             "docs/alpha-x/DATA_CAPABILITY_MATRIX.md", "docs/alpha-x/DEPENDENCY_AUDIT.md"])
E("SOFTWARE", "Research package: evaluators, costs, PIT store, replay, governance (39 tests pass)", "COMPLETED",
  "Purged walk-forward/CPCV, Holm/BH, block bootstrap, TOST, PSR/DSR/PBO, Newey-West; dated cost schedules "
  "IN-2026-12-03 and US-2026-12-03; bitemporal store passes the future-mutation test.",
  artifacts=["packages/research/pyproject.toml", "packages/research/uv.lock"])
E("DATA", "Market archive (canonical recorder) in NEXUS Terminal", "COMPLETED",
  "Envelope + zstd Parquet + hash manifest; quality flags; 1 s book sampling; disk guard with gap markers; "
  "reconnect and token-rotation gap markers; record->replay hash equality checked across packages.",
  artifacts=["services/api/nexus/archive.py", "services/api/tests/test_archive.py"])
E("BLOCKER", "Live recording and Dhan re-verification blocked: access token invalidated 2026-12-03 13:52 IST", "BLOCKED",
  "The first automatic RenewToken call invalidated the old token and its reply was not parsed (bug fixed and tested). "
  "Owner must paste a new token in the terminal (top bar, Dhan). Recording starts automatically afterwards.")
E("FAILURE", "Incident: automatic token renewal lost the renewed token", "FAILED",
  "Root cause: parser expected 'accessToken' at top level only. Fix: accept any valid JWT in body or headers; "
  "DH-906 'Invalid Token' classified as auth error; tests replay the failure.",
  artifacts=["services/api/nexus/tokens.py", "services/api/tests/test_tokens.py"])

m = ExperimentManifest(
    id="GX-R001", title="Reproduction of the v3 numbers-only baselines", programme="reproduction", kind="reproduction",
    hypothesis="The published v3 baseline scores follow from the stated data, labels, purge and models.",
    sources=["https://github.com/harshatangirala/nexus-alpha-v3-university-of-wollongong-in-dubai@37ff094"],
    dataset=Dataset(name="nav3_bars_66.zip + spy_extension.parquet", pit_definition="decision at session close; labels t+1..t+h",
                    market="US", universe="50 v3 stocks", information_date_max="2026-10-06"),
    split=Split(scheme="v3 blocks: train 2016-10..2020, inner 2021, val 2022-23, test 2024-01..2026-08", purge_sessions=40),
    target="dir/vol/dd x 5/10/20/40", baselines=["prior", "baseline_simple", "tech_gbm"], candidate="independent re-implementation",
    seeds=[0], code_commit="(this branch)", compute_limit=ComputeLimit(cpu_hours=0.1),
    failure_criteria="any |ours - v3| > 0.005 is not reproduced; > 0.02 is a failed reproduction",
    metrics=["macro_f1", "r2", "auc"])
for s, actor in ((State.SCREENED, "genesis"), (State.APPROVED_FOR_SANDBOX, "owner-delegated (G0 instruction)"),
                 (State.RUNNING, "scheduler"), (State.COMPLETED, "scheduler"), (State.REVIEWED, "claude (auditor)")):
    m.advance(s, actor)
m.results = json.loads((ROOT / "research/reports/G0/GX-R001_v3_numeric_baselines/summary.json").read_text())["verdicts"]
(ROOT / "research/manifests").mkdir(parents=True, exist_ok=True)
(ROOT / "research/manifests/GX-R001.json").write_text(m.model_dump_json(indent=1), encoding="utf-8")
TrialLedger().record(m, "COMPLETED", seed=0, metrics=m.results, family="reproduction")
print(f"{len(evidence.read())} entries; verify: {evidence.verify() or 'OK'}")
