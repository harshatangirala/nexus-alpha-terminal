"""Fail if anything that looks like a credential is in a file git would track.

Usage: python -I scripts/secret_scan.py   (from the repo root)
Scans `git ls-files --cached --others --exclude-standard`, i.e. tracked files plus
untracked files that are NOT ignored. Prints file:line and the rule name - never the
matched value.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RULES = {
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "dhan-token-assignment": re.compile(r"(?i)(DHAN_ACCESS_TOKEN|ACCESS_TOKEN|access-token)\s*[=:]\s*['\"]?[A-Za-z0-9._-]{24,}"),
    "api-secret-assignment": re.compile(r"(?i)(API_SECRET|app_secret|partner_secret)\s*[=:]\s*['\"]?[A-Za-z0-9-]{20,}"),
    "private-key": re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "aws-key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "github-token": re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
}
# Illustrative, truncated sample JWTs from Dhan's public docs are allowed in reference/tests.
ALLOW = re.compile(r"<signature>|eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzUxMiJ9\.eyJpc3MiOiJkaGFuIiwiZXhwIjoxNzM1NzAxNDAwfQ")
SKIP_SUFFIX = {".png", ".jpg", ".ico", ".lock", ".woff", ".woff2"}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=root,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    hits = 0
    for rel in out:
        p = root / rel
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            if ALLOW.search(line):
                continue
            for name, rx in RULES.items():
                if rx.search(line):
                    print(f"{rel}:{n}: possible secret ({name})")
                    hits += 1
    print(f"scanned {len(out)} files: {'CLEAN' if not hits else f'{hits} finding(s)'}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
