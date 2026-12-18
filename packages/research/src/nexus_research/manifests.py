"""GENESIS experiment manifests, the research state machine and the trial ledger.

State machine (GENESIS spec section 5):
    PROPOSED -> SCREENED -> APPROVED_FOR_SANDBOX -> RUNNING -> COMPLETED | FAILED -> REVIEWED -> REJECTED | CANDIDATE
Confirmatory manifests need a named human for APPROVED_FOR_SANDBOX and for CANDIDATE; automated actors cannot
approve themselves. Every attempt (including failures and duplicates) is a trial in the append-only ledger, which
feeds trial counts into multiple-testing corrections and the Deflated Sharpe Ratio.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from .paths import repo_root


class State(str, Enum):
    PROPOSED = "PROPOSED"
    SCREENED = "SCREENED"
    APPROVED_FOR_SANDBOX = "APPROVED_FOR_SANDBOX"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REVIEWED = "REVIEWED"
    REJECTED = "REJECTED"
    CANDIDATE = "CANDIDATE"


TRANSITIONS: dict[State, set[State]] = {
    State.PROPOSED: {State.SCREENED, State.REJECTED},
    State.SCREENED: {State.APPROVED_FOR_SANDBOX, State.REJECTED},
    State.APPROVED_FOR_SANDBOX: {State.RUNNING, State.REJECTED},
    State.RUNNING: {State.COMPLETED, State.FAILED},
    State.COMPLETED: {State.REVIEWED},
    State.FAILED: {State.REVIEWED},
    State.REVIEWED: {State.REJECTED, State.CANDIDATE},
    State.REJECTED: set(),
    State.CANDIDATE: set(),
}
AUTOMATED_ACTORS = {"genesis", "agent", "automation", "scheduler"}


class TransitionError(ValueError):
    pass


class Dataset(BaseModel):
    name: str
    content_hash: str = ""
    pit_definition: str = ""
    market: str = ""
    universe: str = ""
    information_date_max: str = ""


class Split(BaseModel):
    scheme: str
    purge_sessions: int = 0
    embargo_sessions: int = 0
    detail: dict = Field(default_factory=dict)


class ComputeLimit(BaseModel):
    cpu_hours: float = 1.0
    gpu_hours: float = 0.0
    wall_clock_s: int = 3600
    storage_gb: float = 1.0


class Review(BaseModel):
    reviewer: str
    decision: Literal["REJECTED", "CANDIDATE"]
    notes: str = ""


class ExperimentManifest(BaseModel):
    id: str
    title: str
    programme: Literal["baseline", "reproduction", "supervised", "self-supervised", "reinforcement", "continual",
                       "evolutionary", "multimodal", "microstructure", "derivatives", "macro", "fundamental"]
    kind: Literal["exploratory", "confirmatory", "reproduction"]
    hypothesis: str
    parent_ids: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    dataset: Dataset
    split: Split
    target: str
    horizon_sessions: int | None = None
    baselines: list[str] = Field(default_factory=list)
    candidate: str = ""
    seeds: list[int] = Field(default_factory=lambda: [0])
    code_commit: str = ""
    dependencies: dict[str, str] = Field(default_factory=dict)
    compute_limit: ComputeLimit = Field(default_factory=ComputeLimit)
    failure_criteria: str = ""
    cost_schedule: str = ""
    cost_stress: list[float] = Field(default_factory=lambda: [1.0, 2.0, 3.0])
    metrics: list[str] = Field(default_factory=list)
    results: dict | None = None
    review: Review | None = None
    state: State = State.PROPOSED
    history: list[dict] = Field(default_factory=list)

    DEFINING: ClassVar[tuple[str, ...]] = ("programme", "kind", "hypothesis", "dataset", "split", "target",
                                           "horizon_sessions", "baselines", "candidate", "seeds", "cost_schedule", "metrics")

    def spec_hash(self) -> str:
        """Hash of the fields that define the experiment: identical specs are duplicates."""
        body = {k: getattr(self, k) for k in self.DEFINING}
        raw = json.dumps(json.loads(json.dumps(body, default=lambda o: o.model_dump() if hasattr(o, "model_dump") else str(o))),
                         sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()

    def advance(self, new: State, actor: str, note: str = "") -> None:
        if new not in TRANSITIONS[self.state]:
            raise TransitionError(f"{self.id}: {self.state.value} -> {new.value} is not allowed")
        automated = actor.lower() in AUTOMATED_ACTORS
        if self.kind == "confirmatory" and new in (State.APPROVED_FOR_SANDBOX, State.CANDIDATE) and automated:
            raise TransitionError(f"{self.id}: confirmatory {new.value} needs a named human approver")
        if new == State.CANDIDATE and (self.review is None or self.review.decision != "CANDIDATE" or
                                       self.review.reviewer.lower() in AUTOMATED_ACTORS):
            raise TransitionError(f"{self.id}: CANDIDATE needs an independent human review")
        self.history.append({"from": self.state.value, "to": new.value, "actor": actor, "note": note,
                             "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        self.state = new


class TrialLedger:
    """Append-only JSONL of every trial attempt."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or repo_root() / "research" / "manifests" / "trial_ledger.jsonl"

    def records(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def record(self, manifest: ExperimentManifest, status: str, seed: int | None = None, metrics: dict | None = None,
               failure_reason: str = "", artifacts: dict | None = None, family: str | None = None) -> dict:
        prior = [r for r in self.records() if r["spec_hash"] == manifest.spec_hash() and r.get("seed") == seed]
        rec = {"trial": len(self.records()) + 1, "manifest_id": manifest.id, "spec_hash": manifest.spec_hash(),
               "family": family or manifest.programme, "kind": manifest.kind, "seed": seed, "status": status,
               "duplicate_of": prior[0]["trial"] if prior else None, "metrics": metrics or {},
               "failure_reason": failure_reason, "artifacts": artifacts or {},
               "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec) + "\n")
        return rec

    def trials_in_family(self, family: str) -> int:
        return sum(1 for r in self.records() if r["family"] == family)

    def failed_before(self, spec_hash: str) -> bool:
        return any(r["spec_hash"] == spec_hash and r["status"] in ("FAILED", "REJECTED") for r in self.records())
