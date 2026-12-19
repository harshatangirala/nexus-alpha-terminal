# Nexus Alpha (Tangirala Terminal)

### [Open the public dashboard](https://harshatangirala.github.io/nexus-alpha-production-version/)
### [Try the interactive product demo (simulated data)](https://harshatangirala.github.io/nexus-alpha-production-version/demo/)

The demo walks through every feature (market board, futures and options, AI paper fund, CIO desk, recommendations, workflow studio, alerts, market switch and an Arabic preview) using simulated numbers, clearly marked DEMO.

A delayed, read-only snapshot of our ₹50 lakh **paper** fund: value over time, where the money goes (signal vs execution vs charges), the same-bet check, the thesis book and the triage of 48 ideas. It stays online when the author's computer is off. It is simulated money, not live, and not investment advice. It does not show a profitable strategy, and says so.

> **Status:** prototype built on the Indian market (NSE). US stocks and other emerging markets are planned, and so is an Arabic version. Nothing here places a real order.

---

## About the terminal

Global Market Intelligence · Quantitative Research · Portfolio Intelligence

A local-first, desktop-grade personal financial terminal for Indian and US markets. Stage 1 delivers the
**Global Command Centre**: dockable, resizable panels (watchlist, candlestick chart, intelligence feed, sector
heatmap, global macro, top movers, alerts, data administration), a command palette, exchange clocks and
honest data-status labels on every value. Later stages add options and futures labs, 20/200-level depth, a closing
auction monitor, a macro lab with FRED/ALFRED vintages, a full-catalog screener on a local candle store, portfolios,
risk, a quant lab, backtesting, signal rules, paper trading and an opt-in AI analyst. All 25 workspaces are built.
It is **read-only**: no code path can place, modify or cancel a real order.

![Command centre in DEMO mode (simulated data)](docs/screenshots/command-centre-1920x1080.png)

*Screenshot from DEMO mode. Every price, headline and alert in it is simulated.*

## Prerequisites
- Windows 10/11 (the dev box), Python 3.12 + [uv](https://docs.astral.sh/uv/), Node.js 24 + npm
- Microsoft Edge (used by the end-to-end tests; no browser download needed)

## Quick start (DEMO mode, no credentials)
```powershell
cd NEXUS-TERMINAL
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# open http://127.0.0.1:8730
```
DEMO mode serves a deterministic simulated market. It replays the previous trading day on a simulated clock,
so every timestamp is in the past. All of it is labelled **SIMULATED**.

Development with hot reload: `scripts\dev.ps1`, then open http://127.0.0.1:5173.

Optional, for full-catalog search (about 20k NSE/BSE/US instruments from Dhan's public lists) and the real
index-option calendar, strikes and lot sizes: `scripts\fetch_instrument_masters.ps1`, then restart.

## Live read-only mode (Dhan)
1. **Rotate first.** Credentials that were shared with any chat or AI tool are exposed. Generate a new access
   token on web.dhan.co (Profile → Trading & Data APIs) and regenerate the API key/secret there.
2. Copy `.env.example` to `.env` (git-ignored) and fill `DHAN_CLIENT_ID`, `DHAN_ACCESS_TOKEN`, `NEXUS_MODE=LIVE_READ_ONLY`.
   Type the values yourself. Never paste them into chat, code or docs.
3. Start with `scripts\start.ps1`. Check **Data admin** (rail `DA`): capabilities move from `configured` to
   `verified` on the first successful call; `unauthorized` means the token was rejected.

Access tokens expire every 24 h; the top bar warns when fewer than 3 h remain. Live mode never calls order,
kill-switch, P&L-exit, eDIS or IP endpoints (enforced by an allowlist that is checked before any network I/O).
Values Dhan does not supply (global indices, macro, US candles) show **N/A**.

## What works now
| Area | Status |
|---|---|
| Command centre: shell, dock, palette, watchlist (500 symbols measured), chart, feeds, heatmap, macro monitor, alerts | e2e-tested |
| Markets: India/US/global pages, options lab, futures lab, 20/200 depth, closing auction, holdings flows | demo-tested; live adapters fixture-tested |
| Research: technicals, company, screener (curated + full catalog from the local store), macro lab, calendar, fixed income | demo-tested; FRED/Dhan adapters fixture-tested |
| Portfolio: manual portfolios (exact decimals, FIFO, XIRR, TWR), read-only broker view, risk (VaR/ES, stresses) | tested |
| Quant: correlation, PCA, cointegration with false-discovery control, backtests with costs and walk-forward | tested (incl. a look-ahead test) |
| Intelligence: signal rules, email/Telegram channels (opt-in), AI analyst (opt-in, read-only tools) | tested with fakes; live services unverified |
| Paper trading and journal (simulated fills, no broker path) | tested |
| Data admin: capabilities, WebSocket budget, candle store and backfill jobs, tick recorder | tested |

Optional keys in `.env` (all off when empty): `FRED_API_KEY`, `ANTHROPIC_API_KEY` (+ `NEXUS_AI_MODEL`),
`NEXUS_SMTP_*`, `NEXUS_TELEGRAM_*`, `NEXUS_DHAN_US_STREAM=1` (only with the Global Stocks entitlement). See `.env.example`.

![Backtest, quant lab and risk in DEMO mode (simulated data)](docs/screenshots/backtest-quant-1920x1080.png)

![Options Lab in DEMO mode (simulated chain)](docs/screenshots/options-lab-1920x1080.png)

Full detail and real test output: [`docs/BUILD_STATUS.md`](docs/BUILD_STATUS.md).

## Tests
`powershell -ExecutionPolicy Bypass -File scripts\test.ps1` runs backend pytest (179), web typecheck, vitest (8),
the production build, Playwright end-to-end tests on Edge (17, with screenshots into `docs/screenshots/`) and a
secret scan.

`scripts\perf.ps1` runs the performance checks separately: hub throughput with 500 instruments, and a 30-second
browser soak with 500 streaming symbols in the watchlist (needs the cached instrument masters). Measured numbers
are in BUILD_STATUS.

## Storage and troubleshooting
- Runtime data: `data/` (git-ignored): `nexus.db` (SQLite: watchlists, alert rules and events, audit log, news),
  `cache/` (instrument masters). Back up by copying `data/nexus.db` while the app is stopped.
- Alerts are evaluated by the backend while it runs, even with no browser open. Nothing runs while it is stopped.
- `403 forbidden: host not allowed` means you opened the app via a hostname other than `127.0.0.1` or `localhost`.
- Layout looks broken: rail → ↺ (reset layout), or the palette → `RESET LAYOUT`.

Docs: [product spec](docs/PRODUCT_SPEC.md) · [architecture](docs/ARCHITECTURE.md) ·
[Dhan capabilities](docs/DHAN_CAPABILITIES.md) · [data sources](docs/DATA_SOURCES.md) ·
[repo audit](docs/REPO_AUDIT.md) · [quant methods](docs/QUANT_METHODS.md) · [security](docs/SECURITY.md) ·
[roadmap](docs/ROADMAP.md)

Charts by [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/) (Apache-2.0; attribution logo kept as its licence requires).
