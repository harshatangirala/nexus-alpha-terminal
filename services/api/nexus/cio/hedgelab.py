"""Hedge selection under path stress (idea #47).

Candidate hedges for the live book, sized to its beta-weighted delta and rounded to whole lots:
NIFTY futures (beta hedge), BANKNIFTY futures (minimum-variance ratio on the book's own returns), NIFTY ATM puts,
4% out-of-the-money puts, an ATM / -5% put spread and a -3% / +3% collar (calls instead of puts for a net-short book).

Each is replayed on ordered daily paths, not a single end-of-horizon shock: gap down, grind lower, crash and rebound,
a correlation break (the book falls 1.6x its beta), a rotation (NIFTY up while the book falls), a rally and a flat
volatility crush. The book is revalued with the fund's own engine (masterai.risk.scenario_pnl: stocks move beta x index
x the path's beta multiplier, options by Black-Scholes with IV moved by the relative India VIX change). Hedge legs:
futures move with the index at constant basis and pay or receive variation margin every day; options are bought at the
ask and sold at the bid, revalued at the chain IV moved the same way (sticky strike), and closed at the end paying half
the quoted spread again. Charges follow the contract-note model; margins follow masterai.costs.

The result is a comparison, not advice. The fund's own hedger stays the index-futures beta band.
"""
from __future__ import annotations

import math

import numpy as np

from ..masterai import quantlib as Q
from ..masterai import risk as R
from ..masterai.costs import breakdown, future_margin, short_option_margin

YEAR = 365.0
SCENARIOS: list[tuple[str, str, list[tuple[float, float, float]]]] = [
    # (id, label, daily steps of (NIFTY return, India VIX change in points, book beta multiplier))
    ("gap", "Gap down -3%", [(-0.03, 4.0, 1.0)]),
    ("grind", "Grind lower: 5 x -1%", [(-0.01, 0.8, 1.0)] * 5),
    ("crash", "Crash -6% then +3%", [(-0.06, 8.0, 1.0), (0.03, -3.0, 1.0)]),
    ("corr", "Correlation break: book falls 1.6x beta on -2%", [(-0.02, 2.0, 1.6)]),
    ("rotation", "Rotation: NIFTY +2%, book down", [(0.02, -0.5, -0.5)]),
    ("rally", "Rally: +2% then +1.5%", [(0.02, -1.5, 1.0), (0.015, -1.0, 1.0)]),
    ("crush", "Flat, vol crush: 5 days", [(0.0, -0.6, 1.0)] * 5),
]


def beta_delta(legs: list[dict], spots: dict[str, float], betas: dict[str, float], now: float, r: float, q_of) -> float:
    """Beta-weighted rupee delta of the book (index legs beta 1 unless betas says otherwise)."""
    tot = 0.0
    for lg in legs:
        u = lg["inst"]["und"]
        s = spots.get(u)
        if not s:
            continue
        k = lg["inst"]["kind"]
        if k in ("CE", "PE"):
            iv = R.leg_iv(lg)
            if iv is None:
                continue
            t = max(lg["inst"].get("exp_ts", now) - now, 0.0) / (YEAR * 86400)
            g = Q.option_greeks(k, s, lg["inst"]["strike"], max(t, 1e-6), r, q_of(lg), iv)
            d = g.delta * lg["qty"] * s if g else 0.0
        else:
            d = lg["qty"] * s * lg.get("basis_ratio", 1.0)
        tot += betas.get(u, 1.0) * d
    return tot


def _px(side: dict | None, buy: bool) -> tuple[float | None, str]:
    if not side:
        return None, "no quote"
    b, a, ltp = side.get("bid"), side.get("ask"), side.get("ltp")
    if buy:
        if a and (not b or a <= b * 1.5 + 1.0):
            return float(a), "ask"
        return (round(float(ltp) * 1.01, 2), "last +1% (no usable ask)") if ltp else (None, "no quote")
    if b and (not a or a <= b * 1.5 + 1.0):
        return float(b), "bid"
    return (round(float(ltp) * 0.99, 2), "last -1% (no usable bid)") if ltp else (None, "no quote")


def _nearest(rows: list, target: float):
    return min(rows, key=lambda x: abs(x[0] - target)) if rows else None


