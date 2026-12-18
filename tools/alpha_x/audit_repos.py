"""Read-only audit of the legacy NEXUS Alpha repositories at pinned commits (Alpha X phase G0).

    python tools/alpha_x/audit_repos.py --repo C:/Users/harsh/alpha-x-legacy/nexus-alpha \
        --repo C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai \
        --out research/legacy/audit

Never executes repository code: only git plumbing and file reads. Outputs (per repo and combined):
  files.csv       one row per tracked file: hash, size, kind, area, responsibility, LOC, top-level defs,
                  imports, tests referencing it, decision, destination, migration test
  secrets.csv     masked findings of credential-shaped strings in the CURRENT tree and in ALL history
  duplicates.csv  function names defined in more than one file (parity candidates)
  summary.json    counts per decision / kind / area, dependency pins, licence files, commit metadata
"""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

# --------------------------------------------------------------------------- decision rules
# (path regex, area, responsibility, decision, destination, migration test). First match wins.
# Decisions: PRESERVE-PROTECTED (never modify, never execute; hash-pinned), PRESERVE-EVIDENCE (immutable
# results/records), PRESERVE-DOC (scientific record), REUSE-VIA-PARITY (adopt after behaviour parity tests),
# REFACTOR (extract into the research package with tests), LEGACY-ADAPTER (call through an adapter in the
# legacy env), REFERENCE (read for design; do not port), RETIRE (superseded or failed; keep in history).
RULES_V1 = [
    (r"^shadow/", "forward-test", "V1 nightly forward shadow-test chains and forecasts", "PRESERVE-PROTECTED",
     "stays in nexus-alpha; SHA-256 pinned in research/protocols/protected_boundary.json", "hash unchanged"),
    (r"^registry/frozen_models/", "frozen-models", "frozen model records (v1.1, v1.2, v2, v3_fund, v3_alpha, market_e19)",
     "PRESERVE-PROTECTED", "stays; hash-pinned", "hash unchanged"),
    (r"^(src/nexus_alpha/sealed/|scripts/sealed/)", "sealed-scorer", "sealed 2023-26 evaluation (owner-run only)",
     "PRESERVE-PROTECTED", "stays; never executed by GENESIS", "scorer hash unchanged"),
    (r"^scripts/shadow/", "forward-ops", "nightly forward-test operations (owner-operated)", "PRESERVE-PROTECTED",
     "stays; not migrated", "none (owner process)"),
    (r"^experiments/", "evidence", "experiment run records (E01-E31)", "PRESERVE-EVIDENCE",
     "imported read-only into GENESIS trial ledger as legacy trials", "record hash + count"),
    (r"^(reports|model_registry|data_manifests)/", "evidence", "results, model and data manifests", "PRESERVE-EVIDENCE",
     "claim-to-evidence matrix source", "hash"),
    (r"^docs/", "docs", "scientific record, decisions, audits, protocols", "PRESERVE-DOC", "cited, not copied", "n/a"),
    (r"^notebooks/", "notebooks", "end-to-end reproduction notebooks", "PRESERVE-EVIDENCE",
     "rerun in Colab for reproduction only", "notebook repro report"),
    (r"^src/nexus_alpha/evaluation/", "evaluation", "metrics, bootstrap, multiple testing", "REUSE-VIA-PARITY",
     "nexus_research.evaluators (independent implementation cross-checked)", "same inputs -> same statistics"),
    (r"^src/nexus_alpha/calibration/", "calibration", "temperature / label-shift calibration", "REFACTOR",
     "nexus_research.models.calibration", "fit on fixture -> identical parameters"),
    (r"^src/nexus_alpha/indicators/", "features-numeric", "technical indicators, Qlib Alpha158 port", "REUSE-VIA-PARITY",
     "nexus_research.features.numeric", "feature values equal on fixture bars"),
    (r"^src/nexus_alpha/fundamentals/", "features-fundamental", "SEC XBRL point-in-time fundamentals", "REUSE-VIA-PARITY",
     "nexus_research.features.fundamentals_us", "panel rebuild bit-identical (legacy audit 7/7)"),
    (r"^src/nexus_alpha/data/", "data", "US bar/news loaders, calendars, splits", "REFACTOR",
     "nexus_research.data.legacy_us", "row counts + hashes of loaded panels"),
    (r"^src/nexus_alpha/cv/", "features-cv", "chart rendering and CNN/ViT backbones", "REUSE-VIA-PARITY",
     "nexus_research.features.cv", "rendered image hash + embedding cosine >= 0.9999"),
    (r"^src/nexus_alpha/nlp/", "features-nlp", "FinBERT / ChronoBERT text features, SEC impact block", "REUSE-VIA-PARITY",
     "nexus_research.features.nlp", "embedding parity on fixture texts"),
    (r"^src/nexus_alpha/multimodal/", "fusion", "multimodal dataset and fusion networks", "REFACTOR",
     "nexus_research.models.fusion", "out-of-fold predictions equal on fixture"),
    (r"^src/nexus_alpha/inference/", "inference", "frozen bundle inference pipeline", "LEGACY-ADAPTER",
     "nexus_research.legacy.adapters (runs in legacy env)", "stored predictions reproduced (legacy: 0.0006)"),
    (r"^src/nexus_alpha/training/", "training", "training loops", "REFACTOR", "nexus_research.models", "fixture fit"),
    (r"^src/nexus_alpha/macro/", "features-macro", "FRED / macro features", "REFACTOR",
     "nexus_research.features.macro (with ALFRED vintages)", "vintage as-of test"),
    (r"^src/nexus_alpha/(rules|trading)/", "risk-rules", "trade rules, skill evidence, sizing, plans", "REFERENCE",
     "design input for packages/risk and governance", "n/a"),
    (r"^src/nexus_alpha/rag/", "rag", "book/rule retrieval", "RETIRE",
     "rule lookup kept as reference; no forecasting role (tested)", "n/a"),
    (r"^src/nexus_alpha/llm/", "llm", "LLM committee (TradingAgents)", "REFERENCE", "no execution role", "n/a"),
    (r"^src/nexus_alpha/kronos/", "kronos", "vendored Kronos (MIT) zero-shot forecaster", "RETIRE",
     "E24 failed the necessary condition; keep licence notice", "n/a"),
    (r"^src/nexus_alpha/explainability/", "explainability", "explanations", "REFERENCE", "n/a", "n/a"),
    (r"^src/nexus_alpha/resources/", "resources", "bundled CSV resources", "REVIEW-RIGHTS", "check source licence", "n/a"),
    (r"^src/nexus_alpha/[^/]+\.py$", "core", "core package modules", "REFACTOR", "nexus_research (per module)", "unit tests"),
    (r"^src/", "packaging", "package metadata", "RETIRE", "n/a", "n/a"),
    (r"^app/", "ui", "Streamlit dashboard", "RETIRE", "NEXUS Terminal replaces the UI; reference only", "n/a"),
    (r"^tests/", "tests", "legacy regression tests", "LEGACY-ADAPTER", "run in the legacy env as a parity gate", "pytest pass"),
    (r"^scripts/verify/", "verification", "read-only audit harness (run_all)", "LEGACY-ADAPTER",
     "legacy parity gate", "run_all pass"),
    (r"^scripts/experiments/", "experiments-code", "experiment scripts E01-E31", "REFERENCE",
     "provenance; reproduce selected", "reproduction report"),
    (r"^scripts/colab/", "colab", "Colab staging and notebook builders", "REFERENCE", "pattern for Colab jobs", "n/a"),
    (r"^scripts/", "scripts", "data, audit, report scripts", "REFERENCE", "review per script", "n/a"),
    (r"^configs/", "configs", "experiment configs", "REFERENCE", "n/a", "n/a"),
    (r"^(pyproject\.toml|requirements.*|.*\.lock)$", "deps", "dependency pins", "REFERENCE", "dependency audit", "n/a"),
    (r".*", "root", "root files", "PRESERVE-DOC", "n/a", "n/a"),
]
RULES_V3 = [
    (r"^notebook/notebook_src/", "v3-pipeline", "v3 pipeline source (built into the notebook)", "PRESERVE-EVIDENCE",
     "extract tested functions via parity into nexus_research", "section outputs equal on fixture"),
    (r"^notebook/history/", "v3-history", "executed notebook history", "PRESERVE-EVIDENCE", "n/a", "n/a"),
    (r"^notebook/", "v3-notebook", "final notebook and build tools", "PRESERVE-EVIDENCE",
     "rerun on Colab for reproduction", "repro check vs frozen artifacts"),
    (r"^results/", "evidence", "result tables and figures (v3.0 final)", "PRESERVE-EVIDENCE",
     "claim-to-evidence matrix source", "hash"),
    (r"^(reports|deliverables)/", "docs", "reports, paper, presentation", "PRESERVE-DOC", "cited", "n/a"),
    (r"^dashboard/", "ui", "Streamlit dashboard + inference engine", "RETIRE",
     "Terminal replaces UI; engine is a reference for inference parity", "n/a"),
    (r"^lite/", "ui", "lite Streamlit app", "RETIRE", "n/a", "n/a"),
    (r"^docs/", "docs", "brief, design, run guide, study guide", "PRESERVE-DOC", "cited", "n/a"),
    (r".*", "root", "root files", "PRESERVE-DOC", "n/a", "n/a"),
]

