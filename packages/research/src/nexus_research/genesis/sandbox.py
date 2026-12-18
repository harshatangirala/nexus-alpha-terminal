"""Sandbox entry point: runs ONE approved manifest in a child process with a scrubbed environment.

    python -m nexus_research.genesis.sandbox <manifest.json> <run_dir>

The parent (orchestrator) starts this with: no broker/LLM/notification credentials in the environment, NEXUS_SANDBOX=1,
a wall-clock timeout, and a fresh run directory as working directory. The child refuses to start if any credential
variable is present, writes only ``results.json`` and ``trials.jsonl`` into the run directory, and goes through the
vault for every data access. (On Windows without admin rights network access cannot be blocked; documented.)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

FORBIDDEN_ENV = ("DHAN_ACCESS_TOKEN", "DHAN_CLIENT_ID", "DHAN_PIN", "DHAN_TOTP_SECRET", "DHAN_API_KEY", "DHAN_API_SECRET",
                 "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "NEXUS_TELEGRAM_BOT_TOKEN", "NEXUS_SMTP_PASSWORD",
                 "NEXUS_WHATSAPP_APIKEY", "FRED_API_KEY", "HF_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")


def scrubbed_env(extra: dict | None = None) -> dict:
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "HOME", "NEXUS_RESEARCH_ROOT", "PYTHONHASHSEED",
            "NUMBA_CACHE_DIR", "LOCALAPPDATA", "APPDATA", "COMSPEC", "PATHEXT", "WINDIR", "NUMBER_OF_PROCESSORS")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.update({"NEXUS_SANDBOX": "1", "PYTHONHASHSEED": "0", "OMP_NUM_THREADS": "4"})
    env.update(extra or {})
    return env


def main() -> None:
    manifest_path, run_dir = Path(sys.argv[1]), Path(sys.argv[2])
    leaked = [k for k in FORBIDDEN_ENV if os.environ.get(k)]
    if os.environ.get("NEXUS_SANDBOX") != "1" or leaked:
        raise SystemExit(f"refused: not a sandbox or credentials present ({', '.join(leaked) or 'NEXUS_SANDBOX unset'})")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("kind") == "confirmatory":
        raise SystemExit("refused: confirmatory work cannot run from the automated sandbox")
    from .experiments_registry import EXPERIMENTS
    fn = EXPERIMENTS[manifest["params"]["experiment"]]
    t0 = time.time()
    results = fn(manifest["params"], run_dir)
    results["runtime_s"] = round(time.time() - t0, 1)
    (run_dir / "results.json").write_text(json.dumps(results, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
