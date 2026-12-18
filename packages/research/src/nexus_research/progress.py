"""Render docs/alpha-x/PROGRESS.md from the evidence register (completed / failed / blocked / planned)."""
from __future__ import annotations

from collections import defaultdict

from . import evidence
from .paths import repo_root

HEADER = """# Alpha X / GENESIS progress and evidence register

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
"""


def render() -> str:
    entries = evidence.read()
    superseded = {e["supersedes"] for e in entries if e.get("supersedes")}
    by = defaultdict(list)
    for e in entries:
        if e["seq"] not in superseded:
            by[e["status"]].append(e)
    out = [HEADER]
    for status in ("COMPLETED", "FAILED", "BLOCKED", "IN-PROGRESS", "PLANNED"):
        rows = by.get(status, [])
        out += [f"## {status.title()} ({len(rows)})", "", evidence.to_markdown(rows) if rows else "_none_", ""]
    out += ["## Integrity", "", f"Entries: {len(entries)}; chain check: {'OK' if not evidence.verify() else 'PROBLEMS'}.", ""]
    return "\n".join(out)


def main() -> None:
    p = repo_root() / "docs" / "alpha-x" / "PROGRESS.md"
    p.write_text(render(), encoding="utf-8")
    print(f"wrote {p}")


if __name__ == "__main__":
    main()
