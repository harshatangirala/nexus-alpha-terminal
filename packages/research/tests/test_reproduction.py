"""Regression gate for G0-R1: the v3 numbers-only baselines must keep reproducing (skipped without the data)."""
from pathlib import Path

import pytest

from nexus_research.reproduction.v3_numeric import run

ZIP = Path("C:/Users/harsh/Downloads/nav3_bars_66.zip")
SPY = Path("G:/My Drive/antigravity_workspace/nexus_alpha_v3/data/spy_extension.parquet")
V3 = Path("C:/Users/harsh/alpha-x-legacy/nexus-alpha-v3-university-of-wollongong-in-dubai")


@pytest.mark.skipif(not (ZIP.is_file() and SPY.is_file() and V3.is_dir()), reason="v3 data or pinned clone not present")
def test_v3_numeric_baselines_reproduce(tmp_path):
    s = run(ZIP, SPY, V3, tmp_path)
    assert s["panel"]["rows"] == 64550 and s["panel"]["test"] == 6550
    assert s["verdicts"] == {"REPRODUCED": 72}
    assert max(s["max_abs_diff_by_model"].values()) < 1e-5
