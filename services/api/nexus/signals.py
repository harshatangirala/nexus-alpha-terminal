"""Signal rules beyond price levels: indicator, news and provider-health conditions (notification only).

* Indicator rules use completed daily bars (the last bar is dropped while its session is still running) and
  fire on the transition false -> true, so a condition that stays true fires once, then again only after it
  has turned false (plus the cooldown).
* News rules match a keyword (case-insensitive, whole words) in new headlines; each headline fires once.
* Provider-health rules fire when a capability enters ``degraded`` or ``unauthorized``.
Events go through AlertService.publish (same inbox, dedupe, toasts and optional email/Telegram).
No rule can place an order or create a broker trigger.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .indicators import rsi, sma
from .providers import DemoProvider

KINDS = {
    "rsi_above": {"n": 14, "level": 70}, "rsi_below": {"n": 14, "level": 30},
    "sma_cross_up": {"fast": 20, "slow": 50}, "sma_cross_down": {"fast": 20, "slow": 50},
    "news_keyword": {"keyword": ""}, "provider_health": {"capability": "*"},
}
NEEDS_KEY = {"rsi_above", "rsi_below", "sma_cross_up", "sma_cross_down"}


def condition(kind: str, closes: list[float], p: dict) -> tuple[bool, float | None, str]:
    """(holds now, value, description) for an indicator rule on completed closes."""
    if kind in ("rsi_above", "rsi_below"):
        v = rsi(closes, int(p["n"]))[-1] if closes else None
        if v is None:
            return False, None, "not enough bars"
        ok = v > p["level"] if kind == "rsi_above" else v < p["level"]
        return ok, v, f"RSI({int(p['n'])}) {v:.1f} {'>' if kind == 'rsi_above' else '<'} {p['level']}"
    f, s = sma(closes, int(p["fast"])), sma(closes, int(p["slow"]))
    if not closes or f[-1] is None or s[-1] is None:
        return False, None, "not enough bars"
    ok = f[-1] > s[-1] if kind == "sma_cross_up" else f[-1] < s[-1]
    return ok, f[-1] - s[-1], f"SMA{int(p['fast'])} {'above' if kind == 'sma_cross_up' else 'below'} SMA{int(p['slow'])}"


def news_match(keyword: str, title: str) -> bool:
    return bool(keyword.strip()) and re.search(rf"\b{re.escape(keyword.strip())}\b", title, re.IGNORECASE) is not None


async def evaluate_all(st: Any, now: datetime) -> list[dict]:
    """Evaluate every enabled rule once. Returns the events published."""
    fired = []
    demo = isinstance(st.provider, DemoProvider)
    news = None
    caps = None
    for rule in st.db.signal_rules():
        if not rule["enabled"]:
            continue
        last = rule["last_fired_at"]
        cooling = last is not None and now - datetime.fromisoformat(last) < timedelta(seconds=rule["cooldown_s"])
        kind, p, state = rule["kind"], rule["params"], dict(rule["state"])
        events: list[tuple[str, str, str, float | None, str]] = []     # (dedupe token, key, symbol, value, message)
        if kind in NEEDS_KEY:
            series = await st.provider.candles(rule["instrument_key"], "D", 300)
            bars = series.candles
            if demo:
                session_day, _m, _f = st.provider.market.sim_position("IN" if not rule["instrument_key"].startswith("dhan:INX") else "US", now)
                bars = [c for c in bars if datetime.fromtimestamp(c.t, timezone.utc).date() < session_day]
            elif bars and datetime.fromtimestamp(bars[-1].t, timezone.utc).date() >= now.date():
                bars = bars[:-1]
            ok, value, desc = condition(kind, [c.c for c in bars], p)
            was = bool(state.get("holds"))
            state["holds"] = ok
            if ok and not was and not cooling and bars:
                inst = st.catalog.get(rule["instrument_key"])
                day = datetime.fromtimestamp(bars[-1].t, timezone.utc).date().isoformat()
                events.append((day, rule["instrument_key"], inst.symbol if inst else rule["instrument_key"], value,
                               f"{desc} (daily close {day})"))
        elif kind == "news_keyword":
            news = news if news is not None else await st.provider.news(50)
            seen = set(state.get("seen", []))
            for n in news:
                if n.id not in seen and news_match(p["keyword"], n.title):
                    events.append((n.id, (n.instrument_keys or [None])[0], (n.symbols or ["NEWS"])[0],
                                   None, f"News mentions '{p['keyword']}': {n.title[:160]}"))
                seen.add(n.id)
            state["seen"] = list(seen)[-500:]
            if cooling:
                events = []
        elif kind == "provider_health":
            caps = caps if caps is not None else st.provider.capabilities()
            bad = {c.id: c.state.value for c in caps if c.state.value in ("degraded", "unauthorized")
                   and (p.get("capability", "*") in ("*", c.id))}
            prev = set(state.get("bad", []))
            for cid, s in bad.items():
                if cid not in prev and not cooling:
                    events.append((f"{cid}:{now.isoformat()[:16]}", None, "SYSTEM", None, f"Data capability '{cid}' is {s}"))
            state["bad"] = sorted(bad)
        for token, key, symbol, value, msg in events:
            ev = {"rule_id": 0, "dedupe_key": f"sig:{rule['id']}:{token}", "fired_at": now.isoformat(), "instrument_key": key or "",
                  "symbol": symbol, "condition": kind, "threshold": float(p.get("level", 0) or 0), "value": value,
                  "message": msg, "simulated": demo}
            if await st.alerts.publish(ev) is not None:
                fired.append(ev)
                st.db.update_signal_rule(rule["id"], last_fired_at=now.isoformat())
        st.db.update_signal_rule(rule["id"], state=state)
    return fired
