"""Build research/protocols/protected_boundary.json: every protected study, window, file and scorer that
GENESIS research must never use for search, tuning or model selection.

    python tools/alpha_x/build_boundary.py

Inputs: the G0 audit (research/legacy/audit/nexus-alpha_files.csv) for V1 file hashes, the v3 dataset table for
the v3.1 universe, and the v3.1 protocol file on Drive (hash verified here).
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
V3 = Path("C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai")
V31 = Path("G:/My Drive/antigravity_workspace/nexus_alpha_v3/artifacts_full_research/results/v31_protocol.md")
V31_SHA = "601eff4e1b8c33ac9f18addad9481daa13b0cf23ca98436e624b3802bfbf5840"


def main() -> None:
    v31_sha = hashlib.sha256(V31.read_bytes()).hexdigest()
    if v31_sha != V31_SHA:
        raise SystemExit(f"v3.1 protocol hash changed: {v31_sha}")
    universe = [r["ticker"] for r in csv.DictReader(open(V3 / "results/tables/dataset_stocks.csv", encoding="utf-8"))]
    v1 = [r for r in csv.DictReader(open(ROOT / "research/legacy/audit/nexus-alpha_files.csv", encoding="utf-8"))
          if r["decision"] == "PRESERVE-PROTECTED"]
    by_area: dict[str, dict] = {}
    for r in v1:
        mode = ("immutable" if "/forecasts/" in r["path"] or r["area"] in ("frozen-models", "sealed-scorer", "forward-ops")
                else "append-only" if r["path"].endswith("chain.csv") else "owner-process-mutable")
        by_area.setdefault(r["area"], {})[r["path"]] = {"sha256": r["sha256"], "bytes": int(r["bytes"]), "mode": mode}
    locks = [
        {"id": "V31-FWD", "study": "NEXUS Alpha v3.1 (university v3 follow-up)", "kind": "forward-window", "status": "ACTIVE",
         "lanes": ["bars", "recorded"],
         "market": "US", "universe": {"tickers": universe, "rule": "plus S&P 500 members (protocol 'Universe' section): "
                                      "GENESIS treats EVERY US equity as in scope"},
         "information_dates": {"start": "2026-12-01", "end": None, "end_note": "at least 2027-08-31; open until the owner closes v3.1"},
         "rule": "No GENESIS search, tuning, selection or report may use any US price, label or outcome with information date "
                 ">= 2026-12-01 (information date = max(decision date, label end date)). Operational terminal display is "
                 "allowed; it is an exposure risk to document, not a research input.",
         "source": {"path": str(V31), "sha256": v31_sha, "registered_utc": "2026-11-22T12:29:26Z"}},
        {"id": "V1-FWD", "study": "NEXUS Alpha V1 forward shadow test", "kind": "files+outcomes", "status": "ACTIVE",
         "market": "US", "repo": "harshatangirala/nexus-alpha", "commit": "03d4a3e452cc24f73ef2847f2e73dcbd6711f724",
         "rule": "Forward forecasts, chains and scores are never read for tuning or selection, never modified, never "
                 "re-run by GENESIS. Hash verification only.", "files": {**by_area.get("forward-test", {}), **by_area.get("forward-ops", {})}},
        {"id": "V1-FROZEN", "study": "NEXUS Alpha V1 frozen model records", "kind": "files", "status": "ACTIVE", "market": "US",
         "rule": "Never re-frozen, edited or retrained under the same name.", "files": by_area.get("frozen-models", {})},
        {"id": "V1-SEALED", "study": "NEXUS Alpha V1 sealed 2023-2026 evaluation", "kind": "scorer", "status": "ACTIVE", "market": "US",
         "rule": "Owner-run only: GENESIS never executes the scorer, never writes its config, never sets NEXUS_HOLDOUT_* "
                 "variables. The period itself is not virgin (V1 LIMITATIONS 17).", "files": by_area.get("sealed-scorer", {})},
        {"id": "V2P-SEALED", "study": "NEXUS Alpha V2-project (MAAI, superseded by v3)", "kind": "historical-window", "status": "INFO",
         "market": "US", "information_dates": {"start": "2023-01-03", "end": "2026-10-02"},
         "rule": "Registered and never opened, but the US market period is already exposed by V1/TriFrame and v3. Not enforced "
                 "unless the owner revives the V2-project.", "source": {"repo": "C:/Users/harsh/nexus-alpha-v2", "commit": "d241c41"}},
        {"id": "AX-IN-HIST", "study": "Alpha X / GENESIS", "kind": "historical-window", "status": "PROPOSED", "lanes": ["bars"],
         "market": "IN", "universe": {"rule": "all NSE/BSE equities and indices"},
         "information_dates": {"start": "2025-01-01", "end": "2026-11-30"},
         "rule": "Locked before any India research. Development uses information dates <= 2024-12-31. Opened once, after the "
                 "G5 design freeze, by the owner. Enforced from today even while PROPOSED.",
         "exposure": "Owner and AI assistants know the broad 2025-26 Indian market path from news; automated search cannot "
                     "read the vault."},
        {"id": "AX-IN-FWD", "study": "Alpha X / GENESIS", "kind": "forward-window", "status": "PROPOSED", "lanes": ["bars"], "market": "IN",
         "universe": {"rule": "all NSE/BSE equities and indices"}, "information_dates": {"start": "2026-12-01", "end": None},
         "rule": "Daily/intraday bar labels from 2026-12-01 are forward evidence for the frozen candidates (G5). Recorder-only "
                 "lanes (depth, option-chain snapshots, news, auction) follow AX-REC instead."},
        {"id": "AX-REC", "study": "Alpha X / GENESIS", "kind": "recorded-lanes", "status": "PROPOSED", "lanes": ["recorded"], "market": "IN+US",
         "information_dates": {"start": "2027-03-01", "end": None},
         "rule": "Recorder-only lanes have no history: recordings before 2027-03-01 are development, recordings from 2027-03-01 "
                 "are locked until the owner opens them. Adjust the split date before the first LOB study is registered."},
    ]
    out = {"schema": "nexus.protected_boundary/1", "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "note": "Built by tools/alpha_x/build_boundary.py. PROPOSED locks are enforced as if ACTIVE until the owner signs or "
                   "changes them. Enforcement is procedural on a single-user PC (see docs/alpha-x/PROTECTED_BOUNDARY.md).",
           "locks": locks}
    p = ROOT / "research/protocols/protected_boundary.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {p} with {len(locks)} locks; V1 protected files: {sum(len(l.get('files', {})) for l in locks)}")


if __name__ == "__main__":
    main()
