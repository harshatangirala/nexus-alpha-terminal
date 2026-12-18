"""Repository paths. ``NEXUS_RESEARCH_ROOT`` overrides the root (e.g. a Drive copy on Colab)."""
from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("NEXUS_RESEARCH_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[4]


def research_dir() -> Path:
    return repo_root() / "research"
