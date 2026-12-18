"""Exchange session clocks (DST-aware via IANA zones).

Exchange holiday calendars are NOT loaded in Stage 1: weekdays are assumed to be
trading days and every SessionInfo says so explicitly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .contracts import SessionInfo

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Phase:
    name: str
    start: time
    end: time


@dataclass(frozen=True)
class MarketCalendar:
    market: str
    tz: ZoneInfo
    phases: tuple[Phase, ...]
    regular: str = "OPEN"


INDIA = MarketCalendar("NSE/BSE", IST, (
    Phase("PRE_OPEN", time(9, 0), time(9, 15)),
    Phase("OPEN", time(9, 15), time(15, 30)),
    Phase("POST_CLOSE", time(15, 30), time(16, 0)),
))
US = MarketCalendar("US", ET, (
    Phase("PRE_MARKET", time(4, 0), time(9, 30)),
    Phase("OPEN", time(9, 30), time(16, 0)),
    Phase("AFTER_HOURS", time(16, 0), time(20, 0)),
))
CALENDARS = {"IN": INDIA, "US": US}
_NOTE = "Exchange holiday calendar not loaded; weekdays assumed to be trading days."


def _next_change(cal: MarketCalendar, local: datetime) -> datetime:
    day = local.date()
    for _ in range(8):
        if day.weekday() < 5:
            for ph in cal.phases:
                for boundary in (ph.start, ph.end):
                    candidate = datetime.combine(day, boundary, cal.tz)
                    if candidate > local:
                        return candidate
        day += timedelta(days=1)
    return local  # unreachable in practice


def session_info(market: str, now_utc: datetime) -> SessionInfo:
    cal = CALENDARS[market]
    local = now_utc.astimezone(cal.tz)
    state = "CLOSED"
    if local.weekday() >= 5:
        state = "CLOSED"
    else:
        for ph in cal.phases:
            if ph.start <= local.time() < ph.end:
                state = ph.name
                break
    nxt = _next_change(cal, local)
    return SessionInfo(
        market=cal.market,
        tz=str(cal.tz),
        local_time=local.isoformat(timespec="seconds"),
        state=state,
        is_open=state == cal.regular,
        next_change=nxt.isoformat(timespec="minutes"),
        holiday_calendar_loaded=False,
        note=_NOTE,
    )


def market_for_currency(currency: str) -> str:
    return "US" if currency.upper() == "USD" else "IN"


def is_regular_open(market: str, now_utc: datetime) -> bool:
    return session_info(market, now_utc).is_open
