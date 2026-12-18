"""Economy desk and global ticker.

Economy cards: the latest reading of each indicator (FRED / ALFRED; India series via OECD on FRED), its change, and
two or three lines on how such a move TENDS to affect Indian markets. The lines are textbook relationships with
thresholds written down here, not forecasts and not advice; every card shows its date so stale data is visible.
Ticker: live Dhan quotes (Indian indices, sector indices, India VIX, MCX front-month futures) plus global
end-of-day series from FRED (US indices, Nikkei, VIX, yields, dollar, FX, crude), each tagged with its source.
"""
from __future__ import annotations

import asyncio
import logging
import time as _time
from datetime import datetime, timedelta
from typing import Any

from .macro import apply_transform
from .sessions import IST

log = logging.getLogger(__name__)

CARDS = (  # sid, label, region, transform
    ("INDCPIALLMINMEI", "India CPI inflation (YoY)", "India", "yoy"),
    ("INDIRLTLT01STM", "India 10-year bond yield", "India", "level"),
    ("DEXINUS", "USD/INR", "India", "level"),
    ("DCOILBRENTEU", "Brent crude (USD/bbl)", "Global", "level"),
    ("DTWEXBGS", "US dollar index (broad)", "Global", "level"),
    ("VIXCLS", "US VIX", "Global", "level"),
    ("SP500", "S&P 500", "Global", "level"),
    ("NIKKEI225", "Nikkei 225", "Global", "level"),
    ("DGS10", "US 10-year yield", "US", "level"),
    ("DGS2", "US 2-year yield", "US", "level"),
    ("T10Y2Y", "US curve: 10y minus 2y", "US", "level"),
    ("DFF", "Fed funds rate", "US", "level"),
    ("CPILFESL", "US core CPI (YoY)", "US", "yoy"),
    ("UNRATE", "US unemployment rate", "US", "level"),
    ("PAYEMS", "US payrolls (monthly change, k)", "US", "diff"),
    ("GDPC1", "US real GDP (YoY)", "US", "yoy"),
)
INDIA_TICKER = (("NIFTY 50", 13), ("SENSEX", 51), ("BANK NIFTY", 25), ("FIN NIFTY", 27), ("MIDCAP SELECT", 442),
                ("NIFTY NEXT 50", 38), ("MIDCAP 100", 37), ("SMALLCAP 100", 5), ("NIFTY IT", 29), ("NIFTY AUTO", 14),
                ("NIFTY PHARMA", 32), ("NIFTY FMCG", 28), ("NIFTY METAL", 31), ("NIFTY ENERGY", 42), ("NIFTY REALTY", 34),
                ("PSU BANK", 33), ("INDIA VIX", 21))
MCX_TICKER = (("GOLD (MCX)", "GOLD"), ("SILVER (MCX)", "SILVER"), ("CRUDE (MCX)", "CRUDEOIL"), ("NAT GAS (MCX)", "NATURALGAS"),
              ("COPPER (MCX)", "COPPER"))
GLOBAL_TICKER = (("S&P 500", "SP500", ""), ("NASDAQ", "NASDAQCOM", ""), ("DOW", "DJIA", ""), ("NIKKEI 225", "NIKKEI225", ""),
                 ("US VIX", "VIXCLS", ""), ("US 10Y", "DGS10", "%"), ("US 2Y", "DGS2", "%"), ("DOLLAR IDX", "DTWEXBGS", ""),
                 ("USD/INR", "DEXINUS", ""), ("BRENT", "DCOILBRENTEU", "$"), ("WTI", "DCOILWTICO", "$"))
RULE_NOTE = "Rule-of-thumb relationships: they describe how such moves have tended to affect Indian markets, not what will happen."


def _line(text: str, tone: str, sectors: list[str] | None = None) -> dict:
    return {"text": text, "tone": tone, "sectors": sectors or []}


