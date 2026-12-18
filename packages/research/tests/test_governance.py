import json

import pytest

from nexus_research import evidence
from nexus_research.manifests import Dataset, ExperimentManifest, Review, Split, State, TransitionError, TrialLedger


def test_register_chain_and_tamper_detection(tmp_path):
    reg = tmp_path / "register.jsonl"
    art = tmp_path / "a.txt"
    art.write_text("v1")
    evidence.append("AUDIT", "first", "COMPLETED", artifacts=[art], path=reg, root=tmp_path)
    evidence.append("EXPERIMENT", "second", "FAILED", details="negative result", path=reg, root=tmp_path)
    assert evidence.verify(reg, root=tmp_path) == []
    art.write_text("v2")
    assert any("artifact changed" in p for p in evidence.verify(reg, root=tmp_path))
    art.write_text("v1")
    lines = reg.read_text().splitlines()
    e = json.loads(lines[1])
    e["status"] = "COMPLETED"                      # someone edits a failure into a success
    reg.write_text(lines[0] + "\n" + json.dumps(e) + "\n")
    assert any("content hash mismatch" in p for p in evidence.verify(reg, root=tmp_path))


def test_register_rejects_unknown_kinds(tmp_path):
    with pytest.raises(ValueError):
        evidence.append("WIN", "x", "COMPLETED", path=tmp_path / "r.jsonl", root=tmp_path)


def manifest(kind="exploratory") -> ExperimentManifest:
    return ExperimentManifest(id="GX-T1", title="t", programme="baseline", kind=kind, hypothesis="h",
                              dataset=Dataset(name="d"), split=Split(scheme="walk_forward"), target="ret_5")


def test_state_machine_blocks_skips_and_self_approval():
    m = manifest("confirmatory")
    with pytest.raises(TransitionError):
        m.advance(State.RUNNING, "genesis")
    m.advance(State.SCREENED, "genesis")
    with pytest.raises(TransitionError, match="human"):
        m.advance(State.APPROVED_FOR_SANDBOX, "genesis")
    m.advance(State.APPROVED_FOR_SANDBOX, "owner")
    m.advance(State.RUNNING, "scheduler")
    m.advance(State.COMPLETED, "scheduler")
    m.advance(State.REVIEWED, "auditor")
    with pytest.raises(TransitionError, match="review"):
        m.advance(State.CANDIDATE, "owner")
    m.review = Review(reviewer="agent", decision="CANDIDATE")
    with pytest.raises(TransitionError):
        m.advance(State.CANDIDATE, "owner")
    m.review = Review(reviewer="independent auditor", decision="CANDIDATE")
    m.advance(State.CANDIDATE, "owner")
    assert [h["to"] for h in m.history][-1] == "CANDIDATE"


def test_ledger_counts_duplicates_and_failures(tmp_path):
    led = TrialLedger(tmp_path / "ledger.jsonl")
    m = manifest()
    led.record(m, "FAILED", seed=0, failure_reason="no skill")
    r2 = led.record(m, "COMPLETED", seed=0)
    assert r2["duplicate_of"] == 1
    assert led.failed_before(m.spec_hash())
    assert led.trials_in_family("baseline") == 2
    m2 = manifest()
    m2.target = "ret_10"
    assert m2.spec_hash() != m.spec_hash()