SECRET_PATTERNS = {
    "jwt": r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    "github_token": r"gh[pousr]_[A-Za-z0-9]{30,}",
    "hf_token": r"hf_[A-Za-z0-9]{30,}",
    "openai_anthropic": r"sk-(ant-)?[A-Za-z0-9_-]{24,}",
    "google_api_key": r"AIza[0-9A-Za-z_-]{35}",
    "aws_key": r"AKIA[0-9A-Z]{16}",
    "private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "telegram_bot": r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",
    "assignment": r"(?i)(api[_-]?key|secret|access[_-]?token|password|passwd)\s*[:=]\s*['\"][A-Za-z0-9/+_\-]{16,}['\"]",
}
TEXT_EXT = {"py", "pct", "md", "txt", "json", "csv", "yaml", "yml", "toml", "cmd", "ps1", "sh", "ipynb", "tex", "mjs",
            "js", "html", "cfg", "ini", "example", "lock", "gitignore", "gitattributes", "log"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def kind_of(path: str) -> str:
    p = path.lower()
    ext = p.rsplit(".", 1)[-1] if "." in p.rsplit("/", 1)[-1] else ""
    if ext == "py" and (p.startswith("tests/") or "/test_" in p or p.startswith("test_")):
        return "test"
    if ext in ("py", "pct", "mjs", "js", "ps1", "cmd", "sh"):
        return "code"
    if ext == "ipynb":
        return "notebook"
    if ext in ("md", "tex", "pdf", "pptx", "html", "txt"):
        return "doc"
    if ext in ("png", "jpg", "jpeg", "svg", "gif"):
        return "figure"
    if ext in ("csv", "parquet", "log"):
        return "data-or-result"
    if ext in ("json",):
        return "record"
    if ext in ("toml", "yaml", "yml", "lock", "cfg", "ini", "example", "gitignore", "gitattributes"):
        return "config"
    return "other"


def py_structure(src: str) -> tuple[list[str], set[str], int]:
    """Top-level defs/classes, imported top-level modules, logical LOC (non-blank, non-comment)."""
    loc = sum(1 for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("#"))
    clean = "\n".join(("pass  # " + ln) if ln.lstrip().startswith(("!", "%")) else ln for ln in src.splitlines())
    defs, imps = [], set()
    try:
        tree = ast.parse(clean)
    except SyntaxError:
        defs = re.findall(r"^(?:def|class)\s+([A-Za-z_]\w*)", src, re.M)
        imps = set(re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", src, re.M))
        return defs, {i.split(".")[0] for i in imps}, loc
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs.append(node.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imps.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imps.add(node.module.split(".")[0])
    return defs, imps, loc


def mask(s: str) -> str:
    return s[:4] + "***" + s[-2:] if len(s) > 8 else "***"


def audit(repo: Path, label: str, rules: list, out: Path) -> dict:
    head = git(repo, "rev-parse", "HEAD").strip()
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    remote = git(repo, "config", "--get", "remote.origin.url").strip()
    commits = int(git(repo, "rev-list", "--count", "HEAD"))
    tags = [t for t in git(repo, "tag").splitlines() if t]
    files = []
    for line in git(repo, "ls-tree", "-r", "-l", "HEAD").splitlines():
        meta, path = line.split("\t", 1)
        size = int(meta.split()[3]) if meta.split()[3].isdigit() else 0
        files.append((path, size))
    tests_text = {p: (repo / p).read_text(encoding="utf-8", errors="replace")
                  for p, _ in files if kind_of(p) == "test" and p.endswith(".py")}
    rows, defs_index = [], defaultdict(list)
    ext_imports, int_prefix = Counter(), "nexus_alpha"
    for path, size in files:
        data = (repo / path).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        area = resp = decision = dest = mtest = ""
        for rx, a, r, d, de, mt in rules:
            if re.search(rx, path):
                area, resp, decision, dest, mtest = a, r, d, de, mt
                break
        defs, imps, loc = [], set(), 0
        if path.endswith((".py", ".pct")):
            defs, imps, loc = py_structure(data.decode("utf-8", errors="replace"))
            for d in defs:
                defs_index[d].append(f"{label}:{path}")
            for i in imps:
                if i != int_prefix:
                    ext_imports[i] += 1
        tested_by = []
        if path.startswith("src/nexus_alpha/") and path.endswith(".py"):
            mod = path[len("src/"):-3].replace("/", ".").removesuffix(".__init__")
            tested_by = sorted(t for t, txt in tests_text.items() if mod in txt)
        rows.append({
            "repo": label, "path": path, "commit": head[:12], "bytes": size, "sha256": sha, "kind": kind_of(path),
            "area": area, "responsibility": resp, "loc": loc, "top_level_defs": " ".join(defs[:12]) + (" ..." if len(defs) > 12 else ""),
            "n_defs": len(defs), "external_imports": " ".join(sorted(i for i in imps if i != int_prefix)),
            "tested_by": " ".join(Path(t).name for t in tested_by[:6]) + (" ..." if len(tested_by) > 6 else ""),
            "n_tests_referencing": len(tested_by), "decision": decision, "destination": dest, "migration_test": mtest,
        })
    # secrets: current tree and full history
    findings = []
    for path, _ in files:
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        if ext not in TEXT_EXT:
            continue
        txt = (repo / path).read_text(encoding="utf-8", errors="replace")
        for name, rx in SECRET_PATTERNS.items():
            for m in re.finditer(rx, txt):
                findings.append({"repo": label, "scope": "HEAD", "commit": head[:12], "path": path,
                                 "line": txt.count("\n", 0, m.start()) + 1, "pattern": name, "masked": mask(m.group(0))})
    revs = git(repo, "rev-list", "--all").split()
    for name, rx in SECRET_PATTERNS.items():
        if name == "assignment":
            continue          # too noisy across history; HEAD scan covers it
        res = subprocess.run(["git", "-C", str(repo), "grep", "-I", "-n", "-o", "-P", rx, *revs],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        seen = set()
        for ln in res.stdout.splitlines():
            parts = ln.split(":", 3)
            if len(parts) < 4:
                continue
            rev, path, lno, val = parts
            key = (path, val)
            if key in seen:
                continue
            seen.add(key)
            findings.append({"repo": label, "scope": "history", "commit": rev[:12], "path": path, "line": lno,
                             "pattern": name, "masked": mask(val)})
    licence_files = [p for p, _ in files if re.search(r"(?i)(^|/)(licen[cs]e|copying|notice|third_party_notices)", p)]
    deps = {}
    for p, _ in files:
        if re.fullmatch(r"(requirements[^/]*\.txt|pyproject\.toml|requirements\.lock|.*/requirements\.txt)", p):
            deps[p] = (repo / p).read_text(encoding="utf-8", errors="replace")
    summary = {
        "repo": label, "remote": remote, "branch": branch, "head": head, "commits": commits, "tags": tags,
        "first_commit": git(repo, "log", "--reverse", "--format=%aI").splitlines()[0],
        "last_commit": git(repo, "log", "-1", "--format=%aI %s").strip(),
        "tracked_files": len(rows), "tracked_bytes": sum(r["bytes"] for r in rows),
        "by_decision": dict(Counter(r["decision"] for r in rows)), "by_kind": dict(Counter(r["kind"] for r in rows)),
        "by_area": dict(Counter(r["area"] for r in rows)),
        "code_loc": sum(r["loc"] for r in rows if r["kind"] in ("code", "test")),
        "test_files": sum(1 for r in rows if r["kind"] == "test"),
        "licence_files": licence_files, "top_external_imports": ext_imports.most_common(40),
        "secret_findings": {"HEAD": sum(1 for f in findings if f["scope"] == "HEAD"),
                            "history": sum(1 for f in findings if f["scope"] == "history")},
        "dependency_files": {k: v.splitlines()[:200] for k, v in deps.items()},
    }
    out.mkdir(parents=True, exist_ok=True)
    with open(out / f"{label}_files.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(out / f"{label}_secrets.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["repo", "scope", "commit", "path", "line", "pattern", "masked"])
        w.writeheader()
        w.writerows(findings)
    (out / f"{label}_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return {"summary": summary, "defs": defs_index}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", action="append", required=True)
    ap.add_argument("--out", default="research/legacy/audit")
    a = ap.parse_args()
    out = Path(a.out)
    all_defs = defaultdict(list)
    for r in a.repo:
        p = Path(r)
        label = "nexus-alpha" if p.name == "nexus-alpha" else "nexus-alpha-v3-uow"
        res = audit(p, label, RULES_V1 if label == "nexus-alpha" else RULES_V3, out)
        for k, v in res["defs"].items():
            all_defs[k].extend(v)
        s = res["summary"]
        print(f"{label}: head {s['head'][:12]}  files {s['tracked_files']}  code LOC {s['code_loc']}  tests {s['test_files']}  "
              f"secrets HEAD {s['secret_findings']['HEAD']} history {s['secret_findings']['history']}")
        print("  decisions:", s["by_decision"])
    skip = {"main", "__init__", "run", "load", "save", "_main", "parse_args", "setup"}
    dups = sorted((k, v) for k, v in all_defs.items() if len(set(v)) > 1 and k not in skip and not k.startswith("test_"))
    with open(out / "duplicates.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "n_files", "locations"])
        for k, v in dups:
            w.writerow([k, len(set(v)), " | ".join(sorted(set(v)))])
    print(f"duplicate top-level names across files: {len(dups)}")


if __name__ == "__main__":
    main()
