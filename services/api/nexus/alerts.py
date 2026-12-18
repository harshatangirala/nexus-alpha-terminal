"""Typed alert rules: notification-only (never orders, never broker conditional triggers).

Semantics (docs/QUANT_METHODS.md, "Alert evaluation"):
* PRICE_ABOVE / PRICE_BELOW: level conditions on last price.
* CROSS_ABOVE / CROSS_BELOW: need a previous observation on the other side.
* PCT_CHANGE_ABOVE / PCT_CHANGE_BELOW: on % change vs previous close (percentage points).
* After firing the rule disarms; it re-arms only after the value moves back through a
  hysteresis band (price: threshold * h%; pct: h percentage points).
* Cooldown suppresses re-firing within ``cooldown_s`` even when re-armed.
* ``repeat = False`` disables the rule after its first firing.
* Quotes that are stale, unavailable, closed, out of order or outside the regular
  session (when ``session_only``) are skipped and counted, never evaluated.
* Every firing has dedupe key ``"<rule_id>:<fire_count>"`` (unique in storage), so a
  restart or replay cannot double-record the same firing.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, Field

from .contracts import DataStatus, Provenance, Quote
from .storage import Database

log = logging.getLogger(__name__)
EVALUABLE = {DataStatus.LIVE, DataStatus.SIMULATED}


class AlertCondition(str, Enum):
    PRICE_ABOVE = "price_above"
    PRICE_BELOW = "price_below"
    CROSS_ABOVE = "cross_above"
    CROSS_BELOW = "cross_below"
    PCT_CHANGE_ABOVE = "pct_change_above"
    PCT_CHANGE_BELOW = "pct_change_below"


UPWARD = {AlertCondition.PRICE_ABOVE, AlertCondition.CROSS_ABOVE, AlertCondition.PCT_CHANGE_ABOVE}
CROSSING = {AlertCondition.CROSS_ABOVE, AlertCondition.CROSS_BELOW}
PCT = {AlertCondition.PCT_CHANGE_ABOVE, AlertCondition.PCT_CHANGE_BELOW}
WORDS = {
    AlertCondition.PRICE_ABOVE: "above", AlertCondition.PRICE_BELOW: "below",
    AlertCondition.CROSS_ABOVE: "crossed above", AlertCondition.CROSS_BELOW: "crossed below",
    AlertCondition.PCT_CHANGE_ABOVE: "day change above", AlertCondition.PCT_CHANGE_BELOW: "day change below",
}


class AlertRuleIn(BaseModel):
    instrument_key: str = Field(min_length=3, max_length=80)
    condition: AlertCondition
    threshold: float = Field(allow_inf_nan=False)
    cooldown_s: int = Field(300, ge=0, le=86_400)
    repeat: bool = False
    hysteresis_pct: float = Field(0.2, ge=0, le=10)
    session_only: bool = True
    note: str | None = Field(None, max_length=200)


class RuleState(BaseModel):
    armed: bool = True
    last_value: float | None = None
    last_ts: datetime | None = None
    last_fired_at: datetime | None = None
    fire_count: int = 0
    evaluations: int = 0
    skips: dict[str, int] = Field(default_factory=dict)


class AlertRule(AlertRuleIn):
    id: int
    enabled: bool = True
    created_at: datetime
    state: RuleState = Field(default_factory=RuleState)


@dataclass(frozen=True)
class Evaluation:
    state: RuleState
    fired: bool = False
    skip_reason: str | None = None
    message: str | None = None
    value: float | None = None
    disable: bool = False


def evaluate(rule: AlertRule, quote: Quote, now: datetime, *, stale_after_s: float, session_open: bool) -> Evaluation:
    st = rule.state.model_copy(deep=True)
    st.evaluations += 1

    def skip(reason: str) -> Evaluation:
        st.skips[reason] = st.skips.get(reason, 0) + 1
        return Evaluation(st, skip_reason=reason)

    if not rule.enabled:
        return skip("disabled")
    if quote.prov.status not in EVALUABLE:
        return skip(f"status_{quote.prov.status.value.lower()}")
    if (now - quote.prov.observed_at).total_seconds() > stale_after_s:
        return skip("stale")
    ts = quote.prov.exchange_ts or quote.prov.observed_at
    if st.last_ts is not None and ts < st.last_ts:
        return skip("out_of_order")
    if rule.session_only and not session_open:
        return skip("session_closed")
    value = quote.change_pct if rule.condition in PCT else quote.last
    if value is None:
        return skip("no_value")

    prev, st.last_value, st.last_ts = st.last_value, value, ts
    t, up = rule.threshold, rule.condition in UPWARD
    band = rule.hysteresis_pct if rule.condition in PCT else abs(t) * rule.hysteresis_pct / 100.0
    if not st.armed and ((up and value < t - band) or (not up and value > t + band)):
        st.armed = True
    if not st.armed:
        return Evaluation(st, value=value)
    if rule.condition in CROSSING:
        triggered = prev is not None and ((up and prev <= t < value) or (not up and prev >= t > value))
    else:
        triggered = (up and value > t) or (not up and value < t)
    if not triggered:
        return Evaluation(st, value=value)
    if st.last_fired_at is not None and (now - st.last_fired_at).total_seconds() < rule.cooldown_s:
        return skip("cooldown")
    st.armed, st.last_fired_at = False, now
    st.fire_count += 1
    unit = "%" if rule.condition in PCT else ""
    msg = f"{quote.symbol} {WORDS[rule.condition]} {t:g}{unit} (now {value:,.4g}{unit})"
    return Evaluation(st, fired=True, message=msg, value=value, disable=not rule.repeat)


def preview(rule_in: AlertRuleIn, values: list[float], *, step_s: float = 1.0) -> list[dict]:
    """Dry-run a rule over a value sequence (fixture testing / UI rule preview). No persistence."""
    t0 = datetime(2026, 1, 5, 4, 0, tzinfo=timezone.utc)
    rule = AlertRule(**rule_in.model_dump(), id=0, created_at=t0)
    out = []
    for i, v in enumerate(values):
        now = t0 + timedelta(seconds=i * step_s)
        q = Quote(key=rule.instrument_key, symbol="TEST", currency="", last=v, change_pct=v, prov=Provenance(
            provider="preview", status=DataStatus.SIMULATED, observed_at=now))
        ev = evaluate(rule, q, now, stale_after_s=60, session_open=True)
        rule = rule.model_copy(update={"state": ev.state, "enabled": rule.enabled and not (ev.fired and ev.disable)})
        out.append({"i": i, "value": v, "fired": ev.fired, "armed": ev.state.armed, "skip": ev.skip_reason})
    return out


class AlertService:
    """Loads rules, evaluates them on every quote from the hub, persists firings, broadcasts."""

    def __init__(self, db: Database, *, clock: Callable[[], datetime], stale_after_s: float,
                 session_open: Callable[[str, datetime], bool], symbol_of: Callable[[str], str],
                 simulated: bool) -> None:
        self.db, self.clock, self.stale_after_s = db, clock, stale_after_s
        self.session_open, self.symbol_of, self.simulated = session_open, symbol_of, simulated
        self.rules: dict[int, AlertRule] = {}
        self.listeners: set[Callable[[dict], Awaitable[None]]] = set()
        self.notify: Callable[[dict], Awaitable[None]] | None = None    # optional email/Telegram fan-out
        self._dirty: set[int] = set()
        self.reload()

    def reload(self) -> None:
        self.rules = {r["id"]: AlertRule(**r) for r in self.db.rules()}

    def keys(self) -> set[str]:
        return {r.instrument_key for r in self.rules.values() if r.enabled}

    def create(self, rule_in: AlertRuleIn) -> AlertRule:
        now = self.clock()
        data = {**rule_in.model_dump(mode="json"), "created_at": now.isoformat(), "enabled": True,
                "state": RuleState().model_dump(mode="json")}
        rid = self.db.insert_rule(data)
        self.db.audit("rule_created", str(rid), f"{rule_in.condition.value} {rule_in.threshold} {rule_in.instrument_key}")
        self.reload()
        return self.rules[rid]

    def set_enabled(self, rule_id: int, enabled: bool) -> AlertRule:
        if not self.db.set_rule_enabled(rule_id, enabled):
            raise KeyError(rule_id)
        if enabled:   # fresh arming when a user re-enables
            st = self.rules[rule_id].state.model_copy(update={"armed": True, "last_value": None})
            self.db.update_rule_state(rule_id, st.model_dump(mode="json"))
        self.db.audit("rule_enabled" if enabled else "rule_disabled", str(rule_id))
        self.reload()
        return self.rules[rule_id]

    def delete(self, rule_id: int) -> None:
        if not self.db.delete_rule(rule_id):
            raise KeyError(rule_id)
        self.db.audit("rule_deleted", str(rule_id))
        self.rules.pop(rule_id, None)

    async def on_quote(self, quote: Quote) -> None:
        now = self.clock()
        market = "US" if quote.currency == "USD" else "IN"
        for rule in [r for r in self.rules.values() if r.instrument_key == quote.key and r.enabled]:
            open_now = True if quote.prov.status == DataStatus.SIMULATED else self.session_open(market, now)
            ev = evaluate(rule, quote, now, stale_after_s=self.stale_after_s, session_open=open_now)
            enabled = rule.enabled and not (ev.fired and ev.disable)
            self.rules[rule.id] = rule.model_copy(update={"state": ev.state, "enabled": enabled})
            if not ev.fired:
                self._dirty.add(rule.id)
                continue
            self.db.update_rule_state(rule.id, ev.state.model_dump(mode="json"), enabled=enabled)
            event = {"rule_id": rule.id, "dedupe_key": f"{rule.id}:{ev.state.fire_count}",
                     "fired_at": now.isoformat(), "instrument_key": quote.key, "symbol": quote.symbol,
                     "condition": rule.condition.value, "threshold": rule.threshold, "value": ev.value,
                     "message": ev.message, "simulated": self.simulated or quote.prov.status == DataStatus.SIMULATED}
            await self.publish(event)

    async def publish(self, event: dict) -> int | None:
        """Record an event once (dedupe_key is unique), broadcast it, and hand it to the notifier.
        Used by price alerts and by signal rules. Returns the event id, or None for a duplicate."""
        event_id = self.db.insert_event(event)
        if event_id is None:
            return None    # duplicate firing (replay/restart) - already recorded
        self.db.audit("alert_fired", event["dedupe_key"], event["message"])
        payload = {"type": "alert_event", "event": {**event, "id": event_id, "acknowledged_at": None}}
        for send in list(self.listeners):
            try:
                await asyncio.wait_for(send(payload), timeout=2.0)
            except Exception:   # a dead socket must not block alert evaluation
                self.listeners.discard(send)
        if self.notify is not None:
            asyncio.get_running_loop().create_task(self.notify(payload["event"]))
        return event_id

    def flush_counters(self) -> None:
        for rid in list(self._dirty):
            rule = self.rules.get(rid)
            if rule is not None:
                self.db.update_rule_state(rid, rule.state.model_dump(mode="json"))
        self._dirty.clear()
