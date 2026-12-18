# Architecture

```
 Browser (React 19 + TS, Vite 8)                         one tab, many panels
  shell · dockview-react 8 · Lightweight Charts 5 · zustand 5
        │  REST /api/v1/*  (X-Nexus-Client header on writes)
        │  WS /ws/market (ref-counted subscriptions, 250 ms batches) · WS /ws/alerts
        ▼
 FastAPI gateway  127.0.0.1:8730  (LocalGuard: Host + Origin allowlist, CSRF header)
  ├─ MarketHub ── ref counting ── poll/stream ── staleness ── fan-out ──┐
  ├─ AlertService (typed rules, evaluated on every quote, SQLite-backed) ◄┘
  ├─ SocketBudget (Dhan: 5 WebSockets per client) shared by:
  │    DepthService (20/200 levels) · CasService (closing auction) · India feed · US Global Stocks feed (opt-in)
  ├─ Analytics: options · microstructure · research (+ vectorised screen) · indicators · markets (overview,
  │             futures, holdings) · portfolio · risk · quant (statsmodels) · backtest · signals
  ├─ Services:  MacroService (FRED/ALFRED or demo) · BackfillService (store + jobs) · Recorder (ticks, opt-in)
  │             PaperEngine (simulated fills, no broker imports) · Notifier (SMTP/Telegram, opt-in)
  │             Analyst (Anthropic Messages API, local loop, read-only tool allowlist, opt-in)
  ├─ Provider:  DemoProvider (deterministic simulation, NumPy)
  │             DhanLiveProvider ─ DhanRest (read-only allowlist, rate limits, option-chain gate, ≤1,000/quote request)
  │                              ├ DhanIndiaFeed · DhanGlobalFeed · DhanCasFeed · DhanDepthFeed ×(20 | 200)
  │                              └ (all on one ReconnectingFeed base: resubscribe, stop codes, token redaction)
  ├─ InstrumentCatalog (curated fixture + Dhan public masters, index option and future contracts)
  └─ SQLite, 5 migrations: watchlists, alerts, audit, news, daily_bars, jobs, ticks, kv, portfolios,
     transactions, signal_rules, paper_orders, journal                                    data/nexus.db
```

Flow: sources → secure adapters → validated, normalised contracts (`contracts.py`, each value carrying
provenance) → hub and storage → alerts → gateway → docked UI. Credentials stay in the backend. The browser
receives normalised, sanitised events only.

## Decisions (ADRs)
**ADR-001 Modular monolith.** One FastAPI process holds the gateway, hub, alert evaluation and housekeeping, run as
background tasks. A separate worker process is added only when backfill or research jobs need isolation (Stage 2/3).

**ADR-002 Own read-only REST adapter, not the `dhanhq` SDK at runtime.** The SDK's single client object also
exposes order placement and cancellation. It uses blocking `requests` inside an async server, never raises
(errors come back as dicts), and needs the `2.4.0rc1` pre-release for the Pro endpoints. Its feed classes have
defects (see DHAN_CAPABILITIES). `nexus/dhan/rest.py` mirrors the SDK and doc payloads, but every call passes
`endpoints.classify()`, which raises `ReadOnlyViolation` before any I/O. The SDK source (MIT) remains the
reference for payload shapes.

**ADR-003 SQLite and an in-process bus instead of PostgreSQL and Redis (for now).** The app is single-user and
binds to loopback only. The Docker engine was not running on the build machine, and nothing yet needs
multi-process fan-out. Schema changes go through numbered migrations, so a Postgres port changes
`storage.py` only. Revisit when the worker process, tick recording or multi-window fan-out arrives.

**ADR-004 DEMO replays the previous trading day.** Prices are a pure function of (instrument, simulated day,
minute), seeded with BLAKE2 hashes, and use a common market factor (VIX moves inversely). The simulated session
loops on wall-clock minutes, so demo data moves at any hour, every simulated timestamp is in the past, and tests
are reproducible with an injected clock. Trade-off: prices jump back to the open each time the loop wraps (every 6.25 h for India).

