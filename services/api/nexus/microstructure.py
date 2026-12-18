"""Order-book (displayed depth) analytics and the simulated book used in DEMO mode.

Everything here describes DISPLAYED limit-order depth only: hidden/iceberg liquidity is not
visible, depth is not trade-level aggressor data, and none of these numbers can show intent
(no spoofing/manipulation inference). Conventions: docs/QUANT_METHODS.md, "Microstructure".
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

Level = tuple[float, int, int]          # price, quantity, orders


def _sum(levels: Sequence[Level], n: int | None = None) -> int:
    return sum(q for _, q, _ in (levels if n is None else levels[:n]))


def imbalance(bids: Sequence[Level], asks: Sequence[Level], n: int | None = None) -> float | None:
    b, a = _sum(bids, n), _sum(asks, n)
    return (b - a) / (b + a) if b + a else None


def book_metrics(bids: Sequence[Level], asks: Sequence[Level]) -> dict:
    """``bids`` best-first (descending price), ``asks`` best-first (ascending)."""
    if not bids or not asks:
        return {"best_bid": bids[0][0] if bids else None, "best_ask": asks[0][0] if asks else None, "spread": None,
                "spread_bps": None, "mid": None, "microprice": None, "imbalance": {},
                "bid_qty": _sum(bids), "ask_qty": _sum(asks), "crossed": False}
    bb, bq, _ = bids[0]
    ba, aq, _ = asks[0]
    mid = (bb + ba) / 2
    micro = (ba * bq + bb * aq) / (bq + aq) if bq + aq else mid
    imb = {str(k): imbalance(bids, asks, k) for k in (1, 5, 20)}
    imb["all"] = imbalance(bids, asks)
    return {"best_bid": bb, "best_ask": ba, "spread": ba - bb, "spread_bps": (ba - bb) / mid * 1e4, "mid": mid,
            "microprice": micro, "imbalance": imb, "bid_qty": _sum(bids), "ask_qty": _sum(asks), "crossed": bb >= ba}


def walk(levels: Sequence[Level], qty: int) -> dict:
    """Consume displayed levels best-first; reports fill VWAP and what could not be filled."""
    left, cost, used, worst = qty, 0.0, 0, None
    for price, q, _ in levels:
        if left <= 0:
            break
        take = min(q, left)
        cost += take * price
        left -= take
        used += 1
        worst = price
    filled = qty - left
    return {"vwap": cost / filled if filled else None, "filled": filled, "unfilled": left, "levels_used": used, "worst_price": worst}


def slippage(bids: Sequence[Level], asks: Sequence[Level], side: str, qty: int) -> dict:
    if qty <= 0:
        raise ValueError("qty must be positive")
    m = book_metrics(bids, asks)
    w = walk(asks if side == "buy" else bids, qty)
    mid = m["mid"]
    bps = None
    if w["vwap"] is not None and mid:
        bps = (w["vwap"] - mid) / mid * 1e4 * (1 if side == "buy" else -1)
    return {**w, "side": side, "qty": qty, "mid": mid, "slippage_bps": bps,
            "note": "Indicative: displayed depth at this snapshot only; ignores hidden liquidity, queue position, "
                    "latency and the book's reaction to your order."}


def cumulative(levels: Sequence[Level]) -> list[tuple[float, int]]:
    out, acc = [], 0
    for p, q, _ in levels:
        acc += q
        out.append((p, acc))
    return out


def demo_book(price: float, tick: float, depth: int, base_qty: float, z: Callable[..., float], *seed: object) -> tuple[list[Level], list[Level]]:
    """Simulated book around ``price``: 1-2 tick spread, size growing with distance, round-price walls."""
    tick = tick if tick and tick > 0 else 0.05
    best_bid = math.floor(price / tick + 1e-9) * tick
    gap = 2 if z(*seed, "spr") > 1.2 else 1
    best_ask = best_bid + gap * tick
    bids: list[Level] = []
    asks: list[Level] = []
    for i in range(depth):
        for side, start, sign, out in (("b", best_bid, -1, bids), ("a", best_ask, 1, asks)):
            p = round(start + sign * i * tick, 4)
            if p <= 0:
                continue
            wall = 3.5 if abs(p - round(p)) < 1e-9 and round(p) % 5 == 0 else 1.0
            q = int(base_qty * (1 + 0.12 * i) * wall * math.exp(0.55 * z(*seed, side, i)))
            q = max(1, q)
            orders = max(1, int(q / max(1.0, base_qty / 6) * math.exp(0.3 * z(*seed, side, i, "o"))))
            out.append((p, q, orders))
    return bids, asks
