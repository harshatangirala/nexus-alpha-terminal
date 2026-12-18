"""Live alert desk: unusual volume, price shocks, indicator events, news and strategy activity, each with an analyst note.

Detectors run on the bars the strategy engine has just fetched (no extra API calls): every completed 5-minute
bar for intraday events and once after the close for daily events. News is polled every two minutes.
The analyst note is deterministic and built from numbers: what happened, the context (trend, regime), the base
rate of the matching strategy (replay and live paper results after Indian costs) and what would invalidate it.
Notes describe; they do not recommend. Severity 3 alerts also go to the inbox, toasts and Telegram (if enabled).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import numpy as np

from .sessions import IST
from .strategies.frame import Frame
from .strategies.library import BY_ID

log = logging.getLogger(__name__)

POS_WORDS = {"beat", "beats", "upgrade", "upgraded", "record", "surge", "surges", "jumps", "wins", "win", "order", "orders",
             "approval", "approved", "buyback", "dividend", "bonus", "expansion", "profit rises", "growth", "raises", "outperform",
             "acquire", "acquisition", "stake", "bags", "secures", "strong", "highest", "rally"}
NEG_WORDS = {"miss", "misses", "downgrade", "downgraded", "probe", "penalty", "fraud", "resigns", "resignation", "loss", "losses",
             "decline", "declines", "falls", "slump", "plunge", "cut", "cuts", "default", "raid", "ban", "lawsuit", "fine",
             "weak", "lowest", "pledge", "sell-off", "warning", "slowdown", "recall", "strike"}
CAT_TO_STRATEGY = {"volume_spike": "VOL_SPIKE", "high_52w": "BREAKOUT_52W", "orb": "ORB"}


def lexicon_sentiment(text: str) -> tuple[str, int]:
    words = set(re.findall(r"[a-z][a-z-]+", text.lower()))
    low = text.lower()
    pos = sum(1 for w in POS_WORDS if (" " in w and w in low) or w in words)
    neg = sum(1 for w in NEG_WORDS if (" " in w and w in low) or w in words)
    score = pos - neg
    return ("positive" if score > 0 else "negative" if score < 0 else "neutral"), score


class LiveAlerts:
    NEWS_EVERY_S = 120.0

    def __init__(self, db, catalog, provider, clock: Callable[[], datetime], engine, publish=None, demo: bool = False) -> None:
        self.db, self.catalog, self.provider, self.clock, self.engine = db, catalog, provider, clock, engine
        self.publish, self.demo = publish, demo
        self.universe = set(engine.universe)
        self.seen_news: set[str] = set(db.kv_get("live_alert_news_seen", []) or [])
        engine.listeners.append(self.on_frames)
        engine.on_event = self.on_strategy_event

    # ------------------------------------------------------------- recording
    def record(self, category: str, severity: int, title: str, note: str, *, key: str | None = None, symbol: str | None = None,
               bucket: str | None = None, direction: int | None = None, data: dict | None = None, dedupe: str | None = None) -> int | None:
        now = self.clock()
        aid = self.db.add_live_alert({"ts": now.isoformat(timespec="seconds"), "category": category, "severity": int(severity),
                                      "bucket": bucket, "direction": direction, "key": key, "symbol": symbol, "title": title,
                                      "note": note, "data_json": json.dumps(data or {}, default=float),
                                      "dedupe": dedupe or f"{category}:{key}:{now.isoformat(timespec='minutes')}"})
        if aid is not None and severity >= 3 and self.publish is not None:
            ev = {"rule_id": 0, "dedupe_key": f"live:{aid}", "fired_at": now.isoformat(), "instrument_key": key or "",
                  "symbol": symbol or "MARKET", "condition": category, "threshold": 0.0, "value": None,
                  "message": f"{title}. {note.splitlines()[0] if note else ''}"[:400], "simulated": self.demo}
            try:
                asyncio.get_running_loop().create_task(self.publish(ev))
            except RuntimeError:          # called outside the event loop (tools/tests): feed only
                pass
        return aid

    async def on_strategy_event(self, ev: dict) -> None:
        kind = ev.get("kind")
        if kind not in ("entry", "exit", "signal", "rebalance", "allocator", "halt"):
            return
        sid = ev.get("strategy")
        spec = BY_ID.get(sid) if sid else None
        sev = 3 if kind in ("halt", "allocator") else 2 if kind in ("entry", "signal") and not ev.get("shadow") else 1
        note = ev["text"]
        if spec is not None:
            note += "\n" + self.base_rate(spec.id)
        head = ev["text"].split(". ")[0]
        self.record("strategy", sev, head[:160], note, key=ev.get("key"), symbol=ev.get("symbol"),
                    bucket=spec.bucket if spec else None, direction=ev.get("side"), data={k: v for k, v in ev.items() if k != "text"},
                    dedupe=f"strat:{ev.get('ts')}:{kind}:{sid}:{ev.get('key')}:{ev.get('trade_id', '')}")

    # ---------------------------------------------------------------- notes
    def base_rate(self, sid: str) -> str:
        rep = ((self.engine.replay or {}).get("strategies") or {}).get(sid, {}).get("summary") or {}
        live = [float(r["r_mult"]) for r in self.db.strat_trades("CLOSED", strategy=sid, limit=2000)
                if not r["shadow"] and r["r_mult"] is not None]
        parts = []
        if rep.get("n"):
            parts.append(f"Replay: {rep['n']} trades, win {100 * rep['win_rate']:.0f}%, avg {rep['avg_r']:+.2f}R after costs ({rep['verdict'].lower()})")
        if live:
            parts.append(f"live paper: {len(live)} trades, avg {float(np.mean(live)):+.2f}R")
        return ("Base rate - " + "; ".join(parts) + ".") if parts else "Base rate - not enough history yet."

    def _trend_line(self, key: str) -> str:
        fr = self.engine.frames_d.get(key)
        if fr is None or len(fr) < 60:
            return ""
        c, s50 = fr.c[-1], fr.ind("sma:50")[-1]
        s200 = fr.ind("sma:200")[-1] if len(fr) > 200 else float("nan")
        bits = [f"{'above' if c > s50 else 'below'} its 50-day average"]
        if math.isfinite(s200):
            bits.append(f"{'above' if c > s200 else 'below'} the 200-day")
        atr = fr.ind("atr:14")[-1]
        if math.isfinite(atr):
            bits.append(f"daily range ~{100 * atr / c:.1f}%")
        return "Trend: " + ", ".join(bits) + "."

    def _note(self, what: str, key: str, invalid: str | None, cat: str | None = None) -> str:
        lines = [what]
        trend = self._trend_line(key)
        if trend:
            lines.append(trend)
        reg = self.engine.regime.get("label", "unknown")
        lines.append(f"Market regime: {reg}.")
        sid = CAT_TO_STRATEGY.get(cat or "")
        if sid:
            lines.append(self.base_rate(sid))
        if invalid:
            lines.append(f"Invalidated by: {invalid}.")
        return "\n".join(lines)

    # ------------------------------------------------------------- detectors
    async def on_frames(self, frames: dict[str, Frame], regime: dict, t: datetime, intraday: bool) -> None:
        try:
            if intraday:
                self.scan_intraday(frames, t)
            else:
                self.scan_daily(frames, t)
        except Exception:
            log.exception("live alert scan failed")

    def scan_intraday(self, frames: dict[str, Frame], t: datetime) -> int:
        today, n = t.date().toordinal(), 0
        for k, fr in frames.items():
            if len(fr) < 30 or fr.day[-1] != today:
                continue
            i = len(fr) - 1
            sym, day, minute = fr.symbol, int(fr.day[i]), int(fr.minute[i])
            hhmm = f"{minute // 60:02d}:{minute % 60:02d}"
            c, prev = fr.c[i], fr.c[i - 1]
            r = c / prev - 1
            med = fr.ind("slotmed:5")[i]
            vr = fr.v[i] / med if math.isfinite(med) and med > 0 and math.isfinite(fr.v[i]) else None
            if vr is not None and vr >= 3 and abs(r) >= 0.002:
                d = 1 if r > 0 else -1
                inval = f"price back {'below' if d > 0 else 'above'} {fr.o[i]:.2f} (the bar's open)"
                n += self.record("volume_spike", 3 if vr >= 6 else 2, f"{sym}: volume {vr:.1f}x normal for {hhmm}, {100 * r:+.2f}%",
                                 self._note(f"The {hhmm} bar traded {vr:.1f} times the median volume of that time slot over the last 5 sessions, "
                                            f"closing {100 * r:+.2f}% at {c:.2f}.", k, inval, "volume_spike"),
                                 key=k, symbol=sym, bucket="intraday", direction=d, data={"vol_ratio": vr, "ret": r},
                                 dedupe=f"vol:{k}:{day}:{minute}") is not None
            lr = np.diff(np.log(fr.c[max(0, i - 300):i + 1]))
            sd = float(lr[:-1].std(ddof=1)) if len(lr) > 30 else float("nan")
            if math.isfinite(sd) and abs(r) >= max(4 * sd, 0.008):
                d = 1 if r > 0 else -1
                n += self.record("price_shock", 2, f"{sym}: {100 * r:+.2f}% in 5 minutes ({abs(r) / sd:.1f} sd)",
                                 self._note(f"A {100 * r:+.2f}% move in one 5-minute bar is {abs(r) / sd:.1f} times the typical bar move of recent sessions.",
                                            k, None), key=k, symbol=sym, bucket="intraday", direction=d, data={"ret": r, "sd": sd},
                                 dedupe=f"shock:{k}:{day}:{minute}") is not None
            rsi = fr.ind("rsi:14")
            if math.isfinite(rsi[i]) and math.isfinite(rsi[i - 1]):
                for lvl, d, word in ((70, 1, "above"), (30, -1, "below")):
                    crossed = rsi[i] > lvl >= rsi[i - 1] if d > 0 else rsi[i] < lvl <= rsi[i - 1]
                    if crossed:
                        n += self.record("indicator", 1, f"{sym}: 5-min RSI crossed {word} {lvl} ({rsi[i]:.0f})",
                                         self._note(f"Momentum on the 5-minute chart is {'stretched up' if d > 0 else 'stretched down'} (RSI {rsi[i]:.0f}).", k, None),
                                         key=k, symbol=sym, bucket="intraday", direction=d, data={"rsi": float(rsi[i])},
                                         dedupe=f"rsi5:{k}:{day}:{lvl}:{minute}") is not None
            vw = fr.ind("vwap")
            vavg = np.nanmean(fr.v[int(fr.day_start[i]):i]) if i > fr.day_start[i] else float("nan")
            if math.isfinite(vavg) and vavg > 0 and math.isfinite(fr.v[i]) and fr.v[i] >= 1.5 * vavg and minute >= 600:
                for d in (1, -1):
                    if (prev - vw[i - 1]) * d < 0 <= (c - vw[i]) * d:
                        n += self.record("indicator", 1, f"{sym}: crossed {'above' if d > 0 else 'below'} VWAP on {fr.v[i] / vavg:.1f}x volume",
                                         self._note(f"Price moved {'above' if d > 0 else 'below'} the session VWAP {vw[i]:.2f} with rising volume.", k,
                                                    f"a close back {'below' if d > 0 else 'above'} VWAP {vw[i]:.2f}"),
                                         key=k, symbol=sym, bucket="intraday", direction=d, dedupe=f"vwap:{k}:{day}:{minute}") is not None
            ds = int(fr.day_start[i])
            if minute >= 660 and i - ds > 3:
                if c > fr.h[ds:i].max():
                    n += self.record("breakout", 1, f"{sym}: new high of the day after 11:00 ({c:.2f})",
                                     self._note("A fresh session high after the opening hour often reflects sustained demand.", k,
                                                f"a fall back under {fr.h[ds:i].max():.2f}"), key=k, symbol=sym, bucket="intraday", direction=1,
                                     dedupe=f"dayhigh:{k}:{day}") is not None
                elif c < fr.l[ds:i].min():
                    n += self.record("breakout", 1, f"{sym}: new low of the day after 11:00 ({c:.2f})",
                                     self._note("A fresh session low after the opening hour often reflects sustained supply.", k,
                                                f"a move back above {fr.l[ds:i].min():.2f}"), key=k, symbol=sym, bucket="intraday", direction=-1,
                                     dedupe=f"daylow:{k}:{day}") is not None
        return n

    def scan_daily(self, frames: dict[str, Frame], t: datetime) -> int:
        n = 0
        for k, fr in frames.items():
            if len(fr) < 60:
                continue
            i, sym, day = len(fr) - 1, fr.symbol, int(fr.day[-1])
            c, prev = fr.c[i], fr.c[i - 1]
            r = c / prev - 1
            if len(fr) > 255:
                hh, ll = fr.ind("hhv:250")[i], fr.ind("llv:250")[i]
                if math.isfinite(hh) and c > hh:
                    n += self.record("high_52w", 2, f"{sym}: new 52-week high {c:.2f}",
                                     self._note(f"Closed {100 * (c / hh - 1):.1f}% above the previous 52-week high {hh:.2f}.", k,
                                                f"a close back below {hh:.2f}", "high_52w"), key=k, symbol=sym, bucket="swing", direction=1,
                                     dedupe=f"h52:{k}:{day}") is not None
                elif math.isfinite(ll) and c < ll:
                    n += self.record("low_52w", 2, f"{sym}: new 52-week low {c:.2f}",
                                     self._note(f"Closed below the previous 52-week low {ll:.2f}.", k, f"a close back above {ll:.2f}"),
                                     key=k, symbol=sym, bucket="swing", direction=-1, dedupe=f"l52:{k}:{day}") is not None
            if len(fr) > 201:
                s50, s200 = fr.ind("sma:50"), fr.ind("sma:200")
                if all(map(math.isfinite, (s50[i], s200[i], s50[i - 1], s200[i - 1]))):
                    if s50[i] > s200[i] and s50[i - 1] <= s200[i - 1]:
                        n += self.record("trend", 2, f"{sym}: golden cross (50-day above 200-day)",
                                         self._note("The 50-day average crossed above the 200-day: the medium-term trend turned up.", k, None),
                                         key=k, symbol=sym, bucket="swing", direction=1, dedupe=f"gc:{k}:{day}") is not None
                    elif s50[i] < s200[i] and s50[i - 1] >= s200[i - 1]:
                        n += self.record("trend", 2, f"{sym}: death cross (50-day below 200-day)",
                                         self._note("The 50-day average crossed below the 200-day: the medium-term trend turned down.", k, None),
                                         key=k, symbol=sym, bucket="swing", direction=-1, dedupe=f"dc:{k}:{day}") is not None
            va = fr.ind("vavg:50")[i]
            if math.isfinite(va) and va > 0 and math.isfinite(fr.v[i]) and fr.v[i] >= 2.5 * va and abs(r) >= 0.03:
                d = 1 if r > 0 else -1
                n += self.record("volume_spike", 2, f"{sym}: {100 * r:+.1f}% on {fr.v[i] / va:.1f}x average daily volume",
                                 self._note(f"A {100 * r:+.1f}% day on {fr.v[i] / va:.1f} times the 50-day average volume.", k,
                                            f"a close back through {prev:.2f}"), key=k, symbol=sym, bucket="swing", direction=d,
                                 dedupe=f"dvol:{k}:{day}") is not None
        return n

    # ------------------------------------------------------------------ news
    async def scan_news(self) -> int:
        items = await self.provider.news(60, keys=self.universe)
        n = 0
        for it in items:
            if it.id in self.seen_news:
                continue
            self.seen_news.add(it.id)
            text = f"{it.title} {it.summary or ''}"
            label, score = (it.sentiment, 0) if it.sentiment in ("positive", "negative", "neutral") else lexicon_sentiment(text)
            if label == "neutral" and not it.instrument_keys:
                continue
            key = (it.instrument_keys or [None])[0]
            sym = (it.symbols or ["MARKET"])[0]
            sev = 2 if label != "neutral" and key in self.universe else 1
            src = it.sentiment_source or ("lexicon" if score else "none")
            note = self._note(f"Headline tone: {label} ({src}). {it.title}", key, None) if key else f"Headline tone: {label} ({src})."
            n += self.record("news", sev, f"{sym}: {it.title[:140]}", note, key=key, symbol=sym, bucket=None,
                             direction=1 if label == "positive" else -1 if label == "negative" else 0,
                             data={"source": it.source, "published_at": it.published_at.isoformat() if it.published_at else None},
                             dedupe=f"news:{it.id}") is not None
        self.db.kv_set("live_alert_news_seen", list(self.seen_news)[-3000:])
        return n

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            ist = self.clock().astimezone(IST)
            if 7 <= ist.hour < 22:
                try:
                    await self.scan_news()
                except Exception:
                    log.exception("news alert scan failed")
            if ist.hour == 3 and ist.minute < 3:
                self.db.purge_live_alerts((self.clock() - timedelta(days=30)).isoformat())
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.NEWS_EVERY_S)
            except asyncio.TimeoutError:
                pass

    def feed(self, after_id: int = 0, category: str | None = None, limit: int = 200) -> dict:
        rows = self.db.live_alerts(limit=limit, after_id=after_id, category=category)
        for r in rows:
            r.pop("data_json", None)
        return {"alerts": rows, "last_id": rows[0]["id"] if rows else after_id}