**ADR-005 UI stack.** dockview-react 8 (MIT; `dockview-enterprise` deliberately not used), Lightweight Charts 5
(Apache-2.0, attribution logo kept), zustand 5 and plain CSS variables (instead of Tailwind: fewer moving parts,
same tokens). Stage 2 charts (payoff, OI profile, depth curve, liquidity heatmap) are small hand-written SVG and
canvas components. Long tables use a 40-line windowing hook (`useRowWindow`) instead of TanStack Table: at 500 rows
it removed every long task (BUILD_STATUS). ECharts stays deferred until analytical charts (Stage 3) need it.

**ADR-007 CPU-bound work and the event loop.** The gateway is one asyncio process, so CPU-heavy work must not hold
the loop: a 2.6 s screener computation froze every WebSocket flush for its duration. Demo-generator loops yield
between instruments, and live paths are I/O-bound with rate limiters doing the pacing. Anything heavier (backfills,
research jobs) goes to the worker process of ADR-001, not into a request handler.

**ADR-006 Toolchain.** Python 3.12 via uv with `uv.lock`. Node 24 with exact pins and `ignore-scripts=true`.
TypeScript 7.0 (native compiler) passes type-checking. Playwright drives the installed Microsoft Edge, so there is
no browser download.

**ADR-008 AI analyst: local loop on the Messages API.** The analyst's tools read local-only state (quotes from the
owner's Dhan session, portfolios, the store), so the tool loop runs in the backend with a fixed allowlist of read-only
tools, a step cap, untrusted-text wrapping and audit entries, using `anthropic` 2.16.0 with `claude-opus-5-5` and the
server-side refusal fallback. Anthropic-hosted Managed Agents was the alternative (the loop and a sandbox hosted by
Anthropic, beta, session history kept until deleted); it was not chosen for a local-first app whose tools must run
next to local data. Off unless the owner sets `ANTHROPIC_API_KEY` and enables it in the app.

**ADR-009 Paper trading is a separate engine.** `paper.py` fills against NEXUS quotes and imports nothing from
`nexus.dhan`, HTTP or AI clients (a test parses its imports). Real execution would be a different module behind its own
authorization (Stage 5) and must never reuse the paper path.

## Deviations from the suggested layout
- `services/worker/` is not created yet (ADR-001). `packages/contracts/` is replaced by `nexus/contracts.py` plus a
  hand-mirrored `apps/web/src/api/types.ts`. Debt: generate the TS types from `/api/openapi.json`.
- Tests sit with each app (`services/api/tests`, `apps/web/src/**/*.test.ts`, `apps/web/e2e`).
- No `compose.yaml` yet, since the Docker engine is not running. Native scripts cover reproducible startup.

## Local API (not Dhan endpoints; full schema at `/api/docs`)
Market data: `health, sessions, providers/health, instruments(/search, ?keys=, /{key}), quotes, candles, news, movers,
sectors, macro, ribbon, markets/overview, futures, flows, options/(underlyings|expiries|chain), depth(/slippage), cas`.
Research: `research/(technicals|company), screener, macro/(catalog|series|curve|calendar), quant, POST backtest,
POST options/strategy` (pure calculations). Local state: `watchlists, alerts(/events, /preview), signals(/evaluate),
notify, portfolios(/{id}/transactions, /{id}/risk), broker` (read-only GETs upstream), `paper(/orders, /reset)`
(simulated), `journal, store, backfill(/{id}/cancel), recorder(/ticks), analyst(/ask)`. WebSockets: `/ws/market,
/ws/alerts`. Every state-changing request needs `X-Nexus-Client: web`; there is no route to a real order.

## Performance notes (measured, demo mode, build machine)
Backend test suite: 179 tests in about 12 s. Hub with 500 instruments × 3 sockets: poll median 16 ms, flush median
8 ms. Browser with 500 streaming watchlist symbols: no long tasks, worst frame 17 ms, main thread busy 44 ms/s.
Full NSE backfill (3,225 instruments, DEMO): 56 s with a worst event-loop gap of 26 ms. Web bundle: 960 kB JS
(262 kB gzip), not code-split yet. Full table in BUILD_STATUS; rerun with `scripts\perf.ps1`.
