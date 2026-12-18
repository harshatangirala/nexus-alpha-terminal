"""Stage the research package for Colab: G:/My Drive/antigravity_workspace/nexus_alpha_x/code (mirrors the repo layout
that nexus_research.paths expects: packages/research/... and research/protocols/protected_boundary.json).

    python tools/alpha_x/sync_to_drive.py

Copies code and the protected-boundary registry only: never .env, data, evidence or legacy repos.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVE = Path("G:/My Drive/antigravity_workspace/nexus_alpha_x")
SKIP_DIRS = {"__pycache__", ".venv", ".pytest_cache", "tests"}


def main() -> None:
    code = DRIVE / "code"
    manifest = []
    pairs = [(ROOT / "packages/research/pyproject.toml", code / "packages/research/pyproject.toml"),
             (ROOT / "research/protocols/protected_boundary.json", code / "research/protocols/protected_boundary.json")]
    for src in (ROOT / "packages/research/src").rglob("*"):
        if src.is_file() and not (set(src.parts) & SKIP_DIRS) and src.suffix in (".py", ".json", ".md", ".typed"):
            pairs.append((src, code / src.relative_to(ROOT)))
    for nb in (ROOT / "notebooks/colab").glob("*.ipynb"):
        pairs.append((nb, DRIVE / "notebooks" / nb.name))
    for src, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        manifest.append({"path": dst.relative_to(DRIVE).as_posix(), "sha256": hashlib.sha256(src.read_bytes()).hexdigest()})
    (DRIVE / "runs").mkdir(parents=True, exist_ok=True)
    (DRIVE / "code" / "STAGED.json").write_text(json.dumps({"staged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                           "files": manifest}, indent=1), encoding="utf-8")
    print(f"staged {len(manifest)} files to {DRIVE}")


if __name__ == "__main__":
    main()
