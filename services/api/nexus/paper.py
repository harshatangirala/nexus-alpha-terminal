"""Paper trading: simulated orders filled against NEXUS quotes. Nothing here reaches a broker.

This module deliberately imports nothing from ``nexus.dhan`` (a test enforces it). Rules:
* Cash account in INR, long only (no short sales), INR instruments only in this build.
* MARKET fills at once on a fresh evaluable quote (LIVE or SIMULATED, not stale) at last x (1 +/- slippage).
* LIMIT fills when the quote reaches the limit, at the better of limit and last. STOP triggers at the stop and
  then fills like a market order. Open orders are checked on every quote of their instrument.
* Fees = notional x fee bps. Cash and holdings are re-checked at fill time; a fill that cannot be paid for or
  delivered is rejected with the reason. LIVE quotes outside the regular session are not fillable.
"""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Awaitable, Callable

from .contracts import DataStatus, Quote
from .portfolio import Txn, fifo
from .sessions import is_regular_open
from .storage import Database

START_CASH = Decimal("1000000")
SLIPPAGE_BPS, FEE_BPS = Decimal("5"), Decimal("3")
PAISE = Decimal("0.01")


class PaperError(ValueError):
    pass


class PaperEngine:
    def __init__(self, db: Database, catalog, clock: Callable[[], datetime],
                 quotes: Callable[[list[str]], Awaitable[list[Quote]]], stale_after_s: float) -> None:
        self.db, self.catalog, self.clock, self._quotes, self.stale_after_s = db, catalog, clock, quotes, stale_after_s

    # ---------------------------------------------------------- account
    def _filled(self) -> list[dict]:
        return [o for o in reversed(self.db.paper_orders("FILLED"))]

    def _book(self) -> tuple[Decimal, dict]:
        cash = START_CASH
        txns = []
        for o in self._filled():
            qty, px, fees = Decimal(o["qty"]), Decimal(o["fill_price"]), Decimal(o["fees"])
            cash += -(qty * px) - fees if o["side"] == "BUY" else qty * px - fees
            txns.append(Txn(id=o["id"], date=o["filled_at"], key=o["key"], kind=o["side"], qty=qty, price=px, fees=fees, currency="INR"))
        return cash, fifo(txns)

    async def account(self) -> dict:
        cash, pos = self._book()
        keys = [k for k, p in pos.items() if p["qty"] > 0]
        qs = {q.key: q for q in await self._quotes(keys)} if keys else {}
        rows, mv = [], Decimal(0)
        for k, p in pos.items():
            q = qs.get(k)
            last = Decimal(str(q.last)) if q and q.last is not None else None
            value = (p["qty"] * last) if last is not None and p["qty"] else None
            mv += value or 0
            inst = self.catalog.get(k)
            rows.append({"key": k, "symbol": inst.symbol if inst else k, "qty": str(p["qty"]), "avg_cost": str(p["avg_cost"].quantize(PAISE)) if p["avg_cost"] else None,
                         "last": float(last) if last is not None else None, "value": float(value) if value is not None else None,
                         "unrealised": float(value - p["cost"]) if value is not None else None, "realised": float(p["realised"])})
        equity = cash + mv
        return {"cash": float(cash), "market_value": float(mv), "equity": float(equity), "start_cash": float(START_CASH),
                "pnl": float(equity - START_CASH), "positions": [r for r in rows if r["qty"] != "0" or r["realised"]],
                "orders": self.db.paper_orders()[:100], "mode": "PAPER",
                "rules": f"Simulated fills: slippage {SLIPPAGE_BPS} bps, fees {FEE_BPS} bps, long-only, INR instruments. No broker is involved."}

    # ----------------------------------------------------------- orders
    async def submit(self, key: str, side: str, otype: str, qty: Any, limit: Any = None, stop: Any = None, note: str | None = None) -> dict:
        inst = self.catalog.get(key)
        if inst is None:
            raise PaperError("unknown instrument")
        if inst.currency != "INR":
            raise PaperError("paper trading supports INR instruments in this build")
        if side not in ("BUY", "SELL") or otype not in ("MARKET", "LIMIT", "STOP"):
            raise PaperError("side must be BUY/SELL and type MARKET/LIMIT/STOP")
        try:
            q = Decimal(str(qty))
        except Exception:
            raise PaperError("qty must be a number") from None
        if q <= 0 or q != q.to_integral_value():
            raise PaperError("qty must be a positive whole number")
        lim = Decimal(str(limit)) if limit not in (None, "") else None
        stp = Decimal(str(stop)) if stop not in (None, "") else None
        if otype == "LIMIT" and (lim is None or lim <= 0):
            raise PaperError("a limit order needs a positive limit price")
        if otype == "STOP" and (stp is None or stp <= 0):
            raise PaperError("a stop order needs a positive stop price")
        oid = self.db.add_paper_order({"created_at": self.clock().isoformat(), "key": key, "side": side, "type": otype, "qty": str(q),
                                       "limit_price": str(lim) if lim else None, "stop_price": str(stp) if stp else None,
                                       "status": "OPEN", "note": note})
        (quote,) = await self._quotes([key])
        await self._try(oid, quote, market_now=otype == "MARKET")
        return next(o for o in self.db.paper_orders() if o["id"] == oid)

    def cancel(self, oid: int) -> bool:
        if any(o["id"] == oid for o in self.db.paper_orders("OPEN")):
            self.db.update_paper_order(oid, status="CANCELLED")
            return True
        return False

    async def on_quote(self, q: Quote) -> None:
        for o in self.db.paper_orders("OPEN"):
            if o["key"] == q.key:
                await self._try(o["id"], q)

    # ------------------------------------------------------------- fills
    def _fillable(self, q: Quote) -> str | None:
        now = self.clock()
        if q.last is None or q.prov.status not in (DataStatus.LIVE, DataStatus.SIMULATED):
            return f"no fillable quote ({q.prov.status.value})"
        if (now - q.prov.observed_at).total_seconds() > self.stale_after_s:
            return "quote is stale"
        if q.prov.status is DataStatus.LIVE and not is_regular_open("IN", now):
            return "market closed"
        return None

    async def _try(self, oid: int, q: Quote, market_now: bool = False) -> None:
        o = next((x for x in self.db.paper_orders("OPEN") if x["id"] == oid), None)
        if o is None:
            return
        why = self._fillable(q)
        if why:
            if market_now:
                self.db.update_paper_order(oid, status="REJECTED", reason=why)
            return
        last, side = Decimal(str(q.last)), o["side"]
        slip = (1 + SLIPPAGE_BPS / 10000) if side == "BUY" else (1 - SLIPPAGE_BPS / 10000)
        if o["type"] == "MARKET":
            px = last * slip
        elif o["type"] == "LIMIT":
            lim = Decimal(o["limit_price"])
            if (side == "BUY" and last > lim) or (side == "SELL" and last < lim):
                return
            px = min(lim, last) if side == "BUY" else max(lim, last)
        else:
            stp = Decimal(o["stop_price"])
            if (side == "BUY" and last < stp) or (side == "SELL" and last > stp):
                return
            px = last * slip
        px = px.quantize(PAISE, ROUND_HALF_UP)
        qty = Decimal(o["qty"])
        fees = (qty * px * FEE_BPS / 10000).quantize(PAISE, ROUND_HALF_UP)
        cash, pos = self._book()
        if side == "BUY" and qty * px + fees > cash:
            self.db.update_paper_order(oid, status="REJECTED", reason="insufficient paper cash")
            return
        if side == "SELL" and qty > pos.get(o["key"], {}).get("qty", Decimal(0)):
            self.db.update_paper_order(oid, status="REJECTED", reason="cannot sell more than held (no short selling)")
            return
        self.db.update_paper_order(oid, status="FILLED", filled_at=self.clock().isoformat(), fill_price=str(px), fees=str(fees))
