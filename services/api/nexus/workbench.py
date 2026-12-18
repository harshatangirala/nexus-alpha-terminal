"""Stage 3 services: portfolio summaries, risk, quant lab and backtests on provider daily data.

Daily candles come from the provider (DEMO simulated, LIVE Dhan). DEMO generation is CPU-bound, so
instruments are fetched one at a time with a yield in between (ADR-007). Results carry the data status
of their inputs; simulated inputs are labelled and must not be used as research evidence.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from . import backtest as bt
from .portfolio import KINDS, PortfolioError, Txn, broker_snapshot, dec, fifo, twr, xirr
from .providers import DemoProvider
from .quant import MAX_SERIES, quant_report
from .risk import portfolio_risk

BENCH = {"INR": "dhan:IDX_I:13", "USD": "demo:GLOBAL:SPX"}


def _iso(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


async def daily_closes(st: Any, keys: list[str], days: int = 400) -> tuple[dict[str, tuple[list[str], list[float]]], dict]:
    """key -> (dates, closes) plus the input statuses (for labelling results)."""
    out, statuses = {}, {}
    demo = isinstance(st.provider, DemoProvider)
    for k in dict.fromkeys(keys):
        series = await st.provider.candles(k, "D", days)
        statuses[k] = series.prov.status.value
        if series.candles:
            out[k] = ([_iso(c.t) for c in series.candles], [c.c for c in series.candles])
        if demo:
            await asyncio.sleep(0)
    return out, statuses


def data_label(statuses: dict) -> dict:
    vals = set(statuses.values())
    sim = "SIMULATED" in vals
    return {"status": "SIMULATED" if sim else ("UNAVAILABLE" if vals == {"UNAVAILABLE"} else "CLOSED"),
            "note": ("Simulated daily data (DEMO) - for exercising the tools only, never as research evidence" if sim
                     else "Daily candles from the data provider; adjustment status as reported by the source")}


async def fx_usdinr(st: Any) -> tuple[float | None, str]:
    if isinstance(st.provider, DemoProvider):
        (q,) = await st.provider.quotes(["demo:MACRO:USDINR"])
        return q.last, "simulated USD/INR"
    hit = await st.macro.latest("DEXINUS")
    return (hit[1], f"FRED DEXINUS {hit[0]}") if hit else (None, "USD/INR unavailable (set FRED_API_KEY)")


def to_txns(rows: list[dict]) -> list[Txn]:
    return [Txn(id=r["id"], date=r["date"], key=r["key"], kind=r["kind"], qty=Decimal(r["qty"]), price=Decimal(r["price"]),
                fees=Decimal(r["fees"]), currency=r["currency"], note=r.get("note")) for r in rows]


def validate_txn(st: Any, pid: int, body: dict) -> dict:
    inst = st.catalog.get(body["key"])
    if inst is None:
        raise PortfolioError("unknown instrument")
    if body["kind"] not in KINDS:
        raise PortfolioError(f"kind must be one of {KINDS}")
    try:
        date.fromisoformat(body["date"])
    except ValueError:
        raise PortfolioError("date must be YYYY-MM-DD") from None
    qty, price, fees = dec(body.get("qty", 0), "qty"), dec(body["price"], "price"), dec(body.get("fees", 0), "fees")
    if body["kind"] != "DIVIDEND" and (qty <= 0 or price <= 0):
        raise PortfolioError("qty and price must be positive")
    if fees < 0 or (body["kind"] == "DIVIDEND" and price <= 0):
        raise PortfolioError("fees cannot be negative; a dividend needs a positive amount")
    row = {"date": body["date"], "key": inst.key, "kind": body["kind"], "qty": str(qty), "price": str(price), "fees": str(fees),
           "currency": inst.currency, "note": body.get("note")}
    fifo(to_txns(st.db.transactions(pid)) + [Txn(id=10**12, **{**row, "qty": qty, "price": price, "fees": fees})])  # raises if oversold
    return row


async def portfolio_summary(st: Any, pid: int) -> dict:
    txns = to_txns(st.db.transactions(pid))
    pos = fifo(txns)
    keys = [k for k, p in pos.items() if p["qty"] > 0]
    quotes = {q.key: q for q in await st.provider.quotes(keys)} if keys else {}
    fx, fx_note = await fx_usdinr(st)
    rate = {"INR": 1.0, "USD": fx}
    rows, total_v, total_cost, unpriced = [], 0.0, 0.0, []
    for k, p in pos.items():
        inst = st.catalog.get(k)
        q = quotes.get(k)
        f = rate.get(p["currency"])
        last = q.last if q else None
        value = float(p["qty"]) * last * f if last is not None and f else None
        cost = float(p["cost"]) * f if f else None
        if p["qty"] > 0 and value is None:
            unpriced.append(inst.symbol if inst else k)
        if value is not None:
            total_v += value
            total_cost += cost or 0.0
        rows.append({"key": k, "symbol": inst.symbol if inst else k, "sector": inst.sector if inst else None, "currency": p["currency"],
                     "qty": str(p["qty"]), "avg_cost": str(round(p["avg_cost"], 4)) if p["avg_cost"] is not None else None,
                     "last": last, "value_base": value, "cost_base": cost,
                     "unrealised_base": (value - cost) if value is not None and cost is not None else None,
                     "realised": str(round(p["realised"], 2)), "dividends": str(round(p["dividends"], 2)),
                     "day_change_pct": q.change_pct if q else None, "status": q.prov.status.value if q else "UNAVAILABLE"})
    for r in rows:
        r["weight"] = r["value_base"] / total_v if r["value_base"] and total_v else None
    flows = []
    for t in txns:
        f = rate.get(t.currency) or 0.0
        amt = float(t.qty * t.price) * f if t.kind != "DIVIDEND" else float(t.price) * f
        flows.append((date.fromisoformat(t.date), (-amt - float(t.fees) * f) if t.kind == "BUY" else (amt - float(t.fees) * f)))
    today = st.clock().date()
    irr = xirr(flows + [(today, total_v)]) if total_v and not unpriced else None
    tw = None
    if keys and not unpriced:
        closes, _s = await daily_closes(st, list(pos), 1500)
        tw = twr(txns, closes, {k: v for k, v in rate.items() if v}, today.isoformat())
    realised = sum(float(Decimal(r["realised"]) + Decimal(r["dividends"])) * (rate.get(r["currency"]) or 0) for r in rows)
    return {"id": pid, "positions": rows, "value_base": total_v, "cost_base": total_cost, "unrealised_base": total_v - total_cost,
            "realised_base": realised, "xirr": irr, "twr": tw, "fx": {"USDINR": fx, "note": fx_note}, "unpriced": unpriced,
            "base_currency": "INR", "transactions": st.db.transactions(pid),
            "notes": ["FIFO lots; fees in cost and proceeds; dividends are income",
                      "USD positions convert at the current USD/INR (also inside TWR)",
                      "XIRR/TWR are omitted while any position has no price"]}


async def risk_for(st: Any, pid: int) -> dict:
    s = await portfolio_summary(st, pid)
    values = {p["key"]: p["value_base"] for p in s["positions"] if p["value_base"]}
    if not values:
        return {"available": False, "note": "No priced positions in this portfolio"}
    keys = list(values)
    bench = BENCH["INR"]
    closes, statuses = await daily_closes(st, keys + [bench], 400)
    meta = {p["key"]: {"symbol": p["symbol"], "sector": p["sector"], "currency": p["currency"]} for p in s["positions"]}
    res = portfolio_risk(values, {k: closes[k] for k in keys if k in closes}, closes.get(bench), meta)
    return {**res, "benchmark": "NIFTY 50", "data": data_label(statuses), "portfolio_value": s["value_base"]}


async def quant_for(st: Any, keys: list[str], bench: str | None) -> dict:
    keys = list(dict.fromkeys(keys))[:MAX_SERIES]
    closes, statuses = await daily_closes(st, keys + ([bench] if bench else []), 500)
    labels = {k: (st.catalog.get(k).symbol if st.catalog.get(k) else k) for k in closes}
    res = await asyncio.to_thread(quant_report, closes, labels, bench if bench in closes else None)
    return {**res, "data": data_label(statuses)}


async def backtest_for(st: Any, body: dict) -> dict:
    series = await st.provider.candles(body["key"], "D", int(body.get("days", 1200)))
    cs = series.candles
    if len(cs) < 60:
        return {"available": False, "note": series.prov.note or "Need at least 60 daily bars"}
    dates = [_iso(c.t) for c in cs]
    res = await asyncio.to_thread(bt.run, dates, [c.o for c in cs], [c.h for c in cs], [c.l for c in cs], [c.c for c in cs],
                                  body["strategy"], body.get("params"), float(body.get("cost_bps", 10)),
                                  float(body.get("slippage_bps", 5)), bool(body.get("walk_forward", False)))
    inst = st.catalog.get(body["key"])
    return {"available": True, "key": body["key"], "symbol": inst.symbol if inst else body["key"], **res,
            "data": data_label({body["key"]: series.prov.status.value}), "adjusted": series.adjusted}


async def broker_for(st: Any) -> dict:
    async def quote_fn(keys: list[str]) -> dict[str, float]:
        return {q.key: q.last for q in await st.provider.quotes(keys) if q.last is not None} if keys else {}
    rest = getattr(st.provider, "rest", None)
    return await broker_snapshot(rest, st.settings.dhan_configured, isinstance(st.provider, DemoProvider), st.catalog,
                                 quote_fn, st.clock())