def _back(pts: list[tuple[str, float]], freq: str, months: int) -> float | None:
    """Value about ``months`` months before the latest point (D: 21 sessions per month)."""
    k = months * 21 if freq == "D" else months if freq == "M" else max(1, months // 3)
    return pts[-1 - k][1] if len(pts) > k else None


def insight_lines(sid: str, v: float, m1: float | None, m3: float | None, y1: float | None, pts: list) -> list[dict]:
    """Thresholds are explicit so the owner can audit or change them."""
    out: list[dict] = []
    pct = lambda a, b: (a / b - 1) * 100 if a is not None and b else None  # noqa: E731
    if sid == "INDCPIALLMINMEI":
        if v > 6:
            out.append(_line(f"At {v:.1f}% inflation is above RBI's 2-6% tolerance band: rate cuts are unlikely and rate-sensitive sectors tend to lag.",
                             "negative", ["Banks/NBFCs", "Realty", "Autos"]))
        elif v > 4:
            out.append(_line(f"At {v:.1f}% inflation is inside the band but above RBI's 4% target: limited room for easing.", "neutral"))
        elif v >= 2:
            out.append(_line(f"At {v:.1f}% inflation is at or below RBI's 4% target: room for easier policy, usually supportive for rate-sensitive sectors.",
                             "positive", ["Banks/NBFCs", "Realty", "Autos", "Consumer durables"]))
        else:
            out.append(_line(f"At {v:.1f}% inflation is below RBI's band: points to weak demand; policy likely dovish.", "neutral"))
        if m3 is not None:
            out.append(_line(f"{'Rising' if v > m3 else 'Falling'} versus three months ago ({m3:.1f}%).", "negative" if v > m3 + 0.3 else "positive" if v < m3 - 0.3 else "neutral"))
    elif sid == "INDIRLTLT01STM" and m1 is not None:
        bp = (v - m1) * 100
        if bp > 15:
            out.append(_line(f"Yield up {bp:.0f} bp in a month: bond prices fall (treasury losses for PSU banks) and higher discount rates weigh on long-duration growth stocks.",
                             "negative", ["PSU banks", "High-PE growth"]))
        elif bp < -15:
            out.append(_line(f"Yield down {abs(bp):.0f} bp in a month: easier financing conditions, supportive for banks' bond books and rate-sensitive sectors.",
                             "positive", ["Banks", "Realty", "NBFCs"]))
        else:
            out.append(_line(f"Yield roughly steady ({bp:+.0f} bp in a month).", "neutral"))
    elif sid == "DEXINUS" and m1 is not None:
        ch = pct(v, m1)
        if ch is not None and ch > 1:
            out.append(_line(f"Rupee {ch:.1f}% weaker in a month: exporters gain in rupee terms; importers (oil marketing, airlines) pay more; often comes with foreign portfolio selling.",
                             "negative", ["IT (+)", "Pharma (+)", "OMCs (-)", "Airlines (-)"]))
        elif ch is not None and ch < -1:
            out.append(_line(f"Rupee {abs(ch):.1f}% stronger in a month: importers benefit and foreign inflows are usually supportive; exporters' rupee revenue shrinks.",
                             "positive", ["OMCs (+)", "Airlines (+)", "IT (-)"]))
        else:
            out.append(_line(f"Rupee stable ({ch:+.1f}% in a month).", "neutral"))
    elif sid in ("DCOILBRENTEU",) and m1 is not None:
        ch = pct(v, m1)
        if ch is not None and ch > 8:
            out.append(_line(f"Crude up {ch:.0f}% in a month: India imports most of its oil, so this pressures inflation and the current account; negative for oil marketers, paints, tyres and airlines; positive for upstream producers.",
                             "negative", ["OMCs (-)", "Paints (-)", "Aviation (-)", "Upstream oil (+)"]))
        elif ch is not None and ch < -8:
            out.append(_line(f"Crude down {abs(ch):.0f}% in a month: eases India's import bill and inflation; supportive for oil marketers, paints and airlines.",
                             "positive", ["OMCs (+)", "Paints (+)", "Aviation (+)"]))
        else:
            out.append(_line(f"Crude {ch:+.1f}% in a month: no strong signal.", "neutral"))
    elif sid == "DTWEXBGS" and m1 is not None:
        ch = pct(v, m1)
        if ch is not None and ch > 2:
            out.append(_line(f"Dollar up {ch:.1f}% in a month: a strong dollar usually tightens conditions for emerging markets and pushes the rupee lower.", "negative"))
        elif ch is not None and ch < -2:
            out.append(_line(f"Dollar down {abs(ch):.1f}% in a month: usually a tailwind for emerging-market flows.", "positive"))
        else:
            out.append(_line(f"Dollar steady ({ch:+.1f}% in a month).", "neutral"))
    elif sid == "VIXCLS":
        if v > 25:
            out.append(_line(f"US VIX {v:.0f}: global risk aversion. India VIX tends to rise with it and gap-down opens become more likely.", "negative"))
        elif v < 15:
            out.append(_line(f"US VIX {v:.0f}: calm global markets; supportive for risk appetite (complacency can reverse fast).", "positive"))
        else:
            out.append(_line(f"US VIX {v:.0f}: normal range.", "neutral"))
    elif sid in ("SP500", "NIKKEI225") and len(pts) > 1:
        d1 = pct(v, pts[-2][1])
        name = "US stocks" if sid == "SP500" else "Japanese stocks"
        if d1 is not None and abs(d1) >= 1:
            out.append(_line(f"{name} {d1:+.1f}% on the last session: large overnight moves usually show up in NIFTY's opening gap.",
                             "positive" if d1 > 0 else "negative"))
        if m1 is not None:
            ch = pct(v, m1)
            out.append(_line(f"{ch:+.1f}% over a month: {'risk appetite improving' if ch > 0 else 'risk appetite fading'}.", "positive" if ch > 2 else "negative" if ch < -2 else "neutral"))
    elif sid in ("DGS10", "DGS2") and m1 is not None:
        bp = (v - m1) * 100
        if bp > 25:
            out.append(_line(f"US yield up {bp:.0f} bp in a month: tighter global liquidity; emerging markets including India tend to see foreign outflows and pressure on high-valuation stocks.", "negative"))
        elif bp < -25:
            out.append(_line(f"US yield down {abs(bp):.0f} bp in a month: easier global liquidity, usually supportive for emerging-market equities.", "positive"))
        else:
            out.append(_line(f"US yield {bp:+.0f} bp in a month: no strong signal.", "neutral"))
    elif sid == "T10Y2Y":
        if v < 0:
            out.append(_line(f"Curve inverted ({v:+.2f} pp): historically preceded US recessions, with long and variable lags.", "negative"))
        else:
            out.append(_line(f"Curve positive ({v:+.2f} pp).", "neutral"))
    elif sid == "DFF" and len(pts) > 130:
        six = pts[-127][1]
        if v < six - 0.2:
            out.append(_line(f"Fed has cut {100 * (six - v):.0f} bp over six months: easing usually weakens the dollar and helps emerging-market flows.", "positive"))
        elif v > six + 0.2:
            out.append(_line(f"Fed has hiked {100 * (v - six):.0f} bp over six months: tightening usually strengthens the dollar and pressures emerging markets.", "negative"))
        else:
            out.append(_line("Fed on hold over the last six months.", "neutral"))
    elif sid == "CPILFESL":
        out.append(_line(f"US core inflation {v:.1f}%: {'above' if v > 2.5 else 'near'} the Fed's 2% goal; {'fewer' if v > 3 else 'more'} cuts likely, which matters for global liquidity.",
                         "negative" if v > 3 else "positive" if v < 2.5 else "neutral"))
    elif sid == "UNRATE" and len(pts) > 15:
        vals = [p[1] for p in pts]
        avg3 = [sum(vals[i - 2:i + 1]) / 3 for i in range(2, len(vals))]
        sahm = avg3[-1] - min(avg3[-13:-1]) if len(avg3) > 13 else 0.0
        if sahm >= 0.5:
            out.append(_line(f"Sahm-rule reading {sahm:.2f} pp (>= 0.5): historically a recession signal.", "negative"))
        else:
            out.append(_line(f"Unemployment {v:.1f}%; Sahm-rule reading {sahm:.2f} pp (recession signal at 0.5).", "neutral"))
    elif sid == "PAYEMS":
        if v < 50:
            out.append(_line(f"Payrolls +{v:.0f}k: soft hiring; raises odds of Fed easing.", "neutral"))
        elif v > 250:
            out.append(_line(f"Payrolls +{v:.0f}k: strong hiring; can delay Fed cuts.", "neutral"))
        else:
            out.append(_line(f"Payrolls +{v:.0f}k: moderate hiring.", "neutral"))
    elif sid == "GDPC1":
        out.append(_line(f"US growth {v:.1f}% year on year: {'slowdown risk' if v < 1 else 'healthy expansion' if v > 2 else 'moderate growth'}.",
                         "negative" if v < 1 else "positive" if v > 2 else "neutral"))
    return out


class EconomyService:
    TTL_S = 600.0

    def __init__(self, macro, provider, catalog, clock) -> None:
        self.macro, self.provider, self.catalog, self.clock = macro, provider, catalog, clock
        self._cards: tuple[float, dict] | None = None
        self._global: tuple[float, list[dict]] | None = None
        self._lock = asyncio.Lock()

    async def _card(self, sid: str, label: str, region: str, tf: str) -> dict:
        from .macro import BY_ID
        spec = BY_ID.get(sid)
        start = (self.clock().date() - timedelta(days=1200)).isoformat()
        try:
            raw = await self.macro.raw(sid, start=start)
        except Exception as exc:
            return {"id": sid, "label": label, "region": region, "available": False, "note": str(exc)[:160]}
        pts = [(d, float(v)) for d, v in apply_transform(raw, tf) if v is not None]
        if not pts:
            return {"id": sid, "label": label, "region": region, "available": False, "note": "no observations"}
        freq = spec.freq if spec else "D"
        v = pts[-1][1]
        m1, m3, y1 = _back(pts, freq, 1), _back(pts, freq, 3), _back(pts, freq, 12)
        step = max(1, len(pts) // 120)
        age = (self.clock().date() - datetime.fromisoformat(pts[-1][0]).date()).days
        stale = age > {"D": 10, "M": 100, "Q": 200}.get(freq, 100)
        lines = insight_lines(sid, v, m1, m3, y1, pts)
        if stale:          # an old reading must not drive today's narrative
            lines = [_line(f"Stale: the latest value is from {pts[-1][0]} ({age} days old); the source has not updated. Not used in the overall stance.",
                           "neutral")] + [{**ln, "tone": "neutral"} for ln in lines]
        return {"id": sid, "stale": stale, "age_days": age, "label": label, "region": region, "available": True, "date": pts[-1][0], "value": round(v, 4),
                "units": "%" if tf == "yoy" else (spec.units if spec else ""), "freq": freq, "transform": tf,
                "prev": round(pts[-2][1], 4) if len(pts) > 1 else None, "m1": m1, "m3": m3, "y1": y1,
                "spark": [[d, round(x, 4)] for d, x in pts[::step][-120:]],
                "lines": lines, "source": "FRED" if not self.macro.demo else "SIMULATED"}

    async def cards(self) -> dict:
        async with self._lock:
            if self._cards and _time.monotonic() - self._cards[0] < self.TTL_S:
                return self._cards[1]
            cards = list(await asyncio.gather(*(self._card(*c) for c in CARDS)))
            india = await self._india_live()
            tones = [ln["tone"] for c in cards if c.get("available") for ln in c["lines"]]
            score = sum(1 for x in tones if x == "positive") - sum(1 for x in tones if x == "negative")
            stance = "Supportive" if score >= 3 else "Headwinds" if score <= -3 else "Mixed"
            key_lines = [{"label": c["label"], **ln} for c in cards if c.get("available") for ln in c["lines"] if ln["tone"] != "neutral"][:6]
            out = {"asof": self.clock().isoformat(timespec="seconds"), "cards": cards, "india_live": india,
                   "summary": {"stance": stance, "score": score, "lines": key_lines,
                               "text": f"{stance} macro backdrop for Indian equities: {sum(1 for x in tones if x == 'positive')} supportive "
                                       f"vs {sum(1 for x in tones if x == 'negative')} adverse signals across {len([c for c in cards if c.get('available')])} indicators."},
                   "note": RULE_NOTE, "source": getattr(self.macro, "source", "fred")}
            self._cards = (_time.monotonic(), out)
            return out

    async def _india_live(self) -> list[dict]:
        keys = [f"dhan:IDX_I:{sid}" for _l, sid in INDIA_TICKER[:3]] + ["dhan:IDX_I:21"]
        keys = [k for k in keys if self.catalog.get(k)]
        out = []
        for q in await self.provider.quotes(keys) if keys else []:
            if q.last is None:
                continue
            lines = []
            if q.key.endswith(":21"):
                lines.append(_line(f"India VIX {q.last:.1f}: " + ("options are expensive and daily ranges wide." if q.last > 20 else
                                                                  "complacent pricing; cheap protection." if q.last < 12 else "normal option pricing."),
                                   "negative" if q.last > 20 else "neutral"))
            out.append({"key": q.key, "label": q.symbol, "value": q.last, "change_pct": q.change_pct, "status": q.prov.status.value, "lines": lines})
        return out

    # ---------------------------------------------------------------- ticker
    async def _global_items(self) -> list[dict]:
        if self._global and _time.monotonic() - self._global[0] < self.TTL_S:
            return self._global[1]
        async def one(label, sid, unit):
            try:
                hit = await asyncio.wait_for(self.macro.latest(sid), timeout=8)
            except Exception:
                hit = None
            if not hit:
                return None
            d, v, prev = hit
            chg = (v / prev - 1) * 100 if prev and unit != "%" else None
            return {"label": label, "value": v, "change_pct": chg, "change_abs": (v - prev) if prev is not None and unit == "%" else None,
                    "unit": unit, "group": "GLOBAL", "source": "FRED (end of day)" if not self.macro.demo else "SIMULATED",
                    "status": "DELAYED" if not self.macro.demo else "SIMULATED", "asof": d, "key": None}
        items = [x for x in await asyncio.gather(*(one(*g) for g in GLOBAL_TICKER)) if x]
        self._global = (_time.monotonic(), items)
        return items

    async def ticker(self) -> list[dict]:
        today = self.clock().astimezone(IST).date().isoformat()
        keys = [(label, f"dhan:IDX_I:{sid}", "INDIA") for label, sid in INDIA_TICKER]
        for label, sym in MCX_TICKER:
            c = self.catalog.front_future(f"MCX:{sym}", today) if hasattr(self.catalog, "front_future") else None
            if c:
                keys.append((label, c["key"], "MCX"))
        keys = [x for x in keys if self.catalog.get(x[1])]
        qs = {q.key: q for q in await self.provider.quotes([k for _l, k, _g in keys])} if keys else {}
        out: list[dict[str, Any]] = []
        for label, key, group in keys:
            q = qs.get(key)
            if q is None or q.last is None:
                continue
            out.append({"label": label, "value": q.last, "change_pct": q.change_pct, "change_abs": q.change, "unit": "",
                        "group": group, "source": q.prov.provider, "status": q.prov.status.value,
                        "asof": q.prov.observed_at.isoformat(timespec="seconds"), "key": key})
        try:
            out += await asyncio.wait_for(self._global_items(), timeout=10)
        except asyncio.TimeoutError:
            pass
        return out
