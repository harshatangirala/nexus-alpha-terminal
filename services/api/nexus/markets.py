"""Market pages (India / US / global overview), the index futures board and institutional holding flows.

Everything is composed from existing provider data, so status labels pass through unchanged:
DEMO values stay SIMULATED, LIVE values carry Dhan / FRED provenance, gaps stay N/A.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

from .contracts import DataStatus, Quote
from .demo import _z
from .options import INDEX_UNDERLYINGS, year_fraction
from .sessions import IST, session_info

MARKETS = {
    "IN": {"label": "India", "ribbon": ("NIFTY 50", "SENSEX", "BANK NIFTY", "INDIA VIX"), "universe": "IN_LARGECAP_CURATED"},
    "US": {"label": "United States", "ribbon": ("S&P 500", "NASDAQ", "DOW", "VIX"), "universe": "US_CURATED"},
    "GL": {"label": "Global assets", "ribbon": ("S&P 500", "NIFTY 50", "USD/INR", "GOLD", "BRENT", "US 10Y"), "universe": None},
}
EVALUABLE = {DataStatus.LIVE, DataStatus.SIMULATED, DataStatus.CLOSED, DataStatus.DELAYED}


def breadth(quotes: list[Quote]) -> dict:
    ok = [q for q in quotes if q.change_pct is not None and q.prov.status in EVALUABLE]
    adv = sum(1 for q in ok if q.change_pct > 0)
    dec = sum(1 for q in ok if q.change_pct < 0)
    return {"advancers": adv, "decliners": dec, "unchanged": len(ok) - adv - dec, "unavailable": len(quotes) - len(ok),
            "members": len(quotes), "ad_ratio": round(adv / dec, 3) if dec else None,
            "mean_change_pct": round(sum(q.change_pct for q in ok) / len(ok), 4) if ok else None}


async def overview(st: Any, market: str) -> dict:
    spec = MARKETS[market]
    ribbon = [r.model_dump(mode="json") for r in await st.macro.fill_ribbon(await st.provider.ribbon()) if r.label in spec["ribbon"]]
    out: dict = {"market": market, "label": spec["label"], "indices": ribbon}
    if spec["universe"]:
        insts = st.catalog.universe(spec["universe"])
        quotes = await st.provider.quotes([i.key for i in insts])
        ranked = sorted([q for q in quotes if q.change_pct is not None], key=lambda q: q.change_pct)
        out["breadth"] = breadth(quotes)
        out["leaders"] = [q.model_dump(mode="json") for q in ranked[::-1][:5]]
        out["laggards"] = [q.model_dump(mode="json") for q in ranked[:5]]
        out["session"] = session_info(market, st.clock()).model_dump()
        out["universe_note"] = "Breadth and leaders over the curated universe (not official index membership)"
    if market == "IN":
        out["sectors"] = [s.model_dump(mode="json") for s in await st.provider.sectors()]
    if market == "GL":
        out["macro"] = [m.model_dump(mode="json") for m in await st.macro.fill_macro(await st.provider.macro())]
        curve = await st.macro.curve()
        out["curve"] = {"spreads": curve.get("spreads", {}), "as_of": curve.get("as_of"), "status": curve["prov"]["status"]}
    return out


# ----------------------------------------------------------------- futures
def monthly_expiries(weekday: int, today: date, n: int = 3) -> list[date]:
    """Last given weekday of this and the next months (holidays ignored) - fallback without the master."""
    out, y, m = [], today.year, today.month
    while len(out) < n:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        while d.weekday() != weekday:
            d -= timedelta(days=1)
        if d >= today:
            out.append(d)
        y, m = nxt.year, nxt.month
    return out


async def futures_board(st: Any, key: str, rate: float) -> dict:
    spec = INDEX_UNDERLYINGS[key]
    now: datetime = st.clock()
    today = now.astimezone(IST).date()
    (spot_q,) = await st.provider.quotes([key])
    spot = spot_q.last
    demo = st.settings.mode.value == "DEMO"
    master = [c for c in st.catalog.future_expiries(spec.symbol) if c["expiry"] >= today.isoformat()][:3]
    source = "Dhan instrument master" if master else "calendar rule (master not loaded; verify before use)"
    contracts = master or ([{"expiry": d.isoformat(), "key": None, "lot": spec.default_lot}
                            for d in monthly_expiries(spec.monthly_weekday, today)] if demo else [])
    quotes = {}
    if not demo and contracts:
        quotes = {q.key: q for q in await st.provider.quotes([c["key"] for c in contracts if c["key"]])}
    rows = []
    for c in contracts:
        exp = date.fromisoformat(c["expiry"])
        t = year_fraction(now, exp)
        fair = spot * math.exp((rate - spec.div_yield) * t) if spot else None
        if demo:
            price = fair * (1 + 0.0006 * _z(spec.symbol, c["expiry"], today)) if fair else None
            q_status, vol = DataStatus.SIMULATED, None
        else:
            q = quotes.get(c["key"])
            price, q_status, vol = (q.last, q.prov.status, q.volume) if q else (None, DataStatus.UNAVAILABLE, None)
        basis = price - spot if price and spot else None
        rows.append({
            "expiry": c["expiry"], "key": c["key"], "days": round(t * 365, 2), "price": round(price, 2) if price else None,
            "fair": round(fair, 2) if fair else None, "basis": round(basis, 2) if basis is not None else None,
            "basis_pct": round(basis / spot * 100, 4) if basis is not None else None,
            "carry_pct": round(math.log(price / spot) / t * 100, 3) if price and spot and t > 1 / 365 else None,
            "mispricing_bps": round((price / fair - 1) * 1e4, 1) if price and fair else None,
            "lot": c["lot"], "contract_value": round(price * c["lot"], 0) if price and c["lot"] else None,
            "volume": vol, "status": q_status.value})
    spreads = [{"near": a["expiry"], "far": b["expiry"], "spread": round(b["price"] - a["price"], 2)}
               for a, b in zip(rows, rows[1:]) if a["price"] and b["price"]]
    return {"underlying": key, "symbol": spec.symbol, "spot": spot, "spot_status": spot_q.prov.status.value,
            "contracts": rows, "calendar_spreads": spreads, "contract_source": source,
            "assumptions": {"rate": rate, "dividend_yield": spec.div_yield, "model": "F = S·exp((r − q)·T), T = ACT/365 to 15:30 IST"},
            "note": "Simulated futures around the simulated index - not market data" if demo else
                    "Futures quotes from Dhan; fair value uses the stated r and q assumptions"}


# ------------------------------------------------------------ holding flows
async def holding_flows(st: Any) -> dict:
    rows, prov_status, note = [], None, None
    for inst in st.catalog.universe("IN_LARGECAP_CURATED"):
        data, prov = await st.provider.company(inst.key)
        prov_status, note = prov.status.value, prov.note
        shp = (data or {}).get("SHP") or {}
        if not shp:
            continue
        num = lambda k: (float(shp[k]) if isinstance(shp.get(k), (int, float)) else None)  # noqa: E731
        rows.append({"key": inst.key, "symbol": inst.symbol, "sector": inst.sector or "Other",
                     "fii": num("FII_HOLDING"), "dii": num("DII_HOLDING"), "promoter": num("PROMOTER_HOLDING"),
                     "d_fii": num("CHANGE_IN_FII_HOLDING"), "d_dii": num("CHANGE_IN_DII_HOLDING"),
                     "period": shp.get("REPORTING_PERIOD")})
    sectors: dict[str, list[dict]] = {}
    for r in rows:
        sectors.setdefault(r["sector"], []).append(r)
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    sector_rows = [{"sector": s, "members": len(v), "d_fii": mean([x["d_fii"] for x in v if x["d_fii"] is not None]),
                    "d_dii": mean([x["d_dii"] for x in v if x["d_dii"] is not None])} for s, v in sorted(sectors.items())]
    with_fii = [r for r in rows if r["d_fii"] is not None]
    return {"rows": rows, "sectors": sector_rows, "covered": len(rows), "members": len(st.catalog.universe("IN_LARGECAP_CURATED")),
            "fii_added": sorted(with_fii, key=lambda r: -r["d_fii"])[:8], "fii_cut": sorted(with_fii, key=lambda r: r["d_fii"])[:8],
            "status": prov_status, "note": note,
            "basis": "Quarterly shareholding changes (percentage points, QoQ) from company filings - not daily FII/DII flows. "
                     "Daily exchange flow data has no licensed source configured."}
