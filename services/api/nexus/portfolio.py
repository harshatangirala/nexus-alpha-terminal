"""Portfolio accounting (manual, multi-currency) and the read-only broker snapshot.

* Quantities and money are ``Decimal`` (exact); only ratios and returns become floats.
* Lots are matched FIFO. Fees are added to the cost of a buy and subtracted from the proceeds of a sale.
* Dividends are cash income (``price`` = total amount, ``qty`` ignored).
* Base currency INR. USD positions convert at the current USD/INR (label says so); TWR between transaction
  dates uses daily closes and the same FX rate, so it measures performance in local terms per position.
* XIRR solves NPV = 0 on actual/365 time by bisection; None when cash flows never change sign.
* The broker snapshot is read-only (GET /holdings, /positions, /fundlimit via the allowlist).
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable

from .contracts import DataStatus
from .demo import _z

KINDS = ("BUY", "SELL", "DIVIDEND")
ZERO = Decimal(0)


class PortfolioError(ValueError):
    pass


@dataclass
class Txn:
    id: int
    date: str
    key: str
    kind: str
    qty: Decimal
    price: Decimal
    fees: Decimal
    currency: str
    note: str | None = None


def dec(v: Any, field: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise PortfolioError(f"{field} must be a number") from None
    if not d.is_finite():
        raise PortfolioError(f"{field} must be finite")
    return d


def fifo(txns: list[Txn]) -> dict[str, dict]:
    """Positions after applying transactions in date order. Raises if a sale exceeds the holding."""
    pos: dict[str, dict] = {}
    for t in sorted(txns, key=lambda x: (x.date, x.id)):
        p = pos.setdefault(t.key, {"lots": [], "realised": ZERO, "dividends": ZERO, "currency": t.currency, "fees": ZERO})
        p["fees"] += t.fees
        if t.kind == "BUY":
            p["lots"].append([t.qty, (t.qty * t.price + t.fees) / t.qty])
        elif t.kind == "SELL":
            held = sum((lot[0] for lot in p["lots"]), ZERO)
            if t.qty > held:
                raise PortfolioError(f"sale of {t.qty} {t.key} on {t.date} exceeds the {held} held")
            left, cost = t.qty, ZERO
            while left > 0:
                lot = p["lots"][0]
                take = min(lot[0], left)
                cost += take * lot[1]
                lot[0] -= take
                left -= take
                if lot[0] == 0:
                    p["lots"].pop(0)
            p["realised"] += t.qty * t.price - t.fees - cost
        else:
            p["dividends"] += t.price - t.fees
    out = {}
    for k, p in pos.items():
        qty = sum((lot[0] for lot in p["lots"]), ZERO)
        cost = sum((lot[0] * lot[1] for lot in p["lots"]), ZERO)
        out[k] = {"qty": qty, "cost": cost, "avg_cost": (cost / qty) if qty else None, "realised": p["realised"],
                  "dividends": p["dividends"], "fees": p["fees"], "currency": p["currency"]}
    return out


def xirr(flows: list[tuple[date, float]]) -> float | None:
    """Annualised internal rate of return (actual/365). Flows: negative = money in, positive = money out."""
    flows = [(d, a) for d, a in flows if a]
    if not flows or min(a for _, a in flows) >= 0 or max(a for _, a in flows) <= 0:
        return None
    d0 = min(d for d, _ in flows)

    def npv(r: float) -> float:
        return sum(a / (1 + r) ** ((d - d0).days / 365.0) for d, a in flows)

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-9 or hi - lo < 1e-12:
            break
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def twr(txns: list[Txn], closes: dict[str, tuple[list[str], list[float]]], fx: dict[str, float], today: str) -> float | None:
    """Time-weighted return between transaction dates, valued at daily closes (None if a close is missing)."""
    dates = sorted({t.date for t in txns if t.kind != "DIVIDEND"})
    if not dates:
        return None

    def close_on(key: str, d: str) -> float | None:
        ds, cs = closes.get(key, ([], []))
        i = bisect.bisect_right(ds, d) - 1
        return cs[i] if i >= 0 else None

    def value(d: str, upto_inclusive: bool) -> float | None:
        held = fifo([t for t in txns if (t.date <= d if upto_inclusive else t.date < d)])
        total = 0.0
        for k, p in held.items():
            if p["qty"] == 0:
                continue
            c = close_on(k, d)
            if c is None:
                return None
            total += float(p["qty"]) * c * fx.get(p["currency"], 1.0)
        return total

    growth = 1.0
    for a, b in zip(dates, dates[1:] + [today]):
        start, end = value(a, True), value(b, b == today)     # end of a period = holdings before the next flow
        if start is None or end is None:
            return None
        if start > 0:
            growth *= end / start
    return growth - 1


# ------------------------------------------------------------------ broker
def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_holdings(rows: Any) -> list[dict]:
    rows = rows.get("data", rows) if isinstance(rows, dict) else rows
    return [{"symbol": r.get("tradingSymbol"), "security_id": str(r.get("securityId", "")), "exchange": r.get("exchange"),
             "isin": r.get("isin"), "qty": _f(r.get("totalQty")), "available": _f(r.get("availableQty")),
             "avg_cost": _f(r.get("avgCostPrice"))} for r in (rows or []) if isinstance(r, dict)]


def parse_positions(rows: Any) -> list[dict]:
    rows = rows.get("data", rows) if isinstance(rows, dict) else rows
    return [{"symbol": r.get("tradingSymbol"), "security_id": str(r.get("securityId", "")), "segment": r.get("exchangeSegment"),
             "product": r.get("productType"), "net_qty": _f(r.get("netQty")), "buy_avg": _f(r.get("buyAvg")),
             "sell_avg": _f(r.get("sellAvg")), "realised": _f(r.get("realizedProfit")), "unrealised": _f(r.get("unrealizedProfit"))}
            for r in (rows or []) if isinstance(r, dict)]


def parse_funds(body: Any) -> dict:
    b = body.get("data", body) if isinstance(body, dict) else {}
    return {"available": _f(b.get("availabelBalance", b.get("availableBalance"))),   # docs spell it "availabel"
            "sod_limit": _f(b.get("sodLimit")), "utilised": _f(b.get("utilizedAmount")),
            "withdrawable": _f(b.get("withdrawableBalance")), "collateral": _f(b.get("collateralAmount"))}


def demo_broker(catalog, price_of: Callable[[str], float | None]) -> dict:
    holdings = []
    for sym in ("RELIANCE", "HDFCBANK", "INFY", "ITC", "TCS", "SBIN"):
        inst = catalog.find_symbol(sym, "NSE_EQ")
        px = price_of(inst.key) if inst else None
        if not inst or px is None:
            continue
        qty = 10 * (1 + int(abs(_z("broker", sym)) * 4))
        holdings.append({"symbol": sym, "security_id": inst.security_id, "exchange": "NSE", "isin": inst.isin, "qty": float(qty),
                         "available": float(qty), "avg_cost": round(px * (1 - 0.08 * _z("broker-cost", sym)), 2), "key": inst.key})
    return {"holdings": holdings, "positions": [], "funds": {"available": 250000.0, "sod_limit": 250000.0, "utilised": 0.0,
                                                             "withdrawable": 250000.0, "collateral": 0.0}}


async def broker_snapshot(rest, configured: bool, demo: bool, catalog,
                          quote_fn: Callable[[list[str]], Awaitable[dict[str, float]]], now) -> dict:
    status, note = DataStatus.SIMULATED, "Simulated broker account (DEMO) - not your holdings"
    if demo:
        keys = [i.key for s in ("RELIANCE", "HDFCBANK", "INFY", "ITC", "TCS", "SBIN") if (i := catalog.find_symbol(s, "NSE_EQ"))]
        snap = demo_broker(catalog, (await quote_fn(keys)).get)
    elif not configured or rest is None:
        return {"available": False, "holdings": [], "positions": [], "funds": {}, "status": "UNAVAILABLE",
                "note": "Dhan credentials not configured", "as_of": now.isoformat()}
    else:
        async def get(path: str, parse, empty):
            try:
                return parse(await rest.call("GET", path)), None
            except Exception as exc:          # each endpoint on its own: an empty demat must not hide funds
                msg = str(exc)
                if "DH-1111" in msg or "No holdings" in msg:
                    return empty, None        # Dhan's answer for "you hold nothing": not an error
                return empty, f"{path}: {msg[:120]}"
        h, e1 = await get("/holdings", parse_holdings, [])
        p, e2 = await get("/positions", parse_positions, [])
        f, e3 = await get("/fundlimit", parse_funds, {})
        snap = {"holdings": h, "positions": p, "funds": f}
        errors = [e for e in (e1, e2, e3) if e]
        status = DataStatus.LIVE if len(errors) < 3 else DataStatus.UNAVAILABLE
        note = "Dhan read-only account endpoints" + (f" (partial: {'; '.join(errors)})" if errors else "")
        if not h and not errors:
            note += " - no holdings in your demat account"
        for h in snap["holdings"]:
            inst = next((i for i in (catalog.get(f"dhan:{h['exchange'] or 'NSE'}_EQ:{h['security_id']}"),) if i), None)
            h["key"] = inst.key if inst else None
    prices = await quote_fn([h["key"] for h in snap["holdings"] if h.get("key")])
    for h in snap["holdings"]:
        px = prices.get(h["key"]) if h.get("key") else None
        h["last"] = px
        h["value"] = px * h["qty"] if px is not None and h["qty"] else None
        h["pnl"] = (px - h["avg_cost"]) * h["qty"] if px is not None and h["avg_cost"] is not None and h["qty"] else None
    return {"available": True, **snap, "status": status.value, "note": note, "as_of": now.isoformat()}


FxFn = Callable[[], Awaitable[tuple[float | None, str]]]
