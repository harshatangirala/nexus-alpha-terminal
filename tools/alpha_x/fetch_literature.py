"""Verify every repository and paper in the literature matrix against primary sources (no recalled metadata).

    python tools/alpha_x/fetch_literature.py      -> research/literature/sources.json

GitHub: licence (SPDX), description, stars, last push, archived flag, default-branch HEAD commit (pin), latest release.
arXiv: exact title, first author, submission date, for each identifier. Requires the authenticated `gh` CLI.
"""
from __future__ import annotations

import json
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOS = [
    "microsoft/RD-Agent", "microsoft/qlib", "SakanaAI/AI-Scientist", "SakanaAI/AI-Scientist-v2",
    "AI4Finance-Foundation/FinRL", "AI4Finance-Foundation/FinRL-Meta", "Farama-Foundation/Gymnasium",
    "Farama-Foundation/Minari", "DLR-RM/stable-baselines3", "takuseno/d3rlpy", "ray-project/ray",
    "RL-MLDM/alphagen", "ICT-FinD-Lab/alphagen", "abides-sim/abides", "ContinualAI/avalanche", "online-ml/river",
    "amazon-science/chronos-forecasting", "nautechsystems/nautilus_trader", "QuantConnect/Lean", "dhan-oss/DhanHQ-py",
    "dhan-oss/dhanhq-skills", "mlflow/mlflow", "optuna/optuna", "timeseriesAI/tsai", "ProsusAI/finBERT",
    "polakowo/vectorbt", "dcajasn/Riskfolio-Lib", "lballabio/QuantLib", "ranaroussi/quantstats", "feast-dev/feast",
    "huggingface/pytorch-image-models", "zcakhaa/DeepLOB-Deep-Convolutional-Neural-Networks-for-Limit-Order-Books",
]
ARXIV = {
    "2505.15155": "R&D-Agent-Quant (RD-Agent(Q))", "2408.06292": "The AI Scientist", "2504.08066": "The AI Scientist-v2",
    "2009.11189": "Qlib", "2011.09607": "FinRL", "2211.03107": "FinRL-Meta", "2407.17032": "Gymnasium",
    "2111.03788": "d3rlpy", "1712.09381": "RLlib", "2006.04779": "CQL", "2110.06169": "IQL", "2106.06860": "TD3+BC",
    "1808.03668": "DeepLOB", "1904.12066": "ABIDES", "2104.00405": "Avalanche", "2012.04740": "River",
    "2403.07815": "Chronos", "2306.12964": "AlphaGen", "2211.14730": "PatchTST", "1612.00796": "EWC",
}


def gh(path: str) -> dict | None:
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip().startswith("{") else None


def repo_meta(full: str) -> dict:
    m = gh(f"repos/{full}")
    if m is None:
        return {"repo": full, "status": "NOT FOUND (404 or no access)"}
    head = gh(f"repos/{m['full_name']}/commits/{m['default_branch']}")
    rel = gh(f"repos/{m['full_name']}/releases/latest")
    return {"repo": full, "resolved": m["full_name"], "status": "OK", "url": m["html_url"], "description": m.get("description"),
            "licence": (m.get("license") or {}).get("spdx_id"), "stars": m.get("stargazers_count"),
            "pushed_at": m.get("pushed_at"), "archived": m.get("archived"), "default_branch": m.get("default_branch"),
            "head_commit": head["sha"] if head else None, "latest_release": rel.get("tag_name") if rel else None,
            "latest_release_date": rel.get("published_at") if rel else None}


def arxiv_meta(ids: list[str]) -> dict[str, dict]:
    url = "http://export.arxiv.org/api/query?max_results=50&id_list=" + ",".join(ids)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "nexus-research-litcheck/0.1"}), timeout=60) as r:
        root = ET.fromstring(r.read())
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = {}
    for e in root.findall("a:entry", ns):
        aid = e.find("a:id", ns).text.rsplit("/abs/", 1)[-1]
        base = aid.split("v")[0] if "v" in aid else aid
        title = " ".join((e.find("a:title", ns).text or "").split())
        authors = [a.find("a:name", ns).text for a in e.findall("a:author", ns)]
        abstract = " ".join((e.find("a:summary", ns).text or "").split())
        out[base] = {"arxiv": base, "version": aid, "title": title, "abstract": abstract, "first_author": authors[0] if authors else None,
                     "n_authors": len(authors), "published": (e.find("a:published", ns).text or "")[:10],
                     "url": f"https://arxiv.org/abs/{base}"}
    return out


def main() -> None:
    repos = [repo_meta(r) for r in REPOS]
    papers = arxiv_meta(list(ARXIV))
    for k, label in ARXIV.items():
        papers.setdefault(k, {"arxiv": k, "status": "NOT RETURNED by arXiv"})
        papers[k]["expected"] = label
    out = {"fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "repos": repos, "papers": papers}
    p = ROOT / "research/literature/sources.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for r in repos:
        print(f"{r['repo']:72s} {r.get('status')} {r.get('licence')} {str(r.get('pushed_at'))[:10]} {str(r.get('head_commit'))[:10]} rel={r.get('latest_release')}")
    for k, v in papers.items():
        print(f"{k} [{v.get('expected')}] -> {v.get('title', v.get('status'))[:95]} ({v.get('first_author')}, {v.get('published')})")


if __name__ == "__main__":
    main()
