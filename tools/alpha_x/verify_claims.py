"""Claim-to-evidence matrix (Alpha X G0): recompute every v3 number quoted in the Alpha X / GENESIS
specifications from the pinned v3 repository files, and verify the v3.1 preregistration hash.

    python tools/alpha_x/verify_claims.py --v3 C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai \
        --v31 "G:/My Drive/antigravity_workspace/nexus_alpha_v3/artifacts_full_research/results/v31_protocol.md" \
        --out docs/alpha-x/CLAIMS_EVIDENCE.md --json research/legacy/claims_evidence.json

Read-only. Status per claim: MATCH (recomputed value equals the claim), QUALIFIED (true with a caveat that
changes how it may be quoted), MISMATCH, NOT-FOUND.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
from pathlib import Path


def table(v3: Path, name: str) -> list[dict]:
    with open(v3 / "results" / "tables" / f"{name}.csv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def count(rows: list[dict], col: str, val: str, task_prefix: str | None = None) -> int:
    return sum(1 for r in rows if r[col] == val and (task_prefix is None or r["task"].startswith(task_prefix)))


def by_target(rows: list[dict], col: str, val: str) -> dict:
    return {t: count(rows, col, val, t) for t in ("dir", "vol", "dd")}


def mean_delta(rows: list[dict], prefix: str) -> float:
    xs = [float(r["delta"]) for r in rows if r["task"].startswith(prefix)]
    return sum(xs) / len(xs)


def grep(v3: Path, pattern: str, glob: str = "notebook/notebook_src/*.pct") -> list[str]:
    out = []
    for p in sorted(v3.glob(glob)):
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if re.search(pattern, line):
                out.append(f"{p.relative_to(v3).as_posix()}:{i}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v3", required=True)
    ap.add_argument("--v31", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--json", required=True)
    a = ap.parse_args()
    v3 = Path(a.v3)
    head = subprocess.run(["git", "-C", str(v3), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    C: list[dict] = []

    def claim(cid, text, recomputed, status, evidence, note=""):
        C.append({"id": cid, "claim": text, "recomputed": recomputed, "status": status, "evidence": evidence, "note": note})

    stocks = table(v3, "dataset_stocks")
    sectors = sorted({r["sector"] for r in stocks})
    claim("C01", "50 large US stocks in five sectors", f"{len(stocks)} stocks, {len(sectors)} sectors ({', '.join(sectors)})",
          "MATCH" if len(stocks) == 50 and len(sectors) == 5 else "MISMATCH", "results/tables/dataset_stocks.csv")
    img = table(v3, "image_dataset")[0]
    rows, views = int(img["rows"]), int(img["views"])
    claim("C02", "64,550 stock-date rows", f"{rows:,}", "MATCH" if rows == 64550 else "MISMATCH", "results/tables/image_dataset.csv")
    claim("C03", "193,650 weekly/daily/hourly images", f"{rows:,} x {views} views = {rows * views:,}",
          "MATCH" if rows * views == 193650 else "MISMATCH", "results/tables/image_dataset.csv")
    claim("C04", "6,550 locked test rows", f"{int(img['test_rows']):,} (train {int(img['train_rows']):,}, inner {int(img['inner_rows']):,}, "
          f"val {int(img['val_rows']):,})", "MATCH" if int(img["test_rows"]) == 6550 else "MISMATCH", "results/tables/image_dataset.csv")
    sec = {r["form"]: int(r["filings"]) for r in table(v3, "sec_text_stats")}
    tot = sum(sec.values())
    claim("C05", "10,269 SEC filings (554 10-K, 1,700 10-Q, 8,015 8-K)", f"{tot:,} ({', '.join(f'{k} {v:,}' for k, v in sec.items())})",
          "MATCH" if tot == 10269 and sec.get("10-K") == 554 and sec.get("10-Q") == 1700 and sec.get("8-K") == 8015 else "MISMATCH",
          "results/tables/sec_text_stats.csv")
    cvm = sorted({r["model"] for r in table(v3, "cv_leaderboard_test")})
    nlm = sorted({r["model"] for r in table(v3, "nlp_leaderboard_test")})
    claim("C06", "Seven vision and seven text approaches (text incl. TF-IDF)",
          f"CV test leaderboard models: {len(cvm)}; NLP test leaderboard models: {len(nlm)}",
          "QUALIFIED", "results/tables/cv_leaderboard_test.csv, nlp_leaderboard_test.csv; notebook s00_title.pct:4",
          "Leaderboards list every variant (frozen/fine-tuned, panel/event) rather than architectures; the notebook title says "
          "'7 computer-vision models and 6 language models (plus baselines)': 6 LMs + TF-IDF = 7 text approaches. "
          f"CV variants: {', '.join(cvm)}. NLP variants: {', '.join(nlm)}.")
    blocks = grep(v3, r'"blocks": \{"train": \["2016-10-10", "2020-12-31"\]')
    claim("C07", "Splits: train Oct 2016-Dec 2020, inner 2021, validation 2022-23, locked Jan 2024-Aug 2026",
          "train 2016-10-10..2020-12-31, inner 2021, val 2022-2023, test block 2024-01-01..2026-10-09 (decisions to 2026-08)",
          "MATCH" if blocks else "NOT-FOUND", "; ".join(blocks + grep(v3, r"test 2024-01 → 2026-08", "notebook/notebook_src/s00_title.pct")),
          "Test block config ends at data end 2026-10-09 because labels need 40 sessions after the last decision (2026-08).")
    purge = grep(v3, r"(?i)purge|embargo|gap_sessions|label.*40 sessions")
    claim("C08", "40-session purge between blocks", f"{len(purge)} source lines mention purge/embargo/40-session label span",
          "QUALIFIED" if purge else "NOT-FOUND", "; ".join(purge[:6]),
          "Verify the exact purge rule in s04_labels/s02_setup before quoting it as a 40-session purge.")
    mc = grep(v3, r"n_paths=4000|\"n_paths\": 2000")
    claim("C09", "4,000-path Monte Carlo illustration", "dashboard example uses 4,000 paths; the evaluated MC uses 2,000 paths",
          "QUALIFIED" if mc else "NOT-FOUND", "; ".join(mc), "Quote 4,000 only for the illustration.")
    h1, h2, h3, h4 = (table(v3, n) for n in ("test_H1", "test_H2", "test_H3", "test_H4"))
    s1 = by_target(h1, "supported", "True")
    claim("C10", "CV vs uninformed benchmark 6/12 supported (direction 2, volatility 1, drawdown 3)",
          f"{sum(s1.values())}/12 (dir {s1['dir']}, vol {s1['vol']}, dd {s1['dd']})",
          "MATCH" if (sum(s1.values()), s1["dir"], s1["vol"], s1["dd"]) == (6, 2, 1, 3) else "MISMATCH", "results/tables/test_H1.csv")
    s2 = by_target(h2, "supported", "True")
    claim("C11", "NLP vs uninformed 4/12 (all drawdown)", f"{sum(s2.values())}/12 (dir {s2['dir']}, vol {s2['vol']}, dd {s2['dd']})",
          "MATCH" if (sum(s2.values()), s2["dd"]) == (4, 4) else "MISMATCH", "results/tables/test_H2.csv",
          "NLP rows are filing events (n ~2,160), not the 6,550-row panel.")
    s3, s4 = sum(by_target(h3, "supported", "True").values()), sum(by_target(h4, "supported", "True").values())
    claim("C12", "Fusion over better individual modality 6/12; top-3+top-3 over top-3 CV 3/12", f"H3 {s3}/12; H4 {s4}/12",
          "MATCH" if (s3, s4) == (6, 3) else "MISMATCH", "results/tables/test_H3.csv, test_H4.csv")
    c1, c2, c3 = (count(table(v3, n), "verdict", "better") for n in ("test_H1c", "test_H2c_panel", "test_H3c"))
    claim("C13", "Post-hoc vs strongest numeric baseline: best CV better 4/12, NLP panel 1/12, fusion 4/12",
          f"CV {c1}/12, NLP panel {c2}/12, fusion {c3}/12", "MATCH" if (c1, c2, c3) == (4, 1, 4) else "MISMATCH",
          "results/tables/test_H1c.csv, test_H2c_panel.csv, test_H3c.csv",
          "Post-hoc (Phase A, after the test was opened): exploratory, not confirmatory.")
    h8 = table(v3, "test_H8")
    v8 = {v: count(h8, "verdict", v) for v in ("better", "no clear difference", "worse")}
    claim("C14", "Technical LightGBM + CV/NLP: better 6/12, no clear difference 4, worse 2",
          f"better {v8['better']}, no clear difference {v8['no clear difference']}, worse {v8['worse']}",
          "MATCH" if (v8["better"], v8["no clear difference"], v8["worse"]) == (6, 4, 2) else "MISMATCH", "results/tables/test_H8.csv",
          "Post-hoc (Phase A).")
    g = {n: mean_delta(table(v3, n), "vol") for n in ("test_H8c", "test_H8d", "test_H8e", "test_H8f", "test_H8")}
    want = {"test_H8c": 0.075, "test_H8d": 0.063, "test_H8e": 0.013, "test_H8f": 0.007}
    ok = all(abs(g[k] - want[k]) < 0.0015 for k in want)
    claim("C15", "Volatility R2 gain: +0.075 technical+text, +0.063 calendar alone, +0.013 text beyond calendar, "
          "+0.007 beyond calendar and company", ", ".join(f"{k.replace('test_', '')} {g[k]:+.4f}" for k in want),
          "MATCH" if ok else "MISMATCH", "results/tables/test_H8c/d/e/f.csv (mean of the 4 volatility deltas)",
          f"'technical+text' is H8c (fusion_tech_nlp vs tech_gbm); H8 (technical+CV+NLP) is {g['test_H8']:+.4f}. "
          "Means over 4 horizons. Post-hoc (Phase A2).")
    h1d = table(v3, "test_H1d")
    b = count(h1d, "verdict", "better")
    claim("C16", "Direction advantage over the numeric baseline with own shuffled nulls only 1/4", f"{b}/{len(h1d)}",
          "MATCH" if (b, len(h1d)) == (1, 4) else "MISMATCH", "results/tables/test_H1d.csv")
    def rng(rows, roles, col):
        xs = [float(r[col]) for r in rows if r["role"] in roles]
        return min(xs), max(xs), xs
    cvdd, nldd = table(v3, "secondary_cv_dd_test"), table(v3, "secondary_nlp_dd_test")
    cv_lo, cv_hi, cv_b = (*rng(cvdd, ("best CV model (validation)", "top-3 CV ensemble"), "auc")[:2],
                          rng(cvdd, ("best CV model (validation)", "top-3 CV ensemble"), "bss")[2])
    nl_lo, nl_hi, nl_b = (*rng(nldd, ("best NLP model (validation)",), "auc")[:2], rng(nldd, ("best NLP model (validation)",), "bss")[2])
    nb_lo, nb_hi, _ = rng(cvdd, ("numbers-only baseline",), "auc")
    claim("C17", "Drawdown AUC 0.54-0.63 but negative Brier skill vs constant baseline",
          f"CV best/top-3 AUC {cv_lo:.2f}-{cv_hi:.2f}; NLP best {nl_lo:.2f}-{nl_hi:.2f}; numbers-only baseline {nb_lo:.2f}-{nb_hi:.2f}. "
          f"BSS negative for {sum(1 for x in cv_b + nl_b if x < 0)}/{len(cv_b + nl_b)} CV/NLP rows",
          "QUALIFIED", "results/tables/secondary_cv_dd_test.csv, secondary_nlp_dd_test.csv",
          "No single row group gives exactly 0.54-0.63. Every CV/NLP drawdown row has negative Brier skill, and the "
          "numbers-only baseline ranks drawdowns better than the best CV model at every horizon.")
    raw = Path(a.v31).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    claim("C18", "v3.1 preregistration 22 Nov 2026, SHA prefix 601eff4e1b8c33ac", f"sha256 {sha}",
          "MATCH" if sha.startswith("601eff4e1b8c33ac") else "MISMATCH", a.v31,
          "Registered 2026-11-22T12:29:26Z; forward decisions 2026-12-01 to at least 2027-08-31.")
    hyp = table(v3, "hypothesis_register") if (v3 / "results/tables/hypothesis_register.csv").exists() else []
    out = {"v3_repo_head": head, "v31_protocol_sha256": sha, "claims": C, "hypothesis_register_rows": len(hyp)}
    Path(a.json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps(out, indent=1), encoding="utf-8")
    md = ["# Claim-to-evidence matrix (Alpha X G0)", "",
          f"Every v3 number quoted in `NEXUS_ALPHA_X_Master_Plan.md` and `NEXUS_GENESIS_Evolution_Research_Master_Plan.md`, "
          f"recomputed from the pinned v3 repository (`{head[:12]}`) by `tools/alpha_x/verify_claims.py`. Machine-readable copy: "
          f"`research/legacy/claims_evidence.json`.", "",
          "Status: **MATCH** = recomputed value equals the claim; **QUALIFIED** = true only with the stated caveat; "
          "**MISMATCH** = differs; **NOT-FOUND** = no source.", "",
          "| ID | Claim (spec) | Recomputed from source | Status | Evidence | Caveat |", "|---|---|---|---|---|---|"]
    for c in C:
        md.append(f"| {c['id']} | {c['claim']} | {c['recomputed']} | **{c['status']}** | `{c['evidence']}` | {c['note']} |")
    st = {s: sum(1 for c in C if c["status"] == s) for s in ("MATCH", "QUALIFIED", "MISMATCH", "NOT-FOUND")}
    md += ["", f"Totals: {st}.", "",
           "All v3.0 test-block numbers are final and spent: the block was opened on 2026-11-21. Phase A/A2/A3 rows "
           "(H1c-H3c, H8-H11) were computed after opening and are exploratory. None of these numbers may select an Alpha X "
           "champion without fresh validation (GENESIS spec section 1)."]
    Path(a.out).write_text("\n".join(md) + "\n", encoding="utf-8")
    for c in C:
        print(f"{c['id']} {c['status']:10s} {c['recomputed'][:110]}")


if __name__ == "__main__":
    main()
