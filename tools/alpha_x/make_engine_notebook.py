"""Build notebooks/NEXUS_INDIA_ENGINE_Colab.ipynb from the .py engine (the .py stays the single source)."""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "notebooks/NEXUS_INDIA_ENGINE_Colab.py"
OUT = SRC.with_suffix(".ipynb")


def cell(kind: str, text: str) -> dict:
    c = {"cell_type": kind, "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}
    if kind == "code":
        c.update(execution_count=None, outputs=[])
    return c


src = SRC.read_text(encoding="utf-8")
body = src[src.index("from __future__ import annotations"):]
body = body[:body.index("CFG = build_config()\nif __name__ ==")]       # the notebook has its own run cell
parts = re.split(r"(?m)^# =+ (\d+\. [^\n]+)\n", body)

cells = [
    cell("markdown", """# NEXUS India Quant Engine (Colab GPU)

1. **Runtime > Change runtime type > GPU** (A100 preferred, T4 works).
2. The *Settings* cell is set to `FULL` (the Dhan export is complete). `QUICK` is a 5-minute check.
3. **Runtime > Run all**, and allow Google Drive access when asked.
4. Send back `REPORT.md` and `registry.json` from `MyDrive/antigravity_workspace/nexus_alpha_x/engine_runs/`.

If Colab disconnects, run all again: finished stages are loaded from Drive.
Nothing here places orders. Leave `FINAL_TEST` off until champions are frozen; the 2025-26 window opens only once.
A result of **no champion** is valid: nothing survived the tests."""),
    cell("code", """# Settings
import os

MODE = "FULL"           # "SMOKE" (minutes, checks it runs) | "QUICK" (~5 min) | "FULL" (about 1.5-3 h on A100)
FINAL_TEST = False      # True opens the sealed 2025-01..2026-11 window ONCE

os.environ["NEXUS_MODE"] = MODE
os.environ["NEXUS_FINAL_TEST"] = "1" if FINAL_TEST else "0\""""),
    cell("code", """# Mount Drive and check the GPU and the data export
import json, os, subprocess
from pathlib import Path
try:
    from google.colab import drive
    drive.mount("/content/drive")
except ImportError:
    print("Not on Colab: results go to ./nexus_engine_runs")
try:
    print(subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True).stdout or "NO GPU: change the runtime type")
except FileNotFoundError:
    print("NO GPU: change the runtime type")
man = Path("/content/drive/MyDrive/antigravity_workspace/nexus_alpha_x/data/india/manifest.json")
done = man.exists() and json.loads(man.read_text()).get("complete")
print("Dhan export:", "complete, will be used" if done else "not complete: the engine will download Yahoo data instead")"""),
    cell("code", parts[0]),
]
for title, code in zip(parts[1::2], parts[2::2]):
    code = re.sub(r"\A# =+\n", "", code)
    cells += [cell("markdown", f"## {title.strip().title()}"), cell("code", code)]
cells += [
    cell("markdown", "## Run"),
    cell("code", "CFG = build_config()\nmain()"),
    cell("markdown", "## Results"),
    cell("code", """from IPython.display import Image, Markdown, display
base = Path(CFG["DRIVE_ROOT"]) if Path("/content/drive/MyDrive").exists() else Path(CFG["LOCAL_ROOT"])
run = max((base / "engine_runs").glob("*/registry.json"), key=lambda p: p.stat().st_mtime).parent
print(run)
display(Markdown((run / "REPORT.md").read_text(encoding="utf-8")[:30000]))
if (run / "figures" / "equity_oos.png").exists():
    display(Image(str(run / "figures" / "equity_oos.png")))"""),
]
for c in cells:
    if c["cell_type"] == "code":
        ast.parse("".join(c["source"]))
nb = {"cells": cells, "nbformat": 4, "nbformat_minor": 5,
      "metadata": {"accelerator": "GPU", "colab": {"provenance": [], "gpuType": "A100"},
                   "kernelspec": {"name": "python3", "display_name": "Python 3"}, "language_info": {"name": "python"}}}
for i, c in enumerate(cells):
    c["id"] = f"c{i:02d}"
OUT.write_text(json.dumps(nb, indent=1), encoding="utf-8")
print(f"{OUT.name}: {len(cells)} cells")
