"""Normalise Dhan REST payloads into NEXUS contracts.

Field interpretations that are inferred rather than documented are listed in
docs/DHAN_CAPABILITIES.md ("Observed vs documented") and must be re-verified live.
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, time, timezone
from typing import Any

from ..catalog import InstrumentCatalog
from ..contracts import Candle, DataStatus, Mover, NewsItem, OptionGreeks, OptionRow, OptionSide, Provenance, Quote
from ..sessions import IST


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def parse_dhan_time(text: str | None) -> datetime | None:
    """'13/11/2026 15:29:59' or '2026-11-13 10:42:00' (IST, no offset) -> aware UTC."""
    if not text or not isinstance(text, str):
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text.strip(), fmt).replace(tzinfo=IST).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def parse_quotes(payload: dict, catalog: InstrumentCatalog, now: datetime, market_open: dict[str, bool]) -> list[Quote]:
    out: list[Quote] = []
    data = (payload or {}).get("data") or {}
    for segment, items in data.items():
        if not isinstance(items, dict):
            continue
        for sid, q in items.items():
            if not isinstance(q, dict):
                continue
            key = f"dhan:{segment}:{sid}"
            inst = catalog.get(key)
            ohlc = q.get("ohlc") or {}
            last = _num(q.get("last_price"))
            prev = _num(ohlc.get("close"))             # docs sample: net_change == last_price - ohlc.close
            chg = _num(q.get("net_change"))
            if chg is None and last is not None and prev:
                chg = last - prev
            if chg == 0 and prev is not None and last == prev:
                # Observed live (2026-12-03): after the close Dhan reports ohlc.close = today's close and
                # net_change = 0, so ohlc.close is not the previous close. Leave it unknown; the provider
                # fills it from the stream's prev-close packet or the previous daily candle.
                prev = chg = None
            vol = _num(q.get("volume"))
            market = "US" if segment == "INX_EQ" else "IN"
            status = DataStatus.LIVE if market_open.get(market, False) else DataStatus.CLOSED
            out.append(Quote(
                key=key, symbol=inst.symbol if inst else sid, currency=inst.currency if inst else "INR",
                last=last, prev_close=prev, change=chg,
                change_pct=(chg / prev * 100) if chg is not None and prev else None,
                open=_num(ohlc.get("open")), high=_num(ohlc.get("high")), low=_num(ohlc.get("low")),
                volume=int(vol) if vol is not None else None,
                prov=Provenance(provider="dhan", status=status, observed_at=now,
                                exchange_ts=parse_dhan_time(q.get("last_trade_time")))))
    return out


def parse_candles(payload: dict, daily: bool) -> list[Candle]:
    """Column arrays -> candles. Daily timestamps (IST midnight epoch) are normalised to
    UTC-midnight of the IST trading date so charts show the right date."""
    p = payload or {}
    cols = [p.get(k) or [] for k in ("open", "high", "low", "close", "timestamp")]
    n = min(len(c) for c in cols) if all(cols) else 0
    vols, ois = p.get("volume") or [], p.get("open_interest") or []
    out: list[Candle] = []
    for i in range(n):
        o, h, l, c, ts = (_num(cols[0][i]), _num(cols[1][i]), _num(cols[2][i]), _num(cols[3][i]), _num(cols[4][i]))
        if None in (o, h, l, c, ts) or h < max(o, c) - 1e-9 or l > min(o, c) + 1e-9:  # type: ignore[operator]
            continue  # drop malformed bars instead of drawing them
        t = int(ts)  # type: ignore[arg-type]
        if daily:
            d = datetime.fromtimestamp(t, IST).date()
            t = int(datetime.combine(d, time(0), timezone.utc).timestamp())
        out.append(Candle(t=t, o=o, h=h, l=l, c=c,  # type: ignore[arg-type]
                          v=_num(vols[i]) if i < len(vols) else None, oi=_num(ois[i]) if i < len(ois) else None))
    return out


def parse_news(payload: dict, catalog: InstrumentCatalog, now: datetime) -> list[NewsItem]:
    rows = (((payload or {}).get("data") or {}).get("latestNews")) or []
    out: list[NewsItem] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        obj = r.get("newsObject") or {}
        title = str(obj.get("title") or "").strip()
        if not title:
            continue
        published = parse_dhan_time(r.get("publishDate"))
        code = r.get("nseScripCode")
        keys = [f"dhan:NSE_EQ:{code}"] if code not in (None, "", 0) else []
        sym = r.get("displaySymbol") or r.get("smSymbol")
        ident = hashlib.blake2b(f"{title}|{r.get('publishDate')}|{code}".encode(), digest_size=10).hexdigest()
        out.append(NewsItem(
            id=f"dhan:{ident}", title=title, summary=(obj.get("text") or None), published_at=published,
            received_at=now, category=r.get("category"),
            sentiment=(str(obj.get("overallSentiment")).lower() if obj.get("overallSentiment") else None),
            sentiment_source="dhan", symbols=[str(sym)] if sym else [], instrument_keys=keys,
            source="Dhan news headline API"))
    return out


def _pos(v: Any) -> float | None:
    x = _num(v)
    return x if x is not None and x > 0 else None


def _int(v: Any) -> int | None:
    x = _num(v)
    return int(x) if x is not None else None


def _option_side(d: Any) -> OptionSide | None:
    if not isinstance(d, dict):
        return None
    g = d.get("greeks") or {}
    iv = _pos(d.get("implied_volatility"))          # documented in percent (13.7) -> decimal
    oi, prev_oi = _int(d.get("oi")), _int(d.get("previous_oi"))
    return OptionSide(
        security_id=str(d["security_id"]) if d.get("security_id") is not None else None,
        last=_pos(d.get("last_price")), bid=_pos(d.get("top_bid_price")), ask=_pos(d.get("top_ask_price")),
        bid_qty=_int(d.get("top_bid_quantity")), ask_qty=_int(d.get("top_ask_quantity")), volume=_int(d.get("volume")),
        oi=oi, oi_change=(oi - prev_oi) if oi is not None and prev_oi is not None else None,
        prev_close=_pos(d.get("previous_close_price")), avg_price=_pos(d.get("average_price")),
        provider=OptionGreeks(iv=iv / 100.0 if iv is not None else None, delta=_num(g.get("delta")),
                              gamma=_num(g.get("gamma")), theta=_num(g.get("theta")), vega=_num(g.get("vega"))))


def parse_option_chain(payload: dict) -> tuple[float | None, list[OptionRow]]:
    data = (payload or {}).get("data") or {}
    rows: list[OptionRow] = []
    for k, v in (data.get("oc") or {}).items():
        strike = _pos(k)
        if strike is None or not isinstance(v, dict):
            continue
        rows.append(OptionRow(strike=strike, call=_option_side(v.get("ce")), put=_option_side(v.get("pe"))))
    return _pos(data.get("last_price")), sorted(rows, key=lambda r: r.strike)


def parse_expiry_list(payload: dict) -> list[str]:
    out = []
    for d in (payload or {}).get("data") or []:
        try:
            out.append(datetime.strptime(str(d), "%Y-%m-%d").date().isoformat())
        except ValueError:
            continue
    return sorted(set(out))


def parse_movers(payload: dict, catalog: InstrumentCatalog, now: datetime, status: DataStatus) -> list[Mover]:
    out: list[Mover] = []
    for r in (payload or {}).get("data") or []:
        if not isinstance(r, dict) or not r.get("securityId"):
            continue
        key = f"dhan:{r.get('exchangeSegment') or 'NSE_EQ'}:{r['securityId']}"
        vol = _num(r.get("volume"))
        out.append(Mover(key=key, symbol=str(r.get("tradingSymbol") or r["securityId"]),
                         name=str(r.get("displayName") or r.get("tradingSymbol") or ""),
                         last=_num(r.get("ltp")), change_pct=_num(r.get("changePercent")),
                         volume=int(vol) if vol is not None else None,
                         prov=Provenance(provider="dhan", status=status, observed_at=now)))
    return out


def parse_technical(payload: dict) -> dict[str, dict]:
    """``data`` maps indicator -> {value, ...}. Observed live: key ``RSI`` (+ ``action``) for request ``RSI_14``."""
    out: dict[str, dict] = {}
    for k, v in ((payload or {}).get("data") or {}).items():
        if isinstance(v, dict):
            extra = {kk: vv for kk, vv in v.items() if kk != "value" and isinstance(vv, (str, int, float))}
            out[str(k)] = {"value": _num(v.get("value")), **extra}
        elif _num(v) is not None:
            out[str(k)] = {"value": _num(v)}
    return out


def parse_company(payload: dict) -> dict[str, dict]:
    """Sections CO / RATIOS / SHP; numeric strings become floats, other strings are kept."""
    out: dict[str, dict] = {}
    for section, vals in ((payload or {}).get("data") or {}).items():
        if isinstance(vals, dict):
            out[str(section)] = {str(k): (_num(v) if _num(v) is not None else v) for k, v in vals.items()}
    return out
