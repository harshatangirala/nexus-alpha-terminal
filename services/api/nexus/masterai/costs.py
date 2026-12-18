"""Charges and margin for simulated orders, itemised like a Dhan contract note.

Charges: the same schedule and rounding as ``nexus.fees_in`` (a test pins ``breakdown(...)["total"]`` to
``fees_in.fees``). Slippage is separate: the fill price already carries it.

Margin: an approximation of NSE SPAN + exposure margin for sizing and limits. The real numbers come from the exchange
risk-parameter files each day and differ by instrument; these rates are deliberately on the conservative side.
"""
from __future__ import annotations

import math

from .. import fees_in as F

PRODUCT_SEGMENT = {"MIS": "intraday", "CNC": "delivery", "FUT": "futures", "OPT": "options"}

# margin rates (share of notional)
MIS_RATE = 0.20                 # equity intraday: 5x leverage
INDEX_FUT_RATE = 0.12           # SPAN ~9-10% + exposure 2-3% on NIFTY / BANKNIFTY / SENSEX
STOCK_FUT_MIN, STOCK_FUT_MAX = 0.18, 0.40
INDEX_EXPOSURE, STOCK_EXPOSURE = 0.02, 0.035
SHORT_OPT_FLOOR = 0.5           # short option SPAN never below half the futures rate on the underlying


def breakdown(side: str, qty: float, price: float, segment: str) -> dict:
    """Itemised charges for one executed order (price = premium for options)."""
    z = {"brokerage": 0.0, "stt": 0.0, "stamp": 0.0, "exchange": 0.0, "sebi": 0.0, "ipft": 0.0, "dp": 0.0, "gst": 0.0,
         "total": 0.0, "turnover": 0.0}
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    if qty <= 0 or price <= 0:
        return z
    g = F.SEGMENTS[segment]
    turnover = qty * price
    brokerage = g["flat"] if g["pct"] is None else (min(g["flat"], g["pct"] * turnover) if g["pct"] else g["flat"])
    stt = F._r(turnover * (g["stt_buy"] if side == "buy" else g["stt_sell"]), "1")
    stamp = F._r(turnover * g["stamp_buy"], "1") if side == "buy" else 0.0
    exch, sebi, ipft = F._r(turnover * g["txn"], "0.01"), F._r(turnover * F.SEBI, "0.01"), F._r(turnover * F.IPFT, "0.01")
    brokerage = F._r(brokerage, "0.01")
    dp = F._r(g["dp_sell"] * (1 + F.GST), "0.01") if side == "sell" else 0.0
    gst = F._r((brokerage + exch + sebi + ipft) * F.GST, "0.01")
    total = round(brokerage + stt + stamp + exch + sebi + ipft + dp + gst, 2)
    return {"brokerage": brokerage, "stt": stt, "stamp": stamp, "exchange": exch, "sebi": sebi, "ipft": ipft, "dp": dp,
            "gst": gst, "total": total, "turnover": round(turnover, 2)}


def slip_bps(product: str, stop_exit: bool = False) -> float:
    return F.SLIPPAGE_BPS[PRODUCT_SEGMENT[product]] + (F.STOP_EXTRA_BPS if stop_exit else 0.0)


def fill_price(ref: float, side: str, product: str, bid: float | None = None, ask: float | None = None,
               stop_exit: bool = False, tick: float = 0.05, impact_bps: float | None = None) -> float:
    """Simulated fill: buy at the ask (sell at the bid) when a usable quote exists, else the reference price moved by
    the slippage schedule or the order's square-root impact, whichever is larger; options pay at least one tick.
    Never better than the reference."""
    buy = side == "buy"
    bps = slip_bps(product, stop_exit)
    if impact_bps is not None and math.isfinite(impact_bps):
        bps = max(bps, float(impact_bps) + (F.STOP_EXTRA_BPS if stop_exit else 0.0))
    if buy and ask and ask >= ref and ask <= ref * 1.05:
        px = ask * (1 + (F.STOP_EXTRA_BPS / 1e4 if stop_exit else 0.0))
    elif not buy and bid and bid <= ref and bid >= ref * 0.95:
        px = bid * (1 - (F.STOP_EXTRA_BPS / 1e4 if stop_exit else 0.0))
    else:
        px = ref * (1 + bps / 1e4) if buy else ref * (1 - bps / 1e4)
        if product == "OPT":
            px = max(px, ref + tick) if buy else min(px, ref - tick)
    px = round(round(px / tick) * tick, 2) if tick else px
    if buy and px < ref:
        px = round(math.ceil(ref / tick) * tick, 2)
    if not buy and px > ref:
        px = round(math.floor(ref / tick) * tick, 2)
    return max(px, tick)


# ------------------------------------------------------------------ margin
def future_rate(index: bool, atr_pct: float | None = None) -> float:
    """Initial margin rate of a futures position: index 12%; stocks 18-40% scaled with daily volatility (4 x ATR%)."""
    if index:
        return INDEX_FUT_RATE
    if atr_pct is None:
        return 0.25
    return min(STOCK_FUT_MAX, max(STOCK_FUT_MIN, 4.0 * atr_pct / 100.0))


def mis_margin(notional: float) -> float:
    return abs(notional) * MIS_RATE


def future_margin(notional: float, index: bool, atr_pct: float | None = None) -> float:
    return abs(notional) * future_rate(index, atr_pct)


def short_option_margin(right: str, spot: float, strike: float, units: float, index: bool,
                        atr_pct: float | None = None) -> float:
    """Naked short option: futures-style SPAN on the underlying less the out-of-the-money amount (floored),
    plus exposure margin; per the NSE methodology in outline."""
    rate = future_rate(index, atr_pct)
    otm = max(strike - spot, 0.0) if right == "CE" else max(spot - strike, 0.0)
    span = max(rate * spot - otm, SHORT_OPT_FLOOR * rate * spot)
    exposure = (INDEX_EXPOSURE if index else STOCK_EXPOSURE) * spot
    return abs(units) * (span + exposure)
