"""FastAPI gateway: REST + WebSockets for the local web UI.

Security (docs/SECURITY.md): loopback bind; Host allowlist (DNS-rebinding defence);
Origin allowlist for browser WebSockets (cross-site WebSocket hijacking defence);
state-changing HTTP requires header ``X-Nexus-Client: web`` (CSRF defence - a foreign
site cannot send it without a CORS preflight, and no CORS is enabled). No endpoint
here can place, modify or cancel orders: the Dhan adapter only reaches its
read-only allowlist.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, markets, signals, workbench
from .analyst import Analyst
from .dhan.rest import DhanError
from .logsetup import redact
from .notify import Notifier
from .paper import PaperEngine, PaperError
from .portfolio import PortfolioError, fifo
from .recorder import Recorder
from .alerts import AlertRuleIn, AlertService, preview
from .backfill import BackfillService
from .cas import CasService
from .catalog import InstrumentCatalog
from .depth import DepthService
from .dhan.budget import SocketBudget
from .config import PROJECT_ROOT, Mode, Settings
from .contracts import CONTRACT_VERSION, DataStatus, Instrument, StrategyIn
from .demo import register_demo_instruments
from .hub import MarketHub
from .macro import BY_ID as MACRO_SERIES
from .macro import MacroService
from .options import INDEX_UNDERLYINGS, analyze_strategy
from .providers import DemoProvider, DhanLiveProvider, option_underlyings
from .research import SCREEN_FIELDS, screen_row, technical_snapshot
from .sessions import is_regular_open, session_info
from .archive import ArchiveScheduler, MarketArchive
from .tokens import TokenManager
from .storage import Database
from .economy import EconomyService
from .live_alerts import LiveAlerts
from .strategies.engine import StrategyEngine
from .tangirala.board import TangiralaBoard
from .tangirala.optdesk import OptionsDesk
from .masterai.fund import MasterFund
from .flow.panel import FlowError
from .flow.service import FlowService
from .recs.desk import RecsDesk
from .cio.desk import CioDesk
from .strategies.library import BY_ID as STRATEGY_SPECS

log = logging.getLogger(__name__)
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
DEFAULT_WATCHLIST = ["RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "BHARTIARTL", "ITC",
                     "AAPL", "NVDA", "MSFT", "TSLA"]
INTERVALS = {"1", "5", "15", "25", "60", "D"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LocalGuard:
    """Pure ASGI middleware so it also covers WebSocket handshakes."""

    def __init__(self, app, settings: Settings) -> None:
        self.app, self.hosts, self.origins = app, settings.allowed_hosts, settings.allowed_origins

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host, origin = headers.get("host", ""), headers.get("origin")
        reason = None
        if host not in self.hosts:
            reason = "host not allowed"
        elif origin is not None and origin not in self.origins:
            reason = "origin not allowed"
        elif scope["type"] == "http" and scope.get("method") in UNSAFE and headers.get("x-nexus-client") != "web":
            reason = "missing X-Nexus-Client header"
        if reason is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403, "reason": reason})
            return
        resp = JSONResponse({"detail": f"forbidden: {reason}"}, status_code=403)
        await resp(scope, receive, send)


class MasterControl(BaseModel):
    """Owner controls of the Master AI paper fund (module level: FastAPI must resolve the annotation)."""
    action: str = Field(pattern=r"^(pause|resume|kill|flatten_intraday|close_trade|agent|settings|reset|lab|retrain|llm_review|export_colab|export_long|licence|governor)$")
    body: dict = Field(default_factory=dict)


class FlowRunIn(BaseModel):
    """Run an AI Workflow graph (research on stored data; the worker has no broker or network credentials)."""
    graph: dict
    target: str | None = Field(None, max_length=64)
    wid: str | None = Field(None, max_length=64)


class FlowSaveIn(BaseModel):
    name: str = Field("", max_length=120)
    desc: str = Field("", max_length=500)
    graph: dict


class FlowExportIn(BaseModel):
    graph: dict
    name: str = Field("workflow", max_length=60)


class FlowWorkerIn(BaseModel):
    mode: str = Field("full", pattern=r"^(full|core)$")


class RecsSettingsIn(BaseModel):
    """Recommendation desk sizing and rule settings (research/paper only; no order path exists)."""
    capital: float | None = Field(None, ge=10_000, le=1e10)
    risk_pct: float | None = Field(None, ge=0.05, le=5)
    max_pos_pct: float | None = Field(None, ge=1, le=100)
    max_positions: int | None = Field(None, ge=1, le=50)
    profile: str | None = Field(None, pattern=r"^(conservative|balanced|aggressive)$")
    stop_atr: float | None = Field(None, ge=0.5, le=6)
    target_atr: float | None = Field(None, ge=0.5, le=12)
    horizon: int | None = Field(None, ge=2, le=60)
    min_value_cr: float | None = Field(None, ge=0, le=1000)
    cost_pct: float | None = Field(None, ge=0, le=2)


class WatchItem(BaseModel):
    instrument_key: str = Field(min_length=3, max_length=80)


class EnabledIn(BaseModel):
    enabled: bool


class PreviewIn(BaseModel):
    rule: AlertRuleIn
    values: list[float] = Field(min_length=1, max_length=2000)


class PortfolioIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class TxnIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    key: str = Field(min_length=3, max_length=80)
    kind: str = Field(pattern="^(BUY|SELL|DIVIDEND)$")
    qty: str = Field("0", max_length=24)
    price: str = Field(max_length=24)
    fees: str = Field("0", max_length=24)
    note: str | None = Field(None, max_length=200)


class BacktestIn(BaseModel):
    key: str = Field(min_length=3, max_length=80)
    strategy: str = Field(pattern="^(sma_cross|rsi_reversion|breakout|buy_hold)$")
    params: dict[str, float] | None = None
    cost_bps: float = Field(10.0, ge=0, le=500)
    slippage_bps: float = Field(5.0, ge=0, le=500)
    walk_forward: bool = False
    days: int = Field(1200, ge=100, le=3000)


class PaperOrderIn(BaseModel):
    key: str = Field(min_length=3, max_length=80)
    side: str = Field(pattern="^(BUY|SELL)$")
    type: str = Field("MARKET", pattern="^(MARKET|LIMIT|STOP)$")
    qty: str = Field(max_length=12)
    limit_price: str | None = Field(None, max_length=24)
    stop_price: str | None = Field(None, max_length=24)
    note: str | None = Field(None, max_length=200)


class JournalIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    order_id: int | None = None
    instrument_key: str | None = Field(None, max_length=80)
    tags: str | None = Field(None, max_length=200)


class SignalIn(BaseModel):
    kind: str = Field(max_length=40)
    instrument_key: str | None = Field(None, max_length=80)
    params: dict[str, float | str] | None = None
    cooldown_s: int = Field(3600, ge=0, le=7 * 86400)
    note: str | None = Field(None, max_length=200)


class NotifyIn(BaseModel):
    email: bool | None = None
    telegram: bool | None = None
    whatsapp: bool | None = None


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class RecorderIn(BaseModel):
    enabled: bool | None = None
    retention_days: int | None = Field(None, ge=1, le=365)


class CredentialsIn(BaseModel):
    access_token: str | None = Field(None, max_length=4000)
    pin: str | None = Field(None, max_length=12)
    totp_secret: str | None = Field(None, max_length=200)


class LimitsIn(BaseModel):
    enabled: bool | None = None
    capital_per_strategy: float | None = Field(None, ge=100_000, le=10_000_000)
    max_multiplier: float | None = Field(None, ge=0.25, le=3.0)
    max_drawdown_pct: float | None = Field(None, ge=1, le=30)
    daily_loss_stop_pct: float | None = Field(None, ge=0.25, le=10)


DRIVE_RUNS = Path("G:/My Drive/antigravity_workspace/nexus_alpha_x/engine_runs")


def _registry_path(settings: Settings) -> Path | None:
    """data/models/registry.json if the owner put one there, else the newest Colab run on Google Drive."""
    local = settings.data_dir / "models" / "registry.json"
    if local.is_file():
        return local
    try:
        found = sorted(DRIVE_RUNS.glob("*/registry.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    return found[-1] if found else None


def _model_registry(settings: Settings) -> dict:
    """Colab results are shown for review; nothing in them is traded automatically."""
    path = _registry_path(settings)
    if path is None:
        return {"loaded": False, "path": str(settings.data_dir / "models" / "registry.json"),
                "note": "No Colab registry yet. Run the Colab notebook; its newest run on Google Drive is picked up automatically."}
    import json as _json
    try:
        return {"loaded": True, "path": str(path), **_json.loads(path.read_text(encoding="utf-8"))}
    except (OSError, ValueError) as exc:
        return {"loaded": False, "path": str(path), "note": f"registry.json unreadable: {exc}"}


class BackfillIn(BaseModel):
    universe: str = Field(pattern="^(IN_ALL_EQ|US_ALL|IN_LARGECAP_CURATED|US_CURATED)$")


class State:
    """Everything the routes need, created in the lifespan."""

    def __init__(self, settings: Settings, clock: Callable[[], datetime], db_path: str | None,
                 load_masters: bool) -> None:
        self.settings, self.clock = settings, clock
        self.catalog = InstrumentCatalog.curated()
        self.started_at = clock()
        if settings.mode is Mode.DEMO:
            register_demo_instruments(self.catalog)
        self.db = Database(db_path or settings.data_dir / "nexus.db")
        self.catalog_status = "curated"
        if load_masters:
            threading.Thread(target=self._load_masters, daemon=True).start()
        self.budget = SocketBudget()          # Dhan: 5 WebSockets per client across every feed
        self.archive: MarketArchive | None = None
        self.archive_scheduler: ArchiveScheduler | None = None
        if settings.mode is Mode.DEMO:
            self.provider = DemoProvider(self.catalog, clock)
        else:
            self.provider = DhanLiveProvider(settings, self.catalog, clock, news_sink=self._store_news, budget=self.budget)
        demo = self.provider.market if isinstance(self.provider, DemoProvider) else None
        mark = self.provider._mark if isinstance(self.provider, DhanLiveProvider) else None
        self.depth = DepthService(self.catalog, clock, demo=demo, settings=settings, budget=self.budget, on_capability=mark)
        self.hub = MarketHub(self.provider, clock=clock, poll_s=1.0 if settings.mode is Mode.DEMO else settings.quote_poll_s,
                             stale_after_s=settings.stale_after_s)
        self.cas = CasService(self.catalog, clock, demo=demo, settings=settings, budget=self.budget, on_capability=mark,
                              last_price=lambda k: (q.last if (q := self.hub.latest(k)) else None))
        self.macro = MacroService(settings, clock)
        self.backfill = BackfillService(self.db, self.catalog, self.provider, clock, demo=settings.mode is Mode.DEMO)
        self.recorder = Recorder(self.db, self.db.all_watchlist_keys, clock)
        self.hub.listeners.append(self.recorder.on_quote)
        self.paper = PaperEngine(self.db, self.catalog, clock, self.provider.quotes, settings.stale_after_s)
        self.hub.listeners.append(self.paper.on_quote)
        self.notifier = Notifier(self.db, dict(settings.notify_env))
        self.analyst = Analyst(settings, self.db)
        keys = [i.key for s in DEFAULT_WATCHLIST if (i := self.catalog.find_symbol(s))]
        self.db.ensure_watchlist("Core", keys)
        self.alerts = AlertService(self.db, clock=clock, stale_after_s=settings.stale_after_s,
                                   session_open=lambda m, now: is_regular_open(m, now),
                                   symbol_of=lambda k: (self.catalog.get(k).symbol if self.catalog.get(k) else k),
                                   simulated=settings.mode is Mode.DEMO)
        self.hub.listeners.append(self.alerts.on_quote)
        self.alerts.notify = self.notifier
        self.hub.set_system_keys("alerts", self.alerts.keys())
        if isinstance(self.provider, DhanLiveProvider):
            self.provider.on_stream_quote = lambda q: asyncio.get_running_loop().create_task(self.hub.ingest(q))
        demo_mode = settings.mode is Mode.DEMO
        self.strategies = StrategyEngine(self.db, self.catalog, self.provider, clock, demo=demo_mode)
        self.live_alerts = LiveAlerts(self.db, self.catalog, self.provider, clock, self.strategies,
                                      publish=self.alerts.publish, demo=demo_mode)
        self.economy = EconomyService(self.macro, self.provider, self.catalog, clock)
        # Tangirala Terminal: every NSE index and its constituents on the same India feed (hub owner "tangirala")
        self.tangirala = TangiralaBoard(catalog=self.catalog, provider=self.provider, hub=self.hub, clock=clock,
                                        cache_dir=settings.masters_dir, data_dir=settings.data_dir,
                                        masters_ready=lambda: self.catalog_status != "curated", demo=demo_mode)
        self.hub.listeners.append(self.tangirala.on_quote)
        self.optdesk = OptionsDesk(provider=self.provider, board=self.tangirala, rate=settings.options_rate)
        # Master AI: paper-only multi-agent fund on the board's live data (no order path exists in nexus/masterai)
        isolated = db_path == ":memory:"                  # tests: never touch the real paper book or Google Drive
        drive = None if isolated else Path(env_drive) if (env_drive := os.environ.get("NEXUS_MASTERAI_DRIVE")) else (
            Path("G:/My Drive/antigravity_workspace/nexus_masterai") if Path("G:/My Drive/antigravity_workspace").exists() else None)
        self.master = MasterFund(board=self.tangirala, optdesk=self.optdesk, hub=self.hub, data_dir=settings.data_dir,
                                 rate=settings.options_rate, fetch=self._history_fetch, analyst=self.analyst,
                                 demo=demo_mode, drive_dir=drive, db_file=":memory:" if isolated else None)
        # CIO desk: decision attribution, thesis book, overlap allocator (shadow by default), hedge lab, data recall,
        # stop lab and executable surface. Research hooks on the paper fund; no order path (data/cio.db, its own file)
        self.cio = CioDesk(self.master, settings.data_dir, isolated=isolated)
        self.master.ciodesk = self.cio

        # AI Workflow Studio: drag-and-drop research graphs run in a separate low-priority worker process
        self.flow = FlowService(data_dir=settings.data_dir, drive_dir=drive, board=self.tangirala,
                                services_root=Path(__file__).resolve().parents[1], demo=demo_mode)
        # Agentic recommendations: research/paper ideas from the same live data (pure analytics, no order path)
        self.recs = RecsDesk(board=self.tangirala, optdesk=self.optdesk, master=self.master, flow=self.flow,
                             data_dir=settings.data_dir, demo=demo_mode, isolated=isolated)

        async def _master_quote(q) -> None:
            self.master.on_quote(q)
        self.hub.listeners.append(_master_quote)
        if settings.mode is Mode.LIVE_READ_ONLY and settings.archive_enabled and isinstance(self.provider, DhanLiveProvider):
            self._attach_archive(settings, clock)
        self.tokens: TokenManager | None = None
        if settings.mode is Mode.LIVE_READ_ONLY:
            self.tokens = TokenManager(settings, clock, self._token_rotated,
                                       auth_failed=lambda: bool(getattr(self.provider, "auth_failed", False)),
                                       on_event=self._token_event)

    async def _history_fetch(self, key: str, daily: bool, days: int) -> list[tuple]:
        """Read-only daily / 5-minute history for the Master AI history cache (Dhan charts endpoints)."""
        rest = getattr(self.provider, "rest", None)
        inst = self.catalog.get(key)
        if rest is None or inst is None:
            series = await self.provider.candles(key, "D" if daily else "5", days)
            return [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0) for c in series.candles]
        from .dhan.parse import parse_candles
        from .sessions import IST
        today = datetime.now(timezone.utc).astimezone(IST).date()
        instrument = "INDEX" if inst.segment == "IDX_I" else "EQUITY"
        start, end = (today - timedelta(days=days)).isoformat(), (today + timedelta(days=1)).isoformat()
        if daily:
            payload = await rest.historical(inst.security_id, inst.segment, instrument, start, end)
        else:
            payload = await rest.intraday(inst.security_id, inst.segment, instrument, 5, start, end)
        return [(c.t, c.o, c.h, c.l, c.c, c.v or 0.0) for c in parse_candles(payload, daily)]

    def _attach_archive(self, settings: Settings, clock: Callable[[], datetime]) -> None:
        """Alpha X research archive: fed by the same hub/depth/CAS/news paths as the UI (one Dhan connection)."""
        self.archive = MarketArchive(settings.archive_dir or settings.data_dir / "archive", clock,
                                     min_free_gb=settings.archive_min_free_gb)
        self.hub.listeners.append(self._archive_quote)
        self.depth.on_book = self.archive.on_book
        self.cas.on_cas = self.archive.on_cas
        universe = [i.key for i in self.catalog.universe("IN_LARGECAP_CURATED")]
        self._archive_keys = set(universe)
        self.hub.set_system_keys("archive", set(universe))
        for sym in settings.archive_depth20:
            if inst := self.catalog.find_symbol(sym):
                self.depth.pinned.add((inst.key, 20))
        for sym in settings.archive_depth200[:1]:
            if inst := self.catalog.find_symbol(sym):
                self.depth.pinned.add((inst.key, 200))
        self.archive_scheduler = ArchiveScheduler(self.archive, self.provider, universe, list(settings.archive_options), clock)

    async def _archive_quote(self, q) -> None:
        # The research archive keeps its own universe plus whatever the UI panels open; the ~1,100 Tangirala
        # board instruments are not recorded tick by tick (that would be millions of rows a day).
        if self.archive is not None and (q.key in self._archive_keys or q.key not in self.tangirala.by_key):
            self.archive.on_quote(q)

    async def _token_rotated(self, method: str) -> None:
        if self.archive is not None:
            self.archive.gap(f"access token {method}; feeds reconnect")
        if isinstance(self.provider, DhanLiveProvider):
            await self.provider.token_rotated()
        await self.depth.reset_feeds()
        await self.cas.reset_feeds()
        self.db.audit("dhan_token", method, "access token rotated automatically (value never stored in the database)")

    def _token_event(self, kind: str, message: str) -> None:
        log.info("token event %s: %s", kind, message)
        last = getattr(self, "_last_token_note", None)
        if kind == "token_failed" and last == message[:40]:      # do not repeat the same failure every 5 minutes
            return
        self._last_token_note = message[:40]
        try:
            asyncio.get_running_loop().create_task(self.notifier.system(message))
        except RuntimeError:
            pass

    def _load_masters(self) -> None:
        cache = self.settings.masters_dir
        try:
            n_in = n_us = 0
            p_in, p_us = cache / "dhan_in" / "api-scrip-master-detailed.csv", cache / "dhan_us" / "us-stock-scrip-master.csv"
            if p_in.is_file():
                n_in = self.catalog.load_india_master(p_in)
            if p_us.is_file():
                n_us = self.catalog.load_us_master(p_us)
            self.catalog_status = f"curated + masters (+{n_in} India, +{n_us} US)" if (n_in or n_us) else "curated (no masters cached)"
        except Exception as exc:  # malformed download must not take the app down
            self.catalog_status = f"curated (master load failed: {type(exc).__name__})"
            log.warning("instrument master load failed: %s", exc)

    def _store_news(self, items) -> None:
        self.db.upsert_news("dhan", [i.model_dump(mode="json") for i in items])
        if getattr(self, "archive", None) is not None:
            self.archive.on_news(items)

    def require(self, key: str) -> Instrument:
        inst = self.catalog.get(key)
        if inst is None:
            raise HTTPException(404, f"unknown instrument {key!r}")
        return inst


def create_app(settings: Settings, *, clock: Callable[[], datetime] = utcnow, db_path: str | None = None,
               load_masters: bool = True, run_background: bool = True, serve_web: bool = True) -> FastAPI:
    holder: dict[str, State] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        default_handler = loop.get_exception_handler()

        def quiet_resets(lp, context):   # Windows proactor logs peer-closed sockets as errors
            if isinstance(context.get("exception"), ConnectionResetError):
                return
            if default_handler is not None:
                default_handler(lp, context)
            else:
                lp.default_exception_handler(context)

        loop.set_exception_handler(quiet_resets)
        st = State(settings, clock, db_path, load_masters)
        holder["st"] = st
        app.state.nexus = st
        stop = asyncio.Event()
        tasks: list[asyncio.Task] = []
        await st.provider.start()
        if run_background:
            tasks.append(asyncio.create_task(st.hub.run(stop), name="hub"))

            async def warm_macro() -> None:       # first ribbon/macro view should not wait on FRED
                try:
                    await st.macro.fill_ribbon(await st.provider.ribbon())
                    await st.macro.fill_macro(await st.provider.macro())
                except Exception:
                    log.exception("macro warm-up failed")
            tasks.append(asyncio.create_task(warm_macro(), name="warm-macro"))
            if st.tokens is not None:
                tasks.append(asyncio.create_task(st.tokens.run(stop), name="token-upkeep"))
            if st.archive is not None and st.archive_scheduler is not None:
                tasks.append(asyncio.create_task(st.archive.run(stop), name="archive-flush"))
                tasks.append(asyncio.create_task(st.archive_scheduler.run(stop), name="archive-snapshots"))

            def _preload_stats() -> None:         # statsmodels takes ~30-40 s to import on Windows; pay it off the request path
                try:
                    import statsmodels.stats.multitest  # noqa: F401
                    import statsmodels.tsa.stattools  # noqa: F401
                except Exception:
                    log.exception("statsmodels preload failed")
            async def preload_later() -> None:    # after the startup rush, so first page loads stay fast
                try:
                    await asyncio.wait_for(stop.wait(), timeout=45)
                except asyncio.TimeoutError:
                    await asyncio.to_thread(_preload_stats)
            tasks.append(asyncio.create_task(preload_later(), name="preload-stats"))

            async def housekeeping() -> None:
                last_purge = last_signals = 0.0
                while not stop.is_set():
                    st.alerts.flush_counters()
                    if loop.time() - last_signals > 60:
                        last_signals = loop.time()
                        try:
                            await signals.evaluate_all(st, clock())
                        except Exception:
                            log.exception("signal evaluation failed")
                    try:
                        await st.recorder.flush()
                        st.hub.set_system_keys("recorder", st.recorder.keys if st.recorder.settings["enabled"] else set())
                        if loop.time() - last_purge > 3600:
                            await st.recorder.purge()
                            last_purge = loop.time()
                    except Exception:
                        log.exception("recorder upkeep failed")
                    for svc in (st.depth, st.cas):
                        try:
                            await svc.maintain()
                        except Exception:   # feed upkeep must never stop housekeeping
                            log.exception("%s maintenance failed", type(svc).__name__)
                    st.db.purge_news((clock() - timedelta(days=settings.news_retention_days)).isoformat())
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        pass
            tasks.append(asyncio.create_task(housekeeping(), name="housekeeping"))
            tasks.append(asyncio.create_task(st.strategies.run(stop), name="strategy-desk"))
            tasks.append(asyncio.create_task(st.live_alerts.run(stop), name="live-alerts"))
            tasks.append(asyncio.create_task(st.tangirala.run(stop), name="tangirala-board"))
            tasks.append(asyncio.create_task(st.optdesk.run(stop), name="tangirala-options"))
            tasks.append(asyncio.create_task(st.master.run(stop), name="master-ai"))
            tasks.append(asyncio.create_task(st.recs.run(stop), name="recs-desk"))
            tasks.append(asyncio.create_task(st.cio.run(stop), name="cio-desk"))
        log.info("NEXUS TERMINAL %s started in %s mode (provider=%s)", __version__, settings.mode.value, st.provider.name)
        try:
            yield
        finally:
            stop.set()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            st.alerts.flush_counters()
            await st.depth.stop()
            await st.cas.stop()
            await st.backfill.stop()
            await st.recorder.flush()
            await st.macro.aclose()
            if st.tokens is not None:
                await st.tokens.aclose()
            await st.provider.stop()
            st.flow.stop_worker()
            st.recs.stop()
            st.db.close()

    app = FastAPI(title="NEXUS TERMINAL API", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.add_middleware(LocalGuard, settings=settings)

    def S() -> State:
        return holder["st"]

    # ------------------------------------------------------------ system
    @app.get("/api/v1/health")
    async def health():
        st = S()
        return {"status": "ok", "version": __version__, "contract": CONTRACT_VERSION, "mode": settings.mode.value,
                "provider": st.provider.name, "time": clock().isoformat()}

    @app.get("/api/v1/sessions")
    async def sessions():
        now = clock()
        out = {"IN": session_info("IN", now).model_dump(), "US": session_info("US", now).model_dump()}
        if isinstance(S().provider, DemoProvider):
            out["simulated_clock"] = S().provider.sim_clock()
        return out

    @app.get("/api/v1/providers/health")
    async def provider_health():
        st = S()
        return {"mode": settings.mode.value, "provider": st.provider.status(),
                "capabilities": [c.model_dump(mode="json") for c in st.provider.capabilities()],
                "hub": st.hub.status(), "depth": st.depth.status(), "cas": st.cas.status(), "sockets": st.budget.status(), "macro": st.macro.status(),
                "catalog": {"instruments": len(st.catalog), "status": st.catalog_status},
                "storage": {"engine": "sqlite", "bytes": st.db.size_bytes()},
                "alerts": {"rules": len(st.alerts.rules), "listeners": len(st.alerts.listeners)},
                "token": st.tokens.status() if st.tokens else None,
                "uptime_s": int((clock() - st.started_at).total_seconds())}

    @app.get("/api/v1/archive/status")
    async def archive_status():
        """Alpha X research archive: events per feed, quality flags, files, bytes, free disk, pause state."""
        st = S()
        if st.archive is None:
            return {"enabled": False, "reason": "LIVE_READ_ONLY with NEXUS_ARCHIVE=1 only"}
        return {"enabled": True, **st.archive.status()}

    @app.post("/api/v1/auth/credentials")
    async def set_credentials(body: CredentialsIn):
        """Owner pastes a new Dhan token (and optionally PIN + TOTP key for unattended renewal).
        Verified with Dhan, saved to the git-ignored .env, applied live. Values are never echoed back."""
        st = S()
        if st.tokens is None:
            raise HTTPException(409, "credentials are managed in LIVE_READ_ONLY mode only")
        try:
            res = await st.tokens.set_manual(body.access_token, body.pin, body.totp_secret)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        st.db.audit("dhan_credentials", "owner", "credentials updated from the app (values not stored in the database)")
        return res

    @app.post("/api/v1/auth/renew")
    async def renew_token():
        """Renew the Dhan access token now (normally automatic). Never returns the token itself."""
        st = S()
        if st.tokens is None:
            raise HTTPException(409, "token upkeep runs in LIVE_READ_ONLY mode only")
        return await st.tokens.check(force=True)

    # ------------------------------------------------------- instruments
    @app.get("/api/v1/instruments/search")
    async def search(q: str = Query(min_length=1, max_length=40), limit: int = Query(20, ge=1, le=50)):
        return [i.model_dump() for i in S().catalog.search(q, limit)]

    @app.get("/api/v1/instruments")
    async def instruments_batch(keys: str = Query(min_length=3, max_length=8000)):
        """Metadata for many keys in one call (large watchlists). Unknown keys are skipped; at most 200 per call."""
        wanted = [k for k in dict.fromkeys(keys.split(",")) if k][:200]
        return [i.model_dump() for i in (S().catalog.get(k) for k in wanted) if i is not None]

    @app.get("/api/v1/instruments/{key}")
    async def instrument(key: str):
        return S().require(key).model_dump()

    # ----------------------------------------------------------- market
    @app.get("/api/v1/quotes")
    async def quotes(keys: str = Query(min_length=3, max_length=8000)):
        st = S()
        wanted = [k for k in dict.fromkeys(keys.split(",")) if k][:200]
        for k in wanted:
            st.require(k)
        fresh = {q.key: q for q in await st.provider.quotes(wanted)}
        return [st.hub.with_staleness(fresh[k]).model_dump(mode="json") for k in wanted if k in fresh]

    @app.get("/api/v1/candles")
    async def candles(key: str, interval: str = "5", days: int | None = Query(None, ge=1, le=1500)):
        if interval not in INTERVALS:
            raise HTTPException(422, f"interval must be one of {sorted(INTERVALS)}")
        S().require(key)
        series = await S().provider.candles(key, interval, days)
        return series.model_dump(mode="json")

    @app.get("/api/v1/news")
    async def news(scope: str = Query("all", pattern="^(all|watchlist|instrument)$"), key: str | None = None,
                   limit: int = Query(40, ge=1, le=200)):
        st = S()
        keys = None
        if scope == "watchlist":
            keys = st.db.all_watchlist_keys()
        elif scope == "instrument":
            if not key:
                raise HTTPException(422, "key required for scope=instrument")
            keys = {key}
        return [n.model_dump(mode="json") for n in await st.provider.news(limit, keys)]

    @app.get("/api/v1/movers")
    async def movers(category: str = Query("gainers", pattern="^(gainers|losers|volume)$"),
                     limit: int = Query(8, ge=1, le=50)):
        return [m.model_dump(mode="json") for m in await S().provider.movers(category, limit)]

    @app.get("/api/v1/sectors")
    async def sectors():
        return [s.model_dump(mode="json") for s in await S().provider.sectors()]

    @app.get("/api/v1/macro")
    async def macro():
        st = S()
        return [m.model_dump(mode="json") for m in await st.macro.fill_macro(await st.provider.macro())]

    @app.get("/api/v1/ribbon")
    async def ribbon():
        st = S()
        return [r.model_dump(mode="json") for r in await st.macro.fill_ribbon(await st.provider.ribbon())]

    # --------------------------------------------- macro lab / calendar / curve
    ISO = r"^\d{4}-\d{2}-\d{2}$"

    @app.get("/api/v1/macro/catalog")
    async def macro_catalog():
        return S().macro.catalog()

    @app.get("/api/v1/macro/series")
    async def macro_series(id: str = Query(min_length=2, max_length=24), transform: str | None = Query(None, pattern="^(level|yoy|diff)$"),
                           start: str | None = Query(None, pattern=ISO), vintage: str | None = Query(None, pattern=ISO)):
        if id not in MACRO_SERIES:
            raise HTTPException(404, f"unknown series {id!r}")
        return await S().macro.series(id, transform=transform, start=start, vintage=vintage)

    @app.get("/api/v1/macro/curve")
    async def macro_curve():
        return await S().macro.curve()

    @app.get("/api/v1/macro/calendar")
    async def macro_calendar(days_back: int = Query(7, ge=0, le=60), days_ahead: int = Query(42, ge=1, le=120)):
        return await S().macro.calendar(days_back, days_ahead)

    # ----------------------------------------------------------- options
    @app.get("/api/v1/options/underlyings")
    async def opt_underlyings():
        return option_underlyings(S().catalog)

    @app.get("/api/v1/options/expiries")
    async def opt_expiries(key: str):
        try:
            return {"key": key, "expiries": await S().provider.option_expiries(key)}
        except KeyError as exc:
            raise HTTPException(404, str(exc).strip("'\""))

    @app.get("/api/v1/options/chain")
    async def opt_chain(key: str, expiry: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"),
                        strikes: int = Query(20, ge=3, le=60)):
        try:
            chain = await S().provider.option_chain(key, expiry, strikes)
        except KeyError as exc:
            raise HTTPException(404, str(exc).strip("'\""))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return chain.model_dump(mode="json")

    @app.post("/api/v1/options/strategy")
    async def opt_strategy(body: StrategyIn):
        spec = INDEX_UNDERLYINGS.get(body.underlying_key)
        if spec is None:
            raise HTTPException(404, "options are supported for index underlyings only")
        return analyze_strategy(body, clock(), rate=settings.options_rate, div_yield=spec.div_yield).model_dump(mode="json")

    # ----------------------------------------------------------- research
    @app.get("/api/v1/research/technicals")
    async def research_technicals(key: str):
        st = S()
        inst = st.require(key)
        series = await st.provider.candles(key, "D", 400)
        local = technical_snapshot(series.candles)
        provider_vals, provider_note = await st.provider.technical(key)
        return {"key": key, "symbol": inst.symbol, "local": local, "provider": provider_vals, "provider_note": provider_note,
                "basis": {"interval": "D", "bars": local["bars"], "adjusted": series.adjusted,
                          "prov": series.prov.model_dump(mode="json")},
                "notes": ["Local values: NEXUS reference formulas on the provider's daily candles (docs/QUANT_METHODS.md).",
                          "Provider values can differ: input window, session filtering, adjustment and parameters are Dhan's.",
                          "States are descriptive labels, not recommendations."]}

    @app.get("/api/v1/research/company")
    async def research_company(key: str):
        st = S()
        inst = st.require(key)
        base = {"key": key, "symbol": inst.symbol, "name": inst.name, "sector": inst.sector, "isin": inst.isin}
        if inst.segment not in ("NSE_EQ", "BSE_EQ"):
            return {**base, "available": False, "sections": None,
                    "prov": {"provider": st.provider.name, "status": "UNAVAILABLE", "observed_at": clock().isoformat(),
                             "note": "Company info is documented for NSE/BSE equities only"}}
        data, prov = await st.provider.company(key)
        return {**base, "available": data is not None, "sections": data, "prov": prov.model_dump(mode="json")}

    @app.get("/api/v1/screener")
    async def screener(universe: str = Query("IN_LARGECAP_CURATED", pattern="^(IN_LARGECAP_CURATED|US_CURATED|IN_ALL_EQ|US_ALL)$")):
        st = S()
        if universe in ("IN_ALL_EQ", "US_ALL"):      # full catalog: end-of-day metrics from the local store
            return await asyncio.to_thread(st.backfill.screen, universe)
        insts = st.catalog.universe(universe)
        quotes = {q.key: q for q in await st.provider.quotes([i.key for i in insts])}

        async def one(inst):
            series = await st.provider.candles(inst.key, "D", 400)
            return inst, series, screen_row(series.candles)

        if isinstance(st.provider, DemoProvider):
            # The demo generator is CPU-bound, so gather() would run all 50 back to back in one loop
            # iteration (a multi-second stall for WebSocket flushes). One at a time, yielding in between.
            results = []
            for i in insts:
                results.append(await one(i))
                await asyncio.sleep(0)
        else:
            results = await asyncio.gather(*(one(i) for i in insts))   # I/O-bound; the rate limiter paces it
        rows = []
        for inst, series, metrics in results:
            q = quotes.get(inst.key)
            rows.append({"key": inst.key, "symbol": inst.symbol, "name": inst.name, "sector": inst.sector,
                         "last": q.last if q else None, "change_pct": q.change_pct if q else None,
                         "volume": q.volume if q else None,
                         **{f: metrics.get(f) for f in SCREEN_FIELDS if f not in ("last", "change_pct", "volume")},
                         "bars": metrics.get("bars", 0), "status": (q.prov.status.value if q else "UNAVAILABLE"),
                         "candle_status": series.prov.status.value})
        complete = sum(1 for r in rows if all(r.get(f) is not None for f in SCREEN_FIELDS))
        return {"universe": universe, "rows": rows, "fields": list(SCREEN_FIELDS),
                "coverage": {"members": len(rows), "complete": complete}, "as_of": clock().isoformat(),
                "note": "Curated universe (not official index membership). Metrics from daily candles; see QUANT_METHODS."}

    # -------------------------------------------------------------- depth
    @app.get("/api/v1/depth")
    async def depth(key: str, depth: int = Query(20)):
        if depth not in (20, 200):
            raise HTTPException(422, "depth must be 20 or 200")
        S().require(key)
        return S().depth.snapshot(key, depth).model_dump(mode="json")

    @app.get("/api/v1/depth/slippage")
    async def depth_slippage(key: str, side: str = Query(pattern="^(buy|sell)$"), qty: int = Query(ge=1, le=10_000_000),
                             depth: int = Query(20)):
        if depth not in (20, 200):
            raise HTTPException(422, "depth must be 20 or 200")
        S().require(key)
        return S().depth.slippage(key, depth, side, qty)

    # ------------------------------------------- markets / futures / flows
    @app.get("/api/v1/markets/overview")
    async def markets_overview(market: str = Query("IN", pattern="^(IN|US|GL)$")):
        return await markets.overview(S(), market)

    @app.get("/api/v1/futures")
    async def futures(underlying: str = Query("dhan:IDX_I:13")):
        if underlying not in INDEX_UNDERLYINGS:
            raise HTTPException(422, f"index futures are supported for {sorted(INDEX_UNDERLYINGS)}")
        return await markets.futures_board(S(), underlying, settings.options_rate)

    @app.get("/api/v1/flows")
    async def flows():
        return await markets.holding_flows(S())

    # ------------------------------------------- portfolio / risk / quant / backtest
    @app.get("/api/v1/portfolios")
    async def portfolios():
        return S().db.portfolios()

    @app.post("/api/v1/portfolios", status_code=201)
    async def portfolio_create(body: PortfolioIn):
        try:
            pid = S().db.create_portfolio(body.name.strip())
        except Exception:
            raise HTTPException(409, "a portfolio with that name exists")
        return {"id": pid}

    def _pid(pid: int) -> int:
        if not any(p["id"] == pid for p in S().db.portfolios()):
            raise HTTPException(404, "portfolio not found")
        return pid

    @app.delete("/api/v1/portfolios/{pid}")
    async def portfolio_delete(pid: int):
        return {"deleted": S().db.delete_portfolio(pid)}

    @app.get("/api/v1/portfolios/{pid}")
    async def portfolio_get(pid: int):
        return await workbench.portfolio_summary(S(), _pid(pid))

    @app.post("/api/v1/portfolios/{pid}/transactions", status_code=201)
    async def txn_add(pid: int, body: TxnIn):
        st = S()
        try:
            row = workbench.validate_txn(st, _pid(pid), body.model_dump())
        except PortfolioError as exc:
            raise HTTPException(422, str(exc))
        return {"id": st.db.add_transaction(pid, row)}

    @app.delete("/api/v1/portfolios/{pid}/transactions/{tid}")
    async def txn_delete(pid: int, tid: int):
        st = S()
        rows = [r for r in st.db.transactions(_pid(pid)) if r["id"] != tid]
        try:
            fifo(workbench.to_txns(rows))           # removing a buy must not leave a later sale uncovered
        except PortfolioError as exc:
            raise HTTPException(409, f"cannot delete: {exc}")
        return {"deleted": st.db.delete_transaction(pid, tid)}

    @app.get("/api/v1/portfolios/{pid}/risk")
    async def portfolio_risk_ep(pid: int):
        return await workbench.risk_for(S(), _pid(pid))

    @app.get("/api/v1/broker")
    async def broker():
        try:
            return await workbench.broker_for(S())
        except DhanError as exc:
            return {"available": False, "holdings": [], "positions": [], "funds": {}, "status": "UNAVAILABLE", "note": str(exc)}

    @app.get("/api/v1/quant")
    async def quant(keys: str = Query(min_length=3, max_length=2000), bench: str | None = None):
        st = S()
        ks = [k for k in keys.split(",") if k]
        for k in ks + ([bench] if bench else []):
            st.require(k)
        if len(ks) < 2:
            raise HTTPException(422, "choose at least two instruments")
        return await workbench.quant_for(st, ks, bench)

    @app.post("/api/v1/backtest")
    async def backtest(body: BacktestIn):
        S().require(body.key)
        return await workbench.backtest_for(S(), body.model_dump())

    # ------------------------------------------- paper trading and journal
    @app.get("/api/v1/paper")
    async def paper_account():
        return await S().paper.account()

    @app.post("/api/v1/paper/orders", status_code=201)
    async def paper_order(body: PaperOrderIn):
        try:
            o = await S().paper.submit(body.key, body.side, body.type, body.qty, body.limit_price, body.stop_price, body.note)
        except PaperError as exc:
            raise HTTPException(422, str(exc))
        S().db.audit("paper_order", str(o["id"]), f"{o['side']} {o['qty']} {o['key']} {o['type']} -> {o['status']}")
        return o

    @app.post("/api/v1/paper/orders/{oid}/cancel")
    async def paper_cancel(oid: int):
        return {"cancelled": S().paper.cancel(oid)}

    @app.post("/api/v1/paper/reset")
    async def paper_reset():
        S().db.reset_paper()
        S().db.audit("paper_reset")
        return {"reset": True}

    @app.get("/api/v1/journal")
    async def journal():
        return S().db.journal()

    @app.post("/api/v1/journal", status_code=201)
    async def journal_add(body: JournalIn):
        return {"id": S().db.add_journal(body.text, body.order_id, body.instrument_key, body.tags)}

    # ------------------------------------------------- signals and channels
    @app.get("/api/v1/signals")
    async def signal_rules():
        return {"rules": S().db.signal_rules(), "kinds": signals.KINDS}

    @app.post("/api/v1/signals", status_code=201)
    async def signal_add(body: SignalIn):
        st = S()
        if body.kind not in signals.KINDS:
            raise HTTPException(422, f"kind must be one of {sorted(signals.KINDS)}")
        if body.kind in signals.NEEDS_KEY:
            if not body.instrument_key:
                raise HTTPException(422, "this rule needs an instrument")
            st.require(body.instrument_key)
        params = {**signals.KINDS[body.kind], **(body.params or {})}
        if body.kind == "news_keyword" and not str(params.get("keyword", "")).strip():
            raise HTTPException(422, "a news rule needs a keyword")
        return {"id": st.db.add_signal_rule(body.kind, body.instrument_key, params, body.cooldown_s, body.note)}

    @app.patch("/api/v1/signals/{rid}")
    async def signal_patch(rid: int, body: EnabledIn):
        S().db.update_signal_rule(rid, enabled=body.enabled)
        return {"id": rid, "enabled": body.enabled}

    @app.delete("/api/v1/signals/{rid}")
    async def signal_delete(rid: int):
        return {"deleted": S().db.delete_signal_rule(rid)}

    @app.post("/api/v1/signals/evaluate")
    async def signal_evaluate():
        return {"fired": await signals.evaluate_all(S(), clock())}

    @app.get("/api/v1/notify")
    async def notify_status():
        return S().notifier.status()

    @app.put("/api/v1/notify")
    async def notify_configure(body: NotifyIn):
        try:
            return S().notifier.configure(body.email, body.telegram, body.whatsapp)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/api/v1/notify/test")
    async def notify_test():
        return await S().notifier.test()

    # ------------------------------------------------------------ analyst
    @app.get("/api/v1/analyst")
    async def analyst_status():
        return S().analyst.status()

    @app.put("/api/v1/analyst")
    async def analyst_enable(body: EnabledIn):
        st = S()
        if body.enabled and not st.analyst.configured:
            raise HTTPException(422, "ANTHROPIC_API_KEY is not configured")
        st.db.kv_set("analyst.enabled", body.enabled)
        st.db.audit("analyst_enabled" if body.enabled else "analyst_disabled")
        return st.analyst.status()

    @app.post("/api/v1/analyst/ask")
    async def analyst_ask(body: AskIn):
        try:
            return await S().analyst.ask(S(), body.question)
        except Exception as exc:          # API/network errors: report, redacted, never crash
            return {"available": True, "answer": "", "error": redact(f"{type(exc).__name__}: {exc}", settings.secrets)[:300],
                    "tool_calls": [], "usage": {}}

    # ---------------------------------------------------------- recorder
    @app.get("/api/v1/recorder")
    async def recorder_status():
        return await asyncio.to_thread(S().recorder.status)

    @app.put("/api/v1/recorder")
    async def recorder_configure(body: RecorderIn):
        return S().recorder.configure(body.enabled, body.retention_days)

    @app.get("/api/v1/recorder/ticks")
    async def recorder_ticks(key: str, hours: float = Query(24, gt=0, le=24 * 365)):
        S().require(key)
        since = (clock() - timedelta(hours=hours)).isoformat()
        return {"key": key, "ticks": await asyncio.to_thread(S().db.ticks, key, since)}

    # ------------------------------------------------ store and backfill jobs
    @app.get("/api/v1/store")
    async def store_overview():
        return await asyncio.to_thread(S().backfill.overview)

    @app.post("/api/v1/backfill", status_code=201)
    async def backfill_start(body: BackfillIn):
        try:
            job = await S().backfill.start(body.universe)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        S().db.audit("backfill_started", str(job["id"]), body.universe)
        return job

    @app.post("/api/v1/backfill/{job_id}/cancel")
    async def backfill_cancel(job_id: int):
        return {"cancelled": S().backfill.cancel(job_id)}

    # ---------------------------------------------------- closing auction
    @app.get("/api/v1/cas")
    async def cas(key: str):
        S().require(key)
        return S().cas.snapshot(key)

    # -------------------------------------------------------- watchlists
    @app.get("/api/v1/watchlists")
    async def watchlists():
        return S().db.watchlists()

    @app.post("/api/v1/watchlists/{wid}/items", status_code=201)
    async def watch_add(wid: int, body: WatchItem):
        S().require(body.instrument_key)
        try:
            added = S().db.watchlist_add(wid, body.instrument_key)
        except KeyError:
            raise HTTPException(404, "watchlist not found")
        return {"added": added}

    @app.delete("/api/v1/watchlists/{wid}/items/{key}")
    async def watch_remove(wid: int, key: str):
        return {"removed": S().db.watchlist_remove(wid, key)}

    # ------------------------------------------------------------ alerts
    def _sync_alert_keys() -> None:
        S().hub.set_system_keys("alerts", S().alerts.keys())

    @app.get("/api/v1/alerts")
    async def alerts_list():
        return [r.model_dump(mode="json") for r in S().alerts.rules.values()]

    @app.post("/api/v1/alerts", status_code=201)
    async def alerts_create(body: AlertRuleIn):
        S().require(body.instrument_key)
        rule = S().alerts.create(body)
        _sync_alert_keys()
        return rule.model_dump(mode="json")

    @app.patch("/api/v1/alerts/{rule_id}")
    async def alerts_enable(rule_id: int, body: EnabledIn):
        try:
            rule = S().alerts.set_enabled(rule_id, body.enabled)
        except KeyError:
            raise HTTPException(404, "rule not found")
        _sync_alert_keys()
        return rule.model_dump(mode="json")

    @app.delete("/api/v1/alerts/{rule_id}")
    async def alerts_delete(rule_id: int):
        try:
            S().alerts.delete(rule_id)
        except KeyError:
            raise HTTPException(404, "rule not found")
        _sync_alert_keys()
        return {"deleted": True}

    @app.post("/api/v1/alerts/preview")
    async def alerts_preview(body: PreviewIn):
        return preview(body.rule, body.values)

    @app.get("/api/v1/alerts/events")
    async def alert_events(limit: int = Query(50, ge=1, le=500), unacked: bool = False):
        return S().db.events(limit, unacked)

    @app.post("/api/v1/alerts/events/{event_id}/ack")
    async def alert_ack(event_id: int):
        ok = S().db.ack_event(event_id, clock().isoformat())
        if ok:
            S().db.audit("alert_acknowledged", str(event_id))
        return {"acknowledged": ok}

    # ---------------------------------------------------- strategy desk
    @app.get("/api/v1/strategies")
    async def strategies_board():
        return S().strategies.board()

    @app.get("/api/v1/strategies/{sid}")
    async def strategy_detail(sid: str):
        st = S()
        if sid not in STRATEGY_SPECS:
            raise HTTPException(404, "unknown strategy")
        trades = st.db.strat_trades(strategy=sid, limit=500)
        rep = (st.strategies.replay.get("strategies") or {}).get(sid, {})
        allocs = [a for a in st.db.strat_alloc(2000) if a["strategy"] == sid][:120]
        return {"id": sid, "trades": trades, "replay": rep, "allocations": allocs}

    @app.put("/api/v1/strategies/limits")
    async def strategy_limits(body: LimitsIn):
        return S().strategies.set_limits(body.model_dump(exclude_none=True))

    @app.post("/api/v1/strategies/reset")
    async def strategy_reset():
        S().strategies.reset()
        return {"reset": True}

    @app.post("/api/v1/strategies/replay")
    async def strategy_replay():
        st = S()
        if st.strategies.replay_running:
            return {"started": False, "note": "a replay is already running"}
        st.strategies.replay_running = True
        asyncio.get_running_loop().create_task(st.strategies._replay_job(st.strategies.now_ist().date().toordinal()))
        return {"started": True}

    @app.get("/api/v1/lab")
    async def research_lab():
        st = S()
        allocs = st.db.strat_alloc(600)
        closed = st.db.strat_trades("CLOSED", limit=120)
        return {"opportunities": st.strategies.opportunities(), "allocations": allocs,
                "feedback": [{k: r[k] for k in ("id", "strategy", "symbol", "side", "exit_ts", "net_pnl", "r_mult", "exit_reason", "shadow",
                                                "context_json")} for r in closed],
                "events": list(st.strategies.events)[:100], "state": st.strategies.state, "regime": st.strategies.regime,
                "registry": _model_registry(settings)}

    @app.post("/api/v1/strategies/apply-registry")
    async def apply_registry():
        """Owner action: suspend (shadow-trade) the desk strategies the Colab history says lose. Never promotes anything."""
        reg = _model_registry(settings)
        if not reg.get("loaded"):
            raise HTTPException(404, reg.get("note", "no registry"))
        return S().strategies.apply_history(reg.get("desk_recommendations") or {}, reg.get("run", "?"))

    @app.get("/api/v1/live-alerts")
    async def live_alert_feed(after: int = Query(0, ge=0), category: str | None = Query(None, max_length=30),
                              limit: int = Query(200, ge=1, le=500)):
        return S().live_alerts.feed(after, category, limit)

    @app.get("/api/v1/export/candles")
    async def export_candles(key: str, interval: str = Query("D", pattern=r"^(D|1|5|15|25|60)$"),
                             start: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), end: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$")):
        """Read-only history export for the research engine (LIVE mode). Intraday windows are limited to 90 days
        per call by Dhan; the exporter tool loops. Nothing here can place or modify an order."""
        st = S()
        prov = st.provider
        if not isinstance(prov, DhanLiveProvider) or prov.rest is None:
            raise HTTPException(409, "history export needs LIVE_READ_ONLY mode with Dhan configured")
        inst = st.catalog.get(key)
        if inst is None or not key.startswith("dhan:") or inst.segment == "INX_EQ":
            raise HTTPException(404, "unknown or unsupported instrument")
        d0, d1 = datetime.fromisoformat(start).date(), datetime.fromisoformat(end).date()
        if d1 <= d0 or (interval != "D" and (d1 - d0).days > 90):
            raise HTTPException(422, "end must be after start; intraday windows are at most 90 days")
        instrument = "INDEX" if inst.segment == "IDX_I" else "EQUITY"
        from .dhan.parse import parse_candles
        try:
            if interval == "D":
                payload = await prov.rest.historical(inst.security_id, inst.segment, instrument, start, end)
            else:
                payload = await prov.rest.intraday(inst.security_id, inst.segment, instrument, int(interval), start, end)
        except DhanError as exc:
            raise HTTPException(502, f"Dhan: {exc}") from None
        rows = parse_candles(payload, interval == "D")
        return {"key": key, "symbol": inst.symbol, "interval": interval, "start": start, "end": end,
                "candles": [[c.t, c.o, c.h, c.l, c.c, c.v] for c in rows]}

    @app.get("/api/v1/options/vol")
    async def options_vol(key: str = "dhan:IDX_I:13"):
        from .volcockpit import cockpit
        try:
            return await cockpit(S().provider, key)
        except KeyError as exc:
            raise HTTPException(404, str(exc).strip("'\""))

    @app.get("/api/v1/economy")
    async def economy():
        return await S().economy.cards()

    @app.get("/api/v1/ticker")
    async def ticker():
        return await S().economy.ticker()

    # -------------------------------------------------------- Tangirala Terminal
    @app.get("/api/v1/tt/status")
    async def tt_status():
        st = S()
        return {**st.tangirala.status(), "mode": settings.mode.value, "provider": st.provider.name,
                "stream": (st.provider.status().get("stream") if hasattr(st.provider, "status") else None),
                "server_time": clock().isoformat(timespec="seconds")}

    @app.get("/api/v1/tt/meta")
    async def tt_meta():
        return S().tangirala.meta()

    @app.get("/api/v1/tt/snapshot")
    async def tt_snapshot():
        rows, ver = S().tangirala.snapshot()
        return {"rows": rows, "version": ver}

    @app.get("/api/v1/tt/alerts")
    async def tt_alerts(after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=4000)):
        return {"items": S().tangirala.alerts_after(after, limit)}

    @app.get("/api/v1/tt/alert-days")
    async def tt_alert_days():
        b = S().tangirala
        return {"days": b.store.counts() if b.store else []}

    @app.get("/api/v1/tt/bars")
    async def tt_bars(key: str = Query(min_length=3, max_length=60), tf: str = Query("5m", pattern=r"^(1m|5m|15m|30m|1h|4h|1D)$"),
                      before: int | None = Query(None, ge=0), count: int = Query(600, ge=1, le=5000),
                      inst: str | None = Query(None, pattern=r"^(FUTSTK|FUTIDX|OPTSTK|OPTIDX)$")):
        st = S()
        if inst is None and key not in st.tangirala.by_key:
            st.require(key)
        try:
            return await st.tangirala.bars(key, tf, before, count, inst)
        except DhanError as exc:
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/v1/tt/opt/overview")
    async def tt_opt_overview():
        """Front-expiry summary and smile of every F&O underlying (indices first)."""
        return S().optdesk.overview()

    @app.get("/api/v1/tt/opt/chain")
    async def tt_opt_chain(sym: str = Query(min_length=1, max_length=30, pattern=r"^[A-Z0-9&\-]+$"),
                           exp: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$")):
        """Full chain for one underlying and expiry; asking for it moves it to the front of the (rate-limited) refresh queue."""
        try:
            return S().optdesk.chain(sym, exp)
        except KeyError as exc:
            raise HTTPException(404, f"no F&O underlying {sym!r}") from exc

    # ------------------------------------------------------------------ Master AI (paper fund)
    @app.get("/api/v1/tt/master/state")
    async def master_state():
        return S().master.state_view()

    @app.get("/api/v1/tt/master/equity")
    async def master_equity(days: int = Query(90, ge=1, le=3650)):
        return S().master.equity_view(days)

    @app.get("/api/v1/tt/master/agents")
    async def master_agents():
        return S().master.agents_view()

    @app.get("/api/v1/tt/master/positions")
    async def master_positions():
        return S().master.positions_view()

    @app.get("/api/v1/tt/master/blotter")
    async def master_blotter(limit: int = Query(400, ge=1, le=5000)):
        return S().master.blotter_view(limit)

    @app.get("/api/v1/tt/master/decisions")
    async def master_decisions():
        return S().master.decisions_view()

    @app.get("/api/v1/tt/master/risk")
    async def master_risk():
        return S().master.risk_view()

    @app.get("/api/v1/tt/master/lab")
    async def master_lab():
        return S().master.lab_view()

    @app.get("/api/v1/tt/master/models")
    async def master_models():
        return S().master.models_view()

    @app.get("/api/v1/tt/master/research")
    async def master_research(q: str = Query("", max_length=200)):
        return S().master.research(q)

    @app.get("/api/v1/tt/master/events")
    async def master_events(after: int = Query(0, ge=0)):
        return S().master.events_view(after)

    @app.get("/api/v1/tt/master/governor")
    async def master_governor():
        return S().master.governor_view()

    @app.get("/api/v1/tt/master/execution")
    async def master_execution(days: int = Query(30, ge=1, le=365)):
        return S().master.execution_view(days)

    @app.get("/api/v1/tt/master/rl")
    async def master_rl():
        return S().master.rl_view()

    @app.get("/api/v1/tt/master/shadow")
    async def master_shadow():
        return S().master.shadow_view()

    @app.get("/api/v1/tt/master/evidence")
    async def master_evidence():
        """Per-agent always-valid records, fund tear sheet and ledger reconciliation (statistics run off the event loop)."""
        return await asyncio.to_thread(S().master.evidence_view)

    @app.get("/api/v1/tt/master/factory")
    async def master_factory():
        """The stored strategy-factory run (docs/strategies/factory_2026-12-18.json); None when the file is missing."""
        from .masterai import methods as _methods
        ref = await asyncio.to_thread(_methods.factory_reference)
        return {"available": ref is not None, "run": ref}

    @app.get("/api/v1/tt/master/methods")
    async def master_methods():
        """Methods triage: one verdict per concept in the owner's vocabulary lists (BUILT/ADDED/TESTED/ROADMAP/DISCARD)."""
        from .masterai import methods as _methods
        return await asyncio.to_thread(_methods.methods_view)

    @app.post("/api/v1/tt/master/control")
    async def master_control(req: MasterControl):
        """Owner controls of the PAPER fund. Nothing here can reach a broker."""
        return await S().master.control(req.action, req.body)

    # ------------------------------------------------------------------ AI Workflow Studio
    def _flow():
        return S().flow

    @app.get("/api/v1/flow/catalog")
    async def flow_catalog():
        return await asyncio.to_thread(_flow().catalog)

    @app.get("/api/v1/flow/templates")
    async def flow_templates():
        return _flow().templates()

    @app.get("/api/v1/flow/datasets")
    async def flow_datasets():
        return await _flow().datasets()

    @app.get("/api/v1/flow/dataset")
    async def flow_dataset(id: str = Query(..., pattern=r"^[a-z0-9_]{1,32}$"), sym: str | None = Query(None, max_length=40)):
        try:
            return await _flow().preview(id, sym)
        except (KeyError, FlowError) as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/v1/flow/workflows")
    async def flow_workflows():
        return _flow().list_workflows()

    @app.get("/api/v1/flow/workflows/{wid}")
    async def flow_workflow(wid: str):
        doc = _flow().get_workflow(wid)
        if doc is None:
            raise HTTPException(404, "no such workflow")
        return doc

    @app.put("/api/v1/flow/workflows/{wid}")
    async def flow_save(wid: str, req: FlowSaveIn):
        try:
            return _flow().save_workflow(wid, req.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/v1/flow/workflows/{wid}")
    async def flow_delete(wid: str):
        return _flow().delete_workflow(wid)

    @app.post("/api/v1/flow/run")
    async def flow_run(req: FlowRunIn):
        return await _flow().start_run(req.graph, req.target, req.wid)

    @app.get("/api/v1/flow/runs")
    async def flow_runs():
        return _flow().recent_runs()

    @app.get("/api/v1/flow/runs/{rid}")
    async def flow_run_view(rid: str, since: int = Query(0, ge=0)):
        v = _flow().run_view(rid, since)
        if v is None:
            raise HTTPException(404, "no such run")
        return v

    @app.post("/api/v1/flow/runs/{rid}/cancel")
    async def flow_cancel(rid: str):
        return _flow().cancel(rid)

    @app.get("/api/v1/flow/worker")
    async def flow_worker():
        return _flow().worker_status()

    @app.post("/api/v1/flow/worker/start")
    async def flow_worker_start():
        return await _flow().warm()

    @app.post("/api/v1/flow/worker/restart")
    async def flow_worker_restart(req: FlowWorkerIn):
        return await _flow().restart_worker(req.mode)

    @app.get("/api/v1/flow/published")
    async def flow_published():
        return _flow().published()

    @app.post("/api/v1/flow/export-colab")
    async def flow_export(req: FlowExportIn):
        return await asyncio.to_thread(_flow().export_colab, req.graph, req.name)

    # ---------------------------------------------------------------- agentic recommendations (research / paper only)
    def _recs() -> RecsDesk:
        return S().recs

    @app.get("/api/v1/recs/state")
    async def recs_state():
        return _recs().view()

    @app.get("/api/v1/recs/track")
    async def recs_track():
        return await asyncio.to_thread(_recs().track_view)

    @app.post("/api/v1/recs/settings")
    async def recs_settings(req: RecsSettingsIn):
        return {"settings": _recs().set_settings({k: v for k, v in req.model_dump().items() if v is not None})}

    @app.post("/api/v1/recs/refresh")
    async def recs_refresh():
        _recs().refresh()
        return {"ok": True}

    # ---------------------------------------------------------------- CIO desk (research / paper only, read-only views)
    def _cio() -> CioDesk:
        return S().cio

    @app.get("/api/v1/cio/state")
    async def cio_state():
        return await asyncio.to_thread(_cio().state_view)

    @app.get("/api/v1/cio/triage")
    async def cio_triage():
        return _cio().triage()

    @app.get("/api/v1/cio/thesis")
    async def cio_thesis():
        """Open positions with their thesis, invalidation rule, market/residual P&L split and exit capacity."""
        return await _cio().thesis()

    @app.get("/api/v1/cio/allocation")
    async def cio_allocation():
        return await _cio().allocation()

    @app.get("/api/v1/cio/hedge")
    async def cio_hedge():
        return await _cio().hedge()

    @app.get("/api/v1/cio/attribution")
    async def cio_attribution(days: int = Query(30, ge=1, le=120)):
        return await _cio().attribution(days)

    @app.get("/api/v1/cio/decay")
    async def cio_decay(days: int = Query(60, ge=1, le=365)):
        return await _cio().decay(days)

    @app.get("/api/v1/cio/recall")
    async def cio_recall():
        return await _cio().recall()

    @app.get("/api/v1/cio/stops")
    async def cio_stops(sym: str = Query(..., min_length=1, max_length=40), side: int = Query(1, ge=-1, le=1),
                        r_mult: float = Query(2.0, ge=0.5, le=6.0), hold: int = Query(20, ge=2, le=120),
                        budget: float = Query(10_000.0, ge=100.0, le=1e7), condition: str = Query("all", pattern="^(all|trend)$")):
        """Candidate stops compared on the stock's own daily history (base rates, not a forecast)."""
        return await _cio().stops(sym, side, r_mult, hold, budget, condition)

    @app.get("/api/v1/cio/surface")
    async def cio_surface(sym: str = Query("NIFTY", min_length=1, max_length=40), exp: str | None = Query(None, max_length=12)):
        return await _cio().surface(sym, exp)

    @app.get("/api/v1/cio/price")
    async def cio_price(sym: str = Query(..., min_length=1, max_length=40), exp: str | None = Query(None, max_length=12),
                        legs: str = Query(..., min_length=3, max_length=400)):
        """Package pricer. legs = comma-separated RIGHT:STRIKE:buy|sell:LOTS, e.g. PE:25800:buy:1,PE:25300:sell:1."""
        parsed = []
        for part in legs.split(","):
            bits = part.strip().split(":")
            if len(bits) != 4 or bits[0].upper() not in ("CE", "PE") or bits[2].lower() not in ("buy", "sell"):
                raise HTTPException(422, f"bad leg {part!r}: use RIGHT:STRIKE:buy|sell:LOTS")
            try:
                strike, lots = float(bits[1]), int(bits[3])
            except ValueError as exc:
                raise HTTPException(422, f"bad leg {part!r}") from exc
            if lots < 1 or lots > 500 or strike <= 0:
                raise HTTPException(422, f"bad leg {part!r}: lots 1-500, strike > 0")
            parsed.append({"right": bits[0].upper(), "strike": strike, "side": bits[2].lower(), "lots": lots})
        if len(parsed) > 8:
            raise HTTPException(422, "at most 8 legs")
        return await _cio().price(sym, exp, parsed)

    @app.post("/api/v1/tt/refresh-constituents")
    async def tt_refresh():
        from .tangirala.universe import refresh_files
        st = S()
        res = await asyncio.to_thread(refresh_files, settings.masters_dir / "nse_indices", force=True)
        await asyncio.to_thread(st.tangirala.universe.build, st.catalog._values())
        return {**res, "note": "files refreshed; restart the terminal to re-subscribe changed index members"}

    @app.websocket("/ws/tt")
    async def ws_tt(ws: WebSocket):
        """Board stream: meta + snapshot on connect, then changed rows every 400 ms, alerts as they fire,
        index sparklines every 30 s and a status line every 5 s."""
        st = S()
        b = st.tangirala
        await ws.accept()
        try:
            for _ in range(600):                      # the universe is built a few seconds after startup
                if b.rows:
                    break
                await ws.send_json({"type": "status", **b.status()})
                await asyncio.sleep(1)
            await ws.send_json({"type": "meta", **b.meta()})
            rows, ver = b.snapshot()
            last_alert = b.last_alert_id
            await ws.send_json({"type": "snap", "rows": rows, "alerts": list(b.alerts)[-600:], "sparks": b.sparks()})
            await ws.send_json({"type": "status", **b.status(), "server_time": clock().isoformat(timespec="seconds")})
            tick = 0
            while True:
                await asyncio.sleep(0.4)
                tick += 1
                d, ver2 = b.delta(ver)
                if d:
                    await ws.send_json({"type": "d", "rows": d})
                ver = ver2
                new = b.alerts_after(last_alert)
                if new:
                    last_alert = new[-1]["id"]
                    await ws.send_json({"type": "alerts", "items": new})
                if tick % 75 == 0:
                    await ws.send_json({"type": "spark", "items": b.sparks()})
                if tick % 12 == 0:
                    await ws.send_json({"type": "status", **b.status(), "server_time": clock().isoformat(timespec="seconds")})
        except (WebSocketDisconnect, RuntimeError, ConnectionError):
            pass

    if serve_web:
        @app.get("/tt", include_in_schema=False)
        async def tt_page():
            page = settings.web_dist / "tangirala.html"
            if not page.is_file():
                raise HTTPException(404, "web build missing: run npm run build in apps/web")
            return FileResponse(page)

    # -------------------------------------------------------- websockets
    @app.websocket("/ws/market")
    async def ws_market(ws: WebSocket):
        st = S()
        await ws.accept()
        conn_id = id(ws)

        async def sender(msg: dict) -> None:
            await ws.send_json(msg)

        st.hub.register(conn_id, sender)
        try:
            await ws.send_json({"type": "hello", "mode": settings.mode.value, "provider": st.provider.name})
            while True:
                msg = await ws.receive_json()
                op = msg.get("op") if isinstance(msg, dict) else None
                keys = {k for k in (msg.get("keys") or []) if isinstance(k, str) and st.catalog.get(k)} \
                    if isinstance(msg, dict) else set()
                if op == "subscribe":
                    new = st.hub.subscribe(conn_id, keys)
                    snap = [st.hub.latest(k) for k in new]
                    missing = [k for k, q in zip(new, snap) if q is None]
                    if missing:
                        snap += await st.provider.quotes(missing)
                    items = [q.model_dump(mode="json") for q in snap if q is not None]
                    if items:
                        await ws.send_json({"type": "quotes", "items": items})
                elif op == "unsubscribe":
                    st.hub.unsubscribe(conn_id, keys)
                elif op == "ping":
                    await ws.send_json({"type": "pong", "time": clock().isoformat()})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            st.hub.unregister(conn_id)

    @app.websocket("/ws/alerts")
    async def ws_alerts(ws: WebSocket):
        st = S()
        await ws.accept()

        async def sender(msg: dict) -> None:
            await ws.send_json(msg)

        st.alerts.listeners.add(sender)
        try:
            await ws.send_json({"type": "hello", "simulated": settings.mode is Mode.DEMO})
            while True:
                await ws.receive_text()   # client pings; content ignored
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            st.alerts.listeners.discard(sender)

    if serve_web and settings.web_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.web_dist, html=True), name="web")
    return app