def _opt_leg(rows, strike_target: float, right: str, qty: int, chain: dict, r: float, q: float, spot: float) -> dict | None:
    row = _nearest([x for x in rows if (x[1] if right == "CE" else x[2])], strike_target)
    if row is None:
        return None
    side = row[1] if right == "CE" else row[2]
    px, src = _px(side, qty > 0)
    if px is None:
        return None
    T = max(chain["exp_ts"] - chain["now"], 0.0) / (YEAR * 86400)
    iv = (side.get("iv") or 0) / 100.0 if side.get("iv") and (side.get("vol") or 0) > 0 else None
    if iv is None:
        b, a = side.get("bid"), side.get("ask")
        mid = (b + a) / 2 if b and a and a >= b else side.get("ltp")
        from ..options import implied_vol
        iv = implied_vol(float(mid), spot, row[0], max(T, 1e-6), r, q, "C" if right == "CE" else "P") if mid else None
    if not iv:
        return None
    return {"type": right, "und": "NIFTY", "strike": float(row[0]), "qty": int(qty), "entry": float(px), "src": src, "iv": float(iv),
            "exp_ts": chain["exp_ts"], "exp": chain["exp"], "bid": side.get("bid"), "ask": side.get("ask"), "oi": side.get("oi"),
            "vol": side.get("vol"), "bq": side.get("bq"), "aq": side.get("aq")}


def build_hedges(bdelta: float, mkts: dict, book_ret: np.ndarray | None, ret_scale: float, r: float, q: float) -> list[dict]:
    hedges: list[dict] = [{"id": "none", "label": "No hedge", "legs": [], "notes": []}]
    sgn = 1 if bdelta >= 0 else -1
    N = mkts.get("NIFTY") or {}
    if N.get("fut"):
        F, lot = float(N["fut"]["price"]), int(N["fut"]["lot"])
        exact = abs(bdelta) / (F * lot)
        k = int(round(exact))
        notes = []
        if k == 0 and abs(bdelta) > 0:
            k = 1
            notes.append(f"the book's beta is {exact:.2f} of one lot: one lot over-hedges it {1 / exact:.1f}x" if exact > 0 else "")
        hedges.append({"id": "nifty_fut", "label": f"Short {k} NIFTY futures lot{'s' if k != 1 else ''}" if sgn > 0 else
                       f"Long {k} NIFTY futures lot{'s' if k != 1 else ''}", "notes": [n for n in notes if n],
                       "legs": [{"type": "FUT", "und": "NIFTY", "qty": -sgn * k * lot, "entry": F, "lot": lot, "beta": 1.0}]})
    B = mkts.get("BANKNIFTY") or {}
    if B.get("fut") and book_ret is not None and B.get("returns") is not None and len(B["returns"]) == len(book_ret):
        mv = Q.min_variance_hedge(book_ret, B["returns"])
        if mv and mv["h"] > 0:
            Fb, lb = float(B["fut"]["price"]), int(B["fut"]["lot"])
            k = int(round(mv["h"] * ret_scale / (Fb * lb)))
            if k >= 1:
                hedges.append({"id": "bank_fut", "label": f"{'Short' if sgn > 0 else 'Long'} {k} BANKNIFTY futures lot{'s' if k != 1 else ''}",
                               "notes": [f"minimum-variance ratio {mv['h']:.2f} on {mv['n']} days, removes {100 * mv['effectiveness']:.0f}% of book variance"],
                               "legs": [{"type": "FUT", "und": "BANKNIFTY", "qty": -sgn * k * lb, "entry": Fb, "lot": lb,
                                         "beta": float(B.get("beta_vs_nifty") or 1.0)}]})
    ch = N.get("chain")
    if ch and ch.get("rows") and N.get("spot"):
        S, lot = float(N["spot"]), int(N.get("lot") or 1)
        nl = max(1, int(round(abs(bdelta) / (S * lot)))) if bdelta else 0
        if nl:
            rows = ch["rows"]
            prot, writ = ("PE", "CE") if sgn > 0 else ("CE", "PE")
            m = 1 if sgn > 0 else -1                       # puts below spot for a long book, calls above for a short one
            specs = [("atm", f"{nl} lot{'s' if nl != 1 else ''} ATM {'puts' if sgn > 0 else 'calls'}", [(S, prot, nl)]),
                     ("otm", f"{nl} lot{'s' if nl != 1 else ''} 4% OTM {'puts' if sgn > 0 else 'calls'}", [(S * (1 - 0.04 * m), prot, nl)]),
                     ("spread", f"{'Put' if sgn > 0 else 'Call'} spread ATM / {'-' if sgn > 0 else '+'}5%", [(S, prot, nl), (S * (1 - 0.05 * m), prot, -nl)]),
                     ("collar", f"Collar {'-' if sgn > 0 else '+'}3% {'put' if sgn > 0 else 'call'} / {'+' if sgn > 0 else '-'}3% {'call' if sgn > 0 else 'put'}",
                      [(S * (1 - 0.03 * m), prot, nl), (S * (1 + 0.03 * m), writ, -nl)])]
            for sid, label, legs in specs:
                built = [_opt_leg(rows, k, right, n * lot, ch, r, q, S) for k, right, n in legs]
                if any(b is None for b in built):
                    hedges.append({"id": sid, "label": label, "legs": [], "notes": ["a leg has no usable quote in the cached chain"],
                                   "unavailable": True})
                    continue
                hedges.append({"id": sid, "label": f"{label} ({ch['exp']})", "legs": built, "notes": []})
    return hedges


