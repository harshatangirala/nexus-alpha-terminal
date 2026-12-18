"""End-of-day reconciliation of the paper ledger (2026-12-18 review, methods triage).

A live desk reconciles its own books against the broker's drop copy. A paper fund has no broker, so the independent
copy is the append-only fills table: replaying every fill from the corpus must reproduce the book's cash, its charges
and every leg's quantity, average price and realised P&L. A break means a bug (a fill applied twice, a restart that
lost state, a write that half-committed), and the track record cannot be trusted until it is explained.

The SHA-256 chain over the fills (each link hashes the previous head and one fill's canonical fields) makes the record
tamper-evident: changing, deleting or inserting any past fill changes every later head. The head is stored each day.
Pure: no broker, no network, no clock.
"""
from __future__ import annotations

import hashlib
import json

PREMIUM_PRODUCTS = ("CNC", "OPT")
TOL_INR = 0.05                     # rupees: the book stores cash to 4 places and fills to 4 places


def replay(fills: list[dict], corpus: float) -> dict:
    """Cash, charges and legs rebuilt from fills (oldest first) with the book's own accounting: premium products move
    cash by the traded value, the others by realised P&L; every fill pays its stored charges."""
    cash, charges = float(corpus), 0.0
    legs: dict[tuple, dict] = {}
    for f in fills:
        k = (int(f["trade_id"]), f["key"])
        lg = legs.setdefault(k, {"qty": 0, "avg": 0.0, "realized": 0.0, "charges": 0.0, "product": f["product"]})
        qty, px = int(f["qty"]), float(f["price"])
        signed = qty if f["side"] == "buy" else -qty
        realized = 0.0
        if lg["qty"] == 0 or (lg["qty"] > 0) == (signed > 0):
            tot = lg["qty"] + signed
            lg["avg"] = (lg["avg"] * abs(lg["qty"]) + px * qty) / abs(tot)
            lg["qty"] = tot
        else:
            d = 1 if lg["qty"] > 0 else -1
            n = min(qty, abs(lg["qty"]))
            realized = (px - lg["avg"]) * n * d
            lg["realized"] += realized
            lg["qty"] -= d * n
            rest = qty - n
            if rest:
                lg["qty"] = rest if signed > 0 else -rest
                lg["avg"] = px
        if f["product"] in PREMIUM_PRODUCTS:
            cash -= signed * px
        else:
            cash += realized
        c = float(f.get("charges") or 0.0)
        cash -= c
        charges += c
        lg["charges"] += c
    return {"cash": cash, "charges": charges, "legs": legs, "n_fills": len(fills)}


def chain(fills: list[dict], head: str = "") -> str:
    """Hash chain over fills (oldest first): h_i = sha256(h_{i-1} | id | ts | trade | key | side | qty | price | charges)."""
    h = head
    for f in fills:
        row = json.dumps([f["id"], round(float(f["ts"]), 3), f["trade_id"], f["key"], f["side"], int(f["qty"]),
                          round(float(f["price"]), 4), round(float(f.get("charges") or 0.0), 4)], separators=(",", ":"))
        h = hashlib.sha256((h + "|" + row).encode("utf-8")).hexdigest()
    return h


def reconcile(fills: list[dict], legs_rows: list[dict], cash: float, charges_total: float, corpus: float) -> dict:
    """Compare the replay with the book. legs_rows: {trade_id, key, qty, avg, realized, charges} as stored."""
    rp = replay(fills, corpus)
    breaks = []
    seen = set()
    for r in legs_rows:
        k = (int(r["trade_id"]), r["key"])
        seen.add(k)
        x = rp["legs"].get(k)
        if x is None:
            if r["qty"] or abs(r["realized"] or 0.0) > TOL_INR:
                breaks.append({"leg": f"{k[0]}:{k[1]}", "what": "stored leg has no fills"})
            continue
        if int(r["qty"]) != int(x["qty"]):
            breaks.append({"leg": f"{k[0]}:{k[1]}", "what": f"qty {r['qty']} vs replay {x['qty']}"})
        if abs(float(r["realized"] or 0.0) - x["realized"]) > TOL_INR:
            breaks.append({"leg": f"{k[0]}:{k[1]}", "what": f"realised {r['realized']:.2f} vs replay {x['realized']:.2f}"})
        if x["qty"] and abs(float(r["avg"] or 0.0) - x["avg"]) > 1e-3 * max(1.0, abs(x["avg"])):
            breaks.append({"leg": f"{k[0]}:{k[1]}", "what": f"avg {r['avg']:.4f} vs replay {x['avg']:.4f}"})
    for k, x in rp["legs"].items():
        if k not in seen and x["qty"]:
            breaks.append({"leg": f"{k[0]}:{k[1]}", "what": "replay has an open leg the book does not"})
    cash_diff = float(cash) - rp["cash"]
    chg_diff = float(charges_total) - rp["charges"]
    tol = TOL_INR * max(1, len(fills)) ** 0.5            # rounding of stored prices and cash accumulates like a random walk
    ok = abs(cash_diff) <= tol and abs(chg_diff) <= tol and not breaks
    return {"ok": bool(ok), "n_fills": rp["n_fills"], "cash_book": round(float(cash), 2), "cash_replay": round(rp["cash"], 2),
            "cash_diff": round(cash_diff, 4), "charges_diff": round(chg_diff, 4), "breaks": breaks[:50], "n_breaks": len(breaks),
            "head": chain(fills)}
