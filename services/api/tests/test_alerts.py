from datetime import datetime, timedelta, timezone

import pytest

from nexus.alerts import AlertCondition, AlertRule, AlertRuleIn, AlertService, evaluate, preview
from nexus.contracts import DataStatus, Provenance, Quote
from nexus.storage import Database

T0 = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)
KEY = "dhan:NSE_EQ:2885"


def q(v, t=T0, status=DataStatus.LIVE, pct=None, observed=None):
    return Quote(key=KEY, symbol="RELIANCE", currency="INR", last=v, change_pct=pct,
                 prov=Provenance(provider="t", status=status, observed_at=observed or t, exchange_ts=t))


def rule(cond, thr, **kw):
    return AlertRule(instrument_key=KEY, condition=cond, threshold=thr, id=1, created_at=T0, **kw)


def run(r, values, start=T0, step=1, **kw):
    fired = []
    for i, v in enumerate(values):
        now = start + timedelta(seconds=i * step)
        ev = evaluate(r, q(v, now), now, stale_after_s=30, session_open=kw.get("open", True))
        r = r.model_copy(update={"state": ev.state, "enabled": r.enabled and not (ev.fired and ev.disable)})
        fired.append(ev.fired)
    return fired, r


def test_cross_above_needs_a_prior_side():
    fired, _ = run(rule(AlertCondition.CROSS_ABOVE, 100, repeat=True, cooldown_s=0), [101, 99, 101])
    assert fired == [False, False, True]


def test_level_alert_fires_once_with_hysteresis_rearm():
    r = rule(AlertCondition.PRICE_ABOVE, 100, repeat=True, cooldown_s=0, hysteresis_pct=1.0)   # band = 1.0
    fired, _ = run(r, [101, 102, 99.5, 101, 98.9, 101])
    assert fired == [True, False, False, False, False, True]    # re-arms only below 99.0


def test_cooldown_suppresses_refire():
    r = rule(AlertCondition.CROSS_ABOVE, 100, repeat=True, cooldown_s=60, hysteresis_pct=0)
    fired, _ = run(r, [99, 101, 99, 101, 99, 101], step=20)
    assert fired == [False, True, False, False, False, True]   # 2nd cross at t=60s is inside cooldown


def test_once_rules_disable_after_firing():
    fired, r = run(rule(AlertCondition.PRICE_BELOW, 100), [101, 99, 101, 98])
    assert fired == [False, True, False, False] and r.enabled is False


@pytest.mark.parametrize("quote, reason", [
    (q(150, status=DataStatus.CLOSED), "status_closed"),
    (q(150, status=DataStatus.STALE), "status_stale"),
    (q(150, status=DataStatus.UNAVAILABLE), "status_unavailable"),
    (q(150, observed=T0 - timedelta(seconds=90)), "stale"),
    (q(None), "no_value"),
])
def test_untrustworthy_quotes_are_skipped(quote, reason):
    ev = evaluate(rule(AlertCondition.PRICE_ABOVE, 100), quote, T0, stale_after_s=30, session_open=True)
    assert not ev.fired and ev.skip_reason == reason and ev.state.skips[reason] == 1


def test_out_of_order_and_session_filters():
    r = rule(AlertCondition.PRICE_ABOVE, 100)
    ev = evaluate(r, q(99, T0), T0, stale_after_s=30, session_open=True)
    r = r.model_copy(update={"state": ev.state})
    late = evaluate(r, q(150, T0 - timedelta(seconds=5), observed=T0), T0, stale_after_s=30, session_open=True)
    assert late.skip_reason == "out_of_order"
    closed = evaluate(r, q(150, T0), T0, stale_after_s=30, session_open=False)
    assert closed.skip_reason == "session_closed"
    anytime = rule(AlertCondition.PRICE_ABOVE, 100, session_only=False)
    assert evaluate(anytime, q(150, T0), T0, stale_after_s=30, session_open=False).fired


def test_pct_change_uses_percentage_points():
    r = rule(AlertCondition.PCT_CHANGE_ABOVE, 2.0, repeat=True, cooldown_s=0, hysteresis_pct=0.5)
    state = r
    out = []
    for i, pct in enumerate([1.0, 2.5, 1.8, 1.4, 2.2]):
        now = T0 + timedelta(seconds=i)
        ev = evaluate(state, q(100, now, pct=pct), now, stale_after_s=30, session_open=True)
        state = state.model_copy(update={"state": ev.state})
        out.append(ev.fired)
    assert out == [False, True, False, False, True]              # re-arm below 1.5 pp


def test_preview_matches_engine():
    res = preview(AlertRuleIn(instrument_key=KEY, condition=AlertCondition.CROSS_BELOW, threshold=50,
                              repeat=True, cooldown_s=0, hysteresis_pct=0), [51, 49, 51, 49])
    assert [r["fired"] for r in res] == [False, True, False, True]


def test_service_persists_dedupes_and_broadcasts():
    import asyncio
    db = Database(":memory:")
    now = [T0]
    svc = AlertService(db, clock=lambda: now[0], stale_after_s=30, session_open=lambda m, t: True,
                       symbol_of=lambda k: "RELIANCE", simulated=False)
    sent = []

    async def listener(msg):
        sent.append(msg)
    svc.listeners.add(listener)
    r = svc.create(AlertRuleIn(instrument_key=KEY, condition=AlertCondition.PRICE_ABOVE, threshold=100))

    async def feed():
        for i, v in enumerate([99, 101, 102]):
            now[0] = T0 + timedelta(seconds=i)
            await svc.on_quote(q(v, now[0]))
    asyncio.run(feed())
    events = db.events()
    assert len(events) == 1 and events[0]["dedupe_key"] == f"{r.id}:1" and not events[0]["simulated"]
    assert len(sent) == 1 and sent[0]["event"]["symbol"] == "RELIANCE"
    assert svc.rules[r.id].enabled is False                       # once-rule disabled after firing
    assert db.insert_event({**events[0], "simulated": False}) is None   # replayed firing is ignored
    assert db.ack_event(events[0]["id"]) and not db.ack_event(events[0]["id"])
    svc2 = AlertService(db, clock=lambda: now[0], stale_after_s=30, session_open=lambda m, t: True,
                        symbol_of=lambda k: "RELIANCE", simulated=False)
    assert svc2.rules[r.id].state.fire_count == 1 and svc2.rules[r.id].enabled is False   # survives restart