def _opt_value(lg: dict, s: float, days: float, vix_rel: float, r: float, q: float, now: float) -> float:
    T = max(lg["exp_ts"] - now, 0.0) / (YEAR * 86400) - days / YEAR
    iv = max(0.01, lg["iv"] * (1 + R.VOL_BETA * vix_rel))
    return Q.option_value(lg["type"], s, lg["strike"], max(T, 1e-6), r, q, iv)


def costs_upfront(h: dict, spot: float) -> dict:
    prem = charges = margin = 0.0
    for lg in h["legs"]:
        q = abs(lg["qty"])
        side = "buy" if lg["qty"] > 0 else "sell"
        if lg["type"] == "FUT":
            charges += breakdown(side, q, lg["entry"], "futures")["total"]
            margin += future_margin(q * lg["entry"], index=True)
        else:
            prem += lg["qty"] * lg["entry"]
            charges += breakdown(side, q, lg["entry"], "options")["total"]
            if lg["qty"] < 0:
                margin += short_option_margin(lg["type"], spot, lg["strike"], q, index=True)
    return {"premium": round(prem, 2), "charges": round(charges, 2), "margin": round(margin, 2)}


def replay(book: dict, h: dict, steps: list[tuple[float, float, float]], mkts: dict, now: float, r: float, q_index: float,
           q_of, vix0: float) -> dict:
    """Book, hedge and net P&L along one path; cash = premium, charges and futures variation margin paid so far."""
    spots, betas, idx_unds = book["spots"], book["betas"], book["index_unds"]
    idx_beta = book.get("index_betas") or {}
    S0 = float((mkts.get("NIFTY") or {}).get("spot") or 0.0)
    up = costs_upfront(h, S0) if h["legs"] else {"premium": 0.0, "charges": 0.0, "margin": 0.0}
    cum, vix, days = 1.0, vix0, 0
    prev_fut = 0.0
    cash = -(up["premium"] + up["charges"])
    worst_net, cash_min = 0.0, cash
    out_steps = []
    b_pnl = h_pnl = 0.0
    for ret, dv, mult in steps:
        cum *= 1 + ret
        vix = max(5.0, vix + dv)
        days += 1
        rc = cum - 1
        vrel = vix / vix0 - 1 if vix0 else 0.0
        shocks = {}
        for u in spots:
            if u in idx_unds:                          # index legs: their index's beta to NIFTY, no path multiplier
                shocks[u] = float(idx_beta.get(u) or (mkts.get(u) or {}).get("beta_vs_nifty") or 1.0) * rc
            else:
                shocks[u] = betas.get(u, 1.0) * mult * rc
        b_pnl = R.scenario_pnl(book["legs"], spots, shocks, vrel, now, r, q_of, horizon_days=days)
        fut_mtm = opt_mtm = 0.0
        for lg in h["legs"]:
            if lg["type"] == "FUT":
                fut_mtm += lg["qty"] * lg["entry"] * lg.get("beta", 1.0) * rc
            else:
                opt_mtm += lg["qty"] * (_opt_value(lg, S0 * (1 + rc), days, vrel, r, q_index, now) - lg["entry"])
        cash += fut_mtm - prev_fut                     # variation margin settles daily
        prev_fut = fut_mtm
        h_pnl = fut_mtm + opt_mtm - up["charges"]
        net = b_pnl + h_pnl
        worst_net = min(worst_net, net)
        cash_min = min(cash_min, cash)
        out_steps.append({"day": days, "book": round(b_pnl, 0), "hedge": round(h_pnl, 0), "net": round(net, 0), "cash": round(cash, 0)})
    exit_cost = 0.0
    for lg in h["legs"]:                                # close the hedge at the end of the path
        q = abs(lg["qty"])
        side = "sell" if lg["qty"] > 0 else "buy"
        if lg["type"] == "FUT":
            exit_cost += breakdown(side, q, lg["entry"] * (1 + lg.get("beta", 1.0) * (cum - 1)), "futures")["total"]
        else:
            v = _opt_value(lg, S0 * cum, days, vix / vix0 - 1 if vix0 else 0.0, r, q_index, now)
            half = (lg["ask"] - lg["bid"]) / 2 if lg.get("ask") and lg.get("bid") and lg["ask"] >= lg["bid"] else 0.01 * v
            exit_cost += half * q + breakdown(side, q, max(v, 0.05), "options")["total"]
    h_final = h_pnl - exit_cost
    return {"book": round(b_pnl, 0), "hedge": round(h_final, 0), "net": round(b_pnl + h_final, 0), "worst_net": round(min(worst_net, b_pnl + h_final), 0),
            "cash_min": round(cash_min, 0), "steps": out_steps}


