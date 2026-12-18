"""GENESIS orchestrator: a bounded research loop with hard stops.

    python -m nexus_research.genesis.orchestrator run --catalog research/protocols/genesis/catalog.json

For each hypothesis in the catalog: PROPOSED -> screening (owner budget present and unexpired, exploratory only,
not a duplicate, not failed before, information dates within the budget) -> APPROVED_FOR_SANDBOX (by the owner's
budget, never by the orchestrator itself) -> RUNNING in a child process with a scrubbed environment and a timeout ->
COMPLETED / FAILED -> automated statistical review -> REVIEWED. The orchestrator never sets CANDIDATE: a human does,
after an independent review. Every step is written to the manifest, the trial ledger and the evidence register.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from .. import evidence
from ..manifests import ComputeLimit, Dataset, ExperimentManifest, Split, State, TrialLedger
from ..paths import repo_root
from .sandbox import scrubbed_env


class BudgetError(PermissionError):
    pass


def load_budget(path: Path | None = None) -> tuple[dict, str]:
    p = path or repo_root() / "research/protocols/genesis/budget.json"
    if not p.is_file():
        raise BudgetError("no owner budget file: GENESIS does not run without research/protocols/genesis/budget.json")
    raw = p.read_bytes()
    b = json.loads(raw)
    if date.fromisoformat(b["expires"]) < datetime.now(timezone.utc).date():
        raise BudgetError(f"owner budget expired on {b['expires']}")
    return b, hashlib.sha256(raw).hexdigest()


def review(results: dict, fit_rules: dict) -> tuple[str, list[str]]:
    """Automated statistical auditor. Returns ("REJECT" | "HUMAN REVIEW", reasons). Never approves."""
    reasons = []
    hurdle = results.get("max_abs_t_expected_under_null", 3.0)
    survivors = []
    for method, res in results.get("methods", {}).items():
        for r in res.get("top", []):
            wins = [w for w in results["eval_windows"] if r[w]["p_holm"] < 0.05 and r[w]["ic"] > 0 and abs(r[w]["nw_t"]) > hurdle]
            if len(wins) == len(results["eval_windows"]):
                survivors.append(f"{method}: {r['expr']}")
    if not survivors:
        reasons.append(f"no factor positive with Holm p < 0.05 and |t| above the search-size hurdle {hurdle:.2f} in every "
                       "evaluation window")
    econ = results.get("economics_best_factor", {})
    neg = [k for k, v in econ.items() if v["lo"] <= 0]
    if neg:
        reasons.append(f"best-factor net excess return CI includes 0 or below in {len(neg)}/{len(econ)} windows")
    g, r = results.get("methods", {}).get("genetic"), results.get("methods", {}).get("random")
    if g and r and g["top"] and r["top"]:
        w0 = list(results["eval_windows"])[-1]
        gi = sum(x[w0]["ic"] for x in g["top"]) / len(g["top"])
        ri = sum(x[w0]["ic"] for x in r["top"]) / len(r["top"])
        reasons.append(f"mean last-window IC of top factors: genetic {gi:+.4f} vs random {ri:+.4f} at equal budget")
    return ("HUMAN REVIEW" if survivors and not neg else "REJECT"), reasons + [f"survivors: {survivors or 'none'}"]


def run_hypothesis(h: dict, budget: dict, budget_sha: str, out_root: Path, ledger: TrialLedger, python: str = sys.executable) -> dict:
    m = ExperimentManifest(
        id=h["id"], title=h["title"], programme=h["programme"], kind=h.get("kind", "exploratory"), hypothesis=h["hypothesis"],
        sources=h.get("sources", []), dataset=Dataset(**h["dataset"]), split=Split(**h["split"]), target=h["target"],
        horizon_sessions=h.get("horizon_sessions"), baselines=h.get("baselines", []), candidate=h.get("candidate", ""),
        seeds=h.get("seeds", [0]), compute_limit=ComputeLimit(**h.get("compute_limit", {})),
        failure_criteria=h.get("failure_criteria", ""), metrics=h.get("metrics", []))
    run_dir = out_root / h["id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    m.advance(State.SCREENED, "genesis", "catalog entry parsed")
    problems = []
    if str(h.get("status", "")).upper() == "DRAFT":
        problems.append("draft pre-registration: not signed by the owner")
    if m.kind != "exploratory":
        problems.append("only exploratory work may run automatically")
    if ledger.failed_before(m.spec_hash()):
        problems.append("identical specification failed before")
    if any(r["spec_hash"] == m.spec_hash() and r["status"] == "COMPLETED" for r in ledger.records()):
        problems.append("identical specification already completed (duplicate)")
    mk = m.dataset.market
    cap = budget["markets"].get(mk, {}).get("information_date_max")
    if not cap or m.dataset.information_date_max > cap:
        problems.append(f"information dates beyond the budget for {mk} ({m.dataset.information_date_max} > {cap})")
    if int(h.get("params", {}).get("budget", 0)) * 2 > budget["limits"]["max_trials_per_run"]:
        problems.append("trial count above the budget")
    if problems:
        m.advance(State.REJECTED, "genesis", "; ".join(problems))
        (run_dir / "manifest.json").write_text(m.model_dump_json(indent=1), encoding="utf-8")
        ledger.record(m, "REJECTED", failure_reason="; ".join(problems), family=h["programme"])
        return {"id": m.id, "state": m.state.value, "problems": problems}
    m.advance(State.APPROVED_FOR_SANDBOX, f"owner budget sha256:{budget_sha[:12]}", "within the exploratory budget")
    mpath = run_dir / "manifest.json"
    mpath.write_text(json.dumps({**json.loads(m.model_dump_json()), "params": h["params"]}, indent=1), encoding="utf-8")
    m.advance(State.RUNNING, "scheduler")
    timeout = min(int(budget["limits"]["max_wall_clock_s_per_run"]), int(m.compute_limit.wall_clock_s))
    try:
        proc = subprocess.run([python, "-m", "nexus_research.genesis.sandbox", str(mpath), str(run_dir)], cwd=run_dir,
                              env=scrubbed_env({"NEXUS_RESEARCH_ROOT": str(repo_root())}), capture_output=True, text=True,
                              timeout=timeout)
        ok, log = proc.returncode == 0, (proc.stdout + proc.stderr)[-4000:]
    except subprocess.TimeoutExpired:
        ok, log = False, f"timeout after {timeout} s"
    (run_dir / "sandbox.log").write_text(log, encoding="utf-8")
    if not ok:
        m.advance(State.FAILED, "scheduler", log[-300:])
        m.advance(State.REVIEWED, "genesis-auditor", "failed run retained")
        ledger.record(m, "FAILED", failure_reason=log[-300:], family=h["programme"])
        mpath.write_text(json.dumps({**json.loads(m.model_dump_json()), "params": h["params"]}, indent=1), encoding="utf-8")
        evidence.append("FAILURE", f"GENESIS {m.id} failed in the sandbox", "FAILED", log[-500:], artifacts=[run_dir / "sandbox.log"])
        return {"id": m.id, "state": "FAILED", "log": log[-500:]}
    m.advance(State.COMPLETED, "scheduler")
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    decision, reasons = review(results, h.get("review", {}))
    m.results = {"decision": decision, "reasons": reasons, "total_trials": results.get("total_trials")}
    m.advance(State.REVIEWED, "genesis-auditor", decision)
    mpath.write_text(json.dumps({**json.loads(m.model_dump_json()), "params": h["params"]}, indent=1), encoding="utf-8")
    ledger.record(m, "COMPLETED", metrics={"decision": decision, "total_trials": results.get("total_trials")},
                  family=h["programme"], artifacts={"run_dir": str(run_dir)})
    write_report(m, results, run_dir)
    evidence.append("EXPERIMENT", f"GENESIS {m.id}: {m.title} -> {decision}", "COMPLETED", " | ".join(reasons)[:1500],
                    artifacts=[mpath, run_dir / "results.json", run_dir / "trials.jsonl", run_dir / "REPORT.md"],
                    metrics={"total_trials": results.get("total_trials"), "decision": decision})
    return {"id": m.id, "state": m.state.value, "decision": decision, "reasons": reasons}


def write_report(m: ExperimentManifest, res: dict, run_dir: Path) -> None:
    L = [f"# {m.id}: {m.title}", "", f"*Exploratory, automated run. State: {m.state.value}. Decision of the automated "
         f"auditor: **{m.results['decision']}** (a human must review before anything becomes a candidate).*", "",
         f"**Hypothesis.** {m.hypothesis}", "", f"**Data.** {m.dataset.name}; market {m.dataset.market}; universe "
         f"{m.dataset.universe}; information dates up to {m.dataset.information_date_max}.", "",
         f"**Design.** {m.split.scheme}. Budget {res['budget_per_method']} evaluations per method; total trials "
         f"{res['total_trials']}; null hurdle for the largest |t| among that many trials ≈ {res['max_abs_t_expected_under_null']:.2f}.", "",
         "## Auditor findings", ""] + [f"* {r}" for r in m.results["reasons"]] + [""]
    for method, mr in res["methods"].items():
        L += [f"## {method} search: distinct top {len(mr['top'])} (evaluated {mr['evaluated']}, valid {mr['valid']})", ""]
        wins = list(res["eval_windows"])
        L.append("| Expression | Size | Fit IC | " + " | ".join(f"{w} IC (t, Holm p)" for w in wins) + " |")
        L.append("|---|---|---|" + "---|" * len(wins))
        for r in mr["top"]:
            L.append(f"| `{r['expr']}` | {r['size']} | {r['fit_ic']:+.4f} | " +
                     " | ".join(f"{r[w]['ic']:+.4f} ({r[w]['nw_t']:+.2f}, {r[w]['p_holm']:.2f})" for w in wins) + " |")
        L.append("")
    L += ["## Economics of each method's best factor (top-10 long-only vs equal weight, net of costs, weekly)", "",
          "| Method:window | Expression | Net ann. | EW ann. | Excess ann. [95% CI] | p | Turnover |", "|---|---|---|---|---|---|---|"]
    for k, v in res["economics_best_factor"].items():
        L.append(f"| {k} | `{v['expr']}` | {v['net_ann']:+.3f} | {v['ew_ann']:+.3f} | {v['excess_ann']:+.3f} "
                 f"[{v['lo']:+.3f}, {v['hi']:+.3f}] | {v['p']:.2f} | {v['turnover']:.2f} |")
    L += ["", "## Limitations", "", "* All evaluation windows were already seen by earlier NEXUS studies: exploratory only.",
          "* 50 large US stocks; bar-level fills with an assumed 2 bps spread; zero commission; no FX cost.",
          f"* Runtime {res.get('runtime_s')} s. Reproduce: `python -m nexus_research.genesis.orchestrator run` with the same catalog "
          "(deterministic seeds)."]
    (run_dir / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(prog="nexus_research.genesis.orchestrator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--catalog", default=str(repo_root() / "research/protocols/genesis/catalog.json"))
    r.add_argument("--out", default=str(repo_root() / "research/reports/genesis"))
    ns = ap.parse_args()
    budget, sha = load_budget()
    cat = json.loads(Path(ns.catalog).read_text(encoding="utf-8"))
    led = TrialLedger()
    for h in cat["hypotheses"][: budget["limits"]["max_runs_per_day"]]:
        res = run_hypothesis(h, budget, sha, Path(ns.out), led)
        print(json.dumps(res, indent=1)[:2000])


if __name__ == "__main__":
    main()
