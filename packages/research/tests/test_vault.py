from pathlib import Path

import pandas as pd
import pytest

from nexus_research.vault import Vault, VaultViolation

LEGACY = Path("C:/Users/harsh/alpha-x-legacy/nexus-alpha")


@pytest.fixture(scope="module")
def v() -> Vault:
    return Vault.load()


def test_v31_forward_window_is_enforced_for_all_us_information(v):
    v.check_dates("US", ["2026-11-30"])
    with pytest.raises(VaultViolation, match="V31-FWD"):
        v.check_dates("US", ["2026-12-01"])
    with pytest.raises(VaultViolation):
        v.check_dates("US", ["2026-12-02"], lane="recorded")
    assert str(v.last_development_date("US")) == "2026-11-30"


def test_label_that_matures_inside_the_window_is_protected(v):
    df = pd.DataFrame({"decision": ["2026-11-20", "2026-10-01"], "label_end": ["2026-12-05", "2026-10-29"]})
    with pytest.raises(VaultViolation):
        v.check_frame(df, "US", "decision", "label_end")
    kept, dropped = v.clip_frame(df, "US", "decision", "label_end")
    assert dropped == 1 and kept["decision"].tolist() == ["2026-10-01"]


def test_india_locks_split_bars_and_recorded_lanes(v):
    v.check_dates("IN", ["2024-12-31"])
    with pytest.raises(VaultViolation, match="AX-IN-HIST"):
        v.check_dates("IN", ["2025-01-01"])
    with pytest.raises(VaultViolation, match="AX-IN-FWD"):
        v.check_dates("IN", ["2026-12-15"])
    v.check_dates("IN", ["2027-02-28"], lane="recorded")          # recorded-lane development period
    with pytest.raises(VaultViolation, match="AX-REC"):
        v.check_dates("IN", ["2027-03-01"], lane="recorded")
    assert str(v.last_development_date("IN")) == "2024-12-31"
    assert str(v.last_development_date("IN", "recorded")) == "2027-02-28"


def test_mixed_market_frame(v):
    df = pd.DataFrame({"mk": ["IN", "US"], "d": ["2024-06-03", "2026-12-03"]})
    with pytest.raises(VaultViolation, match="US"):
        v.check_frame(df, "", "d", market_col="mk")


def test_protected_files_only_for_hash_verification(v):
    with pytest.raises(VaultViolation, match="V1-FWD"):
        v.check_path("C:/somewhere/nexus-alpha/shadow/v1.1/scores.csv")
    with pytest.raises(VaultViolation, match="V1-SEALED"):
        v.check_path("src/nexus_alpha/sealed/seal.py")
    v.check_path("shadow/v1.1/scores.csv", purpose="hash-verify")
    v.check_path("docs/DECISION_LOG.md")


def test_opened_lock_is_no_longer_enforced():
    b = {"locks": [{"id": "X", "status": "PROPOSED", "market": "IN", "lanes": ["bars"],
                    "information_dates": {"start": "2025-01-01", "end": None}}]}
    with pytest.raises(VaultViolation):
        Vault(b).check_dates("IN", ["2025-06-01"])
    Vault(b, unlocked={"X"}).check_dates("IN", ["2025-06-01"])


def test_info_lock_is_not_enforced(v):
    v.check_dates("US", ["2024-06-03"])               # V2P-SEALED is INFO only


@pytest.mark.skipif(not LEGACY.is_dir(), reason="pinned legacy clone not present")
def test_pinned_clone_matches_every_protected_hash(v):
    r = v.verify_files(LEGACY)
    assert r["changed"] == [] and r["missing"] == []
    assert r["ok"] + len(r["owner_updated"]) == 109