def lab(book: dict, mkts: dict, now: float, r: float, q_index: float, q_of, vix0: float | None) -> dict:
    vix0 = float(vix0 or 14.0)
    bd = beta_delta(book["legs"], book["spots"], book["betas"], now, r, q_of)
    hedges = build_hedges(bd, mkts, book.get("returns"), float(book.get("ret_scale") or 0.0), r, q_index)
    S0 = float((mkts.get("NIFTY") or {}).get("spot") or 0.0)
    rows = []
    for h in hedges:
        if h.get("unavailable"):
            rows.append({**h, "scen": {}, "upfront": None})
            continue
        sc = {sid: replay(book, h, steps, mkts, now, r, q_index, q_of, vix0) for sid, _l, steps in SCENARIOS}
        up = costs_upfront(h, S0) if h["legs"] else {"premium": 0.0, "charges": 0.0, "margin": 0.0}
        theta = 0.0
        for lg in h["legs"]:
            if lg["type"] != "FUT":
                theta += lg["qty"] * (_opt_value(lg, S0, 1, 0.0, r, q_index, now) - _opt_value(lg, S0, 0, 0.0, r, q_index, now))
        worst = min(v["worst_net"] for v in sc.values())
        rows.append({**h, "upfront": up, "theta_day": round(theta, 0), "scen": sc, "worst": worst,
                     "rally_cost": sc["rally"]["hedge"], "crush_cost": sc["crush"]["hedge"],
                     "cash_need": round(up["margin"] - min(v["cash_min"] for v in sc.values()), 0)})
    basis = []
    br = book.get("returns")
    for name in ("NIFTY", "BANKNIFTY"):
        m = mkts.get(name) or {}
        if br is None or m.get("returns") is None or len(m["returns"]) != len(br):
            continue
        mv = Q.min_variance_hedge(br, m["returns"])
        if mv:
            resid = mv["sigma_s"] * math.sqrt(max(0.0, 1 - mv["rho"] ** 2))
            basis.append({"index": name, "h": round(mv["h"], 3), "effectiveness": round(mv["effectiveness"], 3), "n": mv["n"],
                          "resid_sd": round(resid, 5), "resid_inr_day": round(resid * float(book.get("ret_scale") or 0.0), 0)})
    return {"beta_delta": round(bd, 0), "vix": vix0, "nifty": {k: (mkts.get("NIFTY") or {}).get(k) for k in ("spot", "lot")},
            "nifty_fut": (mkts.get("NIFTY") or {}).get("fut"), "expiry": ((mkts.get("NIFTY") or {}).get("chain") or {}).get("exp"),
            "hedges": rows, "scenarios": [{"id": s, "label": lab_, "steps": [list(x) for x in st]} for s, lab_, st in SCENARIOS],
            "basis": basis, "book_legs": len(book["legs"]), "ret_scale": book.get("ret_scale"),
            "assumptions": [
                "Stocks move beta x NIFTY x the path's beta multiplier; index legs move with their index (beta to NIFTY from history).",
                "Betas are the fund's own (the ones its beta hedger uses); the allocator tab regresses 250 sessions itself, so its "
                "net-beta figure differs.",
                "Option IVs move by the relative change in India VIX (sticky strike); puts often reprice higher than that in a crash.",
                "Futures keep today's basis and settle variation margin daily; cash shows premium, charges and margin calls so far.",
                "Option hedges are bought at the ask, sold at the bid and closed at the end paying half the quoted spread again.",
                "Lots are whole: a small book's beta may be a fraction of one NIFTY lot.",
            ]}
