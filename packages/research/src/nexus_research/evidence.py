"""Append-only, hash-chained progress and evidence register (``research/evidence/register.jsonl``).

Every entry records what was done, its status (COMPLETED / FAILED / BLOCKED / PLANNED / IN-PROGRESS / SUPERSEDED)
and the SHA-256 of each artifact it relies on. Entries are never edited: a correction is a new entry that
SUPERSEDES an old one. ``verify()`` re-checks the chain and the artifact hashes.

    python -m nexus_research.evidence add --kind AUDIT --status COMPLETED --title "..." --artifact docs/x.md
    python -m nexus_research.evidence verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .paths import repo_root

KINDS = {"AUDIT", "DATA", "EXPERIMENT", "REPRODUCTION", "PROTOCOL", "DECISION", "FAILURE", "BLOCKER", "NOTE",
         "UNLOCK", "LITERATURE", "HARDWARE", "SOFTWARE"}
STATUSES = {"COMPLETED", "FAILED", "BLOCKED", "PLANNED", "IN-PROGRESS", "SUPERSEDED"}
GENESIS_HASH = "0" * 64


def default_path() -> Path:
    return repo_root() / "research" / "evidence" / "register.jsonl"


def _canon(d: dict) -> bytes:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_variants(p: Path) -> set[str]:
    """SHA-256 of the file as stored plus its LF and CRLF line-ending variants, so a checkout on another platform
    (git autocrlf) still verifies while any change of content does not."""
    raw = p.read_bytes()
    out = {hashlib.sha256(raw).hexdigest()}
    if b"\0" not in raw[:8192]:
        lf = raw.replace(b"\r\n", b"\n")
        out |= {hashlib.sha256(lf).hexdigest(), hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()}
    return out


def read(path: Path | None = None) -> list[dict]:
    p = path or default_path()
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def append(kind: str, title: str, status: str, details: str = "", artifacts: Iterable[str | Path] = (),
           links: Iterable[str] = (), metrics: dict | None = None, supersedes: int | None = None,
           path: Path | None = None, root: Path | None = None) -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    if status not in STATUSES:
        raise ValueError(f"status must be one of {sorted(STATUSES)}")
    p = path or default_path()
    base = root or repo_root()
    entries = read(p)
    arts = []
    for a in artifacts:
        ap = Path(a)
        full = ap if ap.is_absolute() else base / ap
        if not full.is_file():
            raise FileNotFoundError(f"artifact not found: {a}")
        rel = full.relative_to(base).as_posix() if full.is_relative_to(base) else str(full)
        arts.append({"path": rel, "sha256": sha256_file(full)})
    e = {"seq": len(entries) + 1, "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind,
         "title": title, "status": status, "details": details, "artifacts": arts, "links": list(links),
         "metrics": metrics or {}, "supersedes": supersedes, "prev_hash": entries[-1]["hash"] if entries else GENESIS_HASH}
    e["hash"] = hashlib.sha256(_canon(e)).hexdigest()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return e


def verify(path: Path | None = None, root: Path | None = None, check_artifacts: bool = True) -> list[str]:
    """Return a list of problems (empty = chain intact and every artifact unchanged)."""
    problems, prev = [], GENESIS_HASH
    base = root or repo_root()
    for i, e in enumerate(read(path), 1):
        body = {k: v for k, v in e.items() if k != "hash"}
        if e.get("seq") != i:
            problems.append(f"entry {i}: seq {e.get('seq')}")
        if e.get("prev_hash") != prev:
            problems.append(f"entry {i}: chain broken (prev_hash mismatch)")
        if hashlib.sha256(_canon(body)).hexdigest() != e.get("hash"):
            problems.append(f"entry {i}: content hash mismatch (entry edited)")
        if check_artifacts:
            for a in e.get("artifacts", []):
                f = base / a["path"]
                if not f.is_file():
                    problems.append(f"entry {i}: artifact missing {a['path']}")
                elif a["sha256"] not in hash_variants(f) and not _superseded(i, path):
                    problems.append(f"entry {i}: artifact changed {a['path']}")
        prev = e.get("hash")
    return problems


def _superseded(seq: int, path: Path | None) -> bool:
    return any(e.get("supersedes") == seq for e in read(path))


def to_markdown(entries: list[dict]) -> str:
    rows = ["| # | When (UTC) | Kind | Status | Title | Artifacts |", "|---|---|---|---|---|---|"]
    for e in entries:
        arts = "<br>".join(f"`{a['path']}` ({a['sha256'][:10]})" for a in e["artifacts"]) or "-"
        title = e["title"] + (f" (supersedes #{e['supersedes']})" if e.get("supersedes") else "")
        rows.append(f"| {e['seq']} | {e['ts_utc'][:16]} | {e['kind']} | **{e['status']}** | {title} | {arts} |")
    return "\n".join(rows)


def main() -> None:
    ap = argparse.ArgumentParser(prog="nexus_research.evidence")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--kind", required=True)
    a.add_argument("--status", required=True)
    a.add_argument("--title", required=True)
    a.add_argument("--details", default="")
    a.add_argument("--artifact", action="append", default=[])
    a.add_argument("--link", action="append", default=[])
    a.add_argument("--supersedes", type=int)
    sub.add_parser("verify")
    sub.add_parser("show")
    ns = ap.parse_args()
    if ns.cmd == "add":
        e = append(ns.kind, ns.title, ns.status, ns.details, ns.artifact, ns.link, supersedes=ns.supersedes)
        print(f"#{e['seq']} {e['hash'][:12]}")
    elif ns.cmd == "verify":
        probs = verify()
        print("register OK" if not probs else "\n".join(probs))
        raise SystemExit(1 if probs else 0)
    else:
        print(to_markdown(read()))


if __name__ == "__main__":
    main()
