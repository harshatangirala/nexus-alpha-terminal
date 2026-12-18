"""Execution: how a decided trade becomes fills, and how good those fills were.

What a professional execution desk does, scaled to a retail paper book that sees last-traded prices and 1-minute
bars (the board has no bid/ask for stocks and futures):
* Do not pay the spread without a reason. A single-leg entry rests as a passive limit one tick inside the last price
  and fills only when the market trades THROUGH it by a further tick (no queue priority is assumed, so a touch is not a
  fill). That saves the slippage the taker model charges and usually part of the spread.
* Urgency decides the rest. When the passive order times out it becomes a marketable order only if the price has not
  run away by more than CHASE_R of the trade's risk; otherwise it is cancelled and logged as a miss, with the move
  that was missed (the opportunity cost of being patient is measured, not hidden).
* Stops are marketable and pay the extra stop slippage. Profit targets rest as limits and fill at the target price
  once the market trades through it. Multi-leg structures (pairs, carry, condors, baskets) execute at once to avoid
  legging risk.
* Size against liquidity: intraday orders are capped at a share of the average 5-minute volume; overnight orders at a
  share of the 20-day average traded value.
* Measure every order: implementation shortfall (fill vs decision price, in basis points, positive = cost).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

TICK = 0.05
PASSIVE_S = {"intraday": 150.0, "swing": 420.0, "default": 180.0}
CHASE_R = 0.25                   # escalate a timed-out passive entry only if the price moved less than this many R
PCT_BAR_VOL = 0.10               # intraday order <= 10% of the average 5-minute volume
PCT_ADV = 0.02                   # overnight order <= 2% of the 20-day average traded value
PASSIVE_STRUCTURES = ("EQ_MIS", "EQ_CNC", "FUT")


def floor_tick(px: float, tick: float = TICK) -> float:
    return round(math.floor(px / tick + 1e-9) * tick, 2)


def ceil_tick(px: float, tick: float = TICK) -> float:
    return round(math.ceil(px / tick - 1e-9) * tick, 2)


def passive_limit(ref: float, side: str, tick: float = TICK) -> float:
    """One tick inside the last traded price, on the tick grid: a buy bids below, a sell offers above."""
    return floor_tick(ref - tick, tick) if side == "buy" else ceil_tick(ref + tick, tick)


def traded_through(limit: float, side: str, lows: list[float], highs: list[float], last: float | None, tick: float = TICK) -> bool:
    """A resting limit counts as filled only when the market traded at least one tick beyond it since it was placed."""
    if side == "buy":
        xs = [*lows, *([last] if last else [])]
        return bool(xs) and min(xs) <= limit - tick + 1e-9
    xs = [*highs, *([last] if last else [])]
    return bool(xs) and max(xs) >= limit + tick - 1e-9


def shortfall_bps(side: str, decision: float, fill: float) -> float:
    """Implementation shortfall in basis points of the decision price; positive = the fill cost money."""
    if not decision:
        return 0.0
    s = 1.0 if side == "buy" else -1.0
    return s * (fill - decision) / decision * 1e4


def liquidity_cap(price: float, *, intraday: bool, bar_vols: list[float] | None = None, adv_value: float | None = None) -> int | None:
    """Largest quantity the order may have, or None when there is no volume data to judge by."""
    if price <= 0:
        return None
    if intraday:
        vols = [v for v in (bar_vols or []) if v and v > 0]
        if len(vols) < 3:
            return None
        return int(PCT_BAR_VOL * sum(vols) / len(vols))
    if not adv_value or adv_value <= 0:
        return None
    return int(PCT_ADV * adv_value / price)


IMPACT_Y = 1.0                   # square-root law prefactor (Toth et al. 2011; Almgren et al. 2005 fit ~0.3-1 on US meta-orders)
LIQ_PARTICIPATION = 0.20         # share of ADV a forced liquidation can take a day


def impact_bps(notional: float, adv_value: float | None, sigma_daily: float | None, y: float = IMPACT_Y) -> float | None:
    """Expected price impact of an order of ``notional`` rupees, square-root law: Y * sigma_daily * sqrt(Q / ADV), in bp.
    None when volume or volatility is unknown (the caller keeps its fixed slippage schedule)."""
    if not notional or not adv_value or adv_value <= 0 or not sigma_daily or sigma_daily <= 0:
        return None
    return 1e4 * y * float(sigma_daily) * math.sqrt(abs(float(notional)) / float(adv_value))


def days_to_liquidate(notional: float, adv_value: float | None, participation: float = LIQ_PARTICIPATION) -> float | None:
    """Sessions needed to exit ``notional`` taking at most ``participation`` of the average daily traded value."""
    if not adv_value or adv_value <= 0:
        return None
    return abs(float(notional)) / (participation * float(adv_value))


def passive_window(style: str) -> float:
    return PASSIVE_S.get(style, PASSIVE_S["default"])


@dataclass
class WorkingOrder:
    """A passive entry waiting for the market. Holds everything needed to open the trade when it fills."""
    id: int
    agent: str
    sym: str
    book: str                     # live | shadow
    side: str
    units: int                    # size units (the trade's n)
    qty: int                      # shares / contracts of the single leg
    limit: float
    decision: float
    placed: float
    expires: float
    unit_risk: float
    proposal: object
    sizing: dict
    prob: float
    rec: dict
    order_row: int = 0
    notional: float = 0.0
    lows: list = field(default_factory=list)
    highs: list = field(default_factory=list)

    def chase_ok(self, last: float) -> bool:
        """Has the price stayed within CHASE_R of the risk from the decision price (in the trade's favour)?"""
        if self.unit_risk <= 0:
            return False
        run = (last - self.decision) * (1 if self.side == "buy" else -1) * self.units
        return run <= CHASE_R * self.unit_risk * self.units


def summarize_orders(rows: list[dict]) -> dict:
    """Execution quality over recorded orders (rows from Book.orders)."""
    by: dict[str, dict] = {}
    fills = [r for r in rows if r["status"] == "filled" and r["fill_px"]]
    for r in fills:
        k = r["kind"]
        d = by.setdefault(k, {"n": 0, "is_bps": [], "is_inr": 0.0, "notional": 0.0})
        d["n"] += 1
        d["is_bps"].append(r["is_bps"] or 0.0)
        d["is_inr"] += (r["is_bps"] or 0.0) / 1e4 * r["decision_px"] * r["qty"]
        d["notional"] += r["fill_px"] * r["qty"]
    out = {k: {"n": v["n"], "avg_is_bps": sum(v["is_bps"]) / len(v["is_bps"]) if v["is_bps"] else None,
               "is_inr": round(v["is_inr"], 2), "notional": round(v["notional"], 2)} for k, v in by.items()}
    entries = [r for r in rows if r["kind"].startswith("entry")]
    passive = [r for r in entries if r["kind"] == "entry passive"]
    missed = [r for r in rows if r["status"] == "missed"]
    maker = sum(1 for r in fills if r["kind"] in ("entry passive", "exit target limit"))
    return {"kinds": out, "orders": len(rows), "fills": len(fills), "maker_share": maker / len(fills) if fills else None,
            # an escalated order keeps its row (kind becomes "entry escalated"); a missed one keeps "entry passive"
            "passive_tried": sum(1 for r in entries if r["kind"] in ("entry passive", "entry escalated")),
            "passive_filled": sum(1 for r in passive if r["status"] == "filled"),
            "escalated": sum(1 for r in entries if r["kind"] == "entry escalated" and r["status"] == "filled"),
            "missed": len(missed),
            "missed_move_bps": (sum(r["is_bps"] or 0.0 for r in missed) / len(missed)) if missed else None}
