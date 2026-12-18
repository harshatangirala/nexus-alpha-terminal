# Roadmap

Status as of 2026-12-03 (detail and test evidence in BUILD_STATUS).

## Done (DEMO-tested; live adapters fixture-tested)
- **Stage 1** command centre: shell, dock, palette, watchlist, chart, feeds, heatmap, macro monitor, price alerts, data admin.
- **Stage 2** research and data: Options Lab, 20/200 depth and microstructure, closing auction monitor, technicals,
  company snapshot, screener (curated and full catalog via the local daily-candle store and backfill queue), Macro Lab,
  economic calendar, fixed income (FRED/ALFRED), India/US/global market pages, futures lab, institutional holdings,
  US Global Stocks feed (opt-in), tick recording with retention and replay, 500-symbol performance pass.
- **Stage 3** portfolio, risk, quant: manual multi-currency portfolios (Decimal, FIFO, XIRR, TWR) and a read-only broker
  view; VaR/ES, contributions, stresses; correlation, PCA, cointegration with FDR control; backtesting with next-open
  fills, costs and walk-forward.
- **Stage 4** intelligence and paper trading: signal rules (indicator, news, data health), email/Telegram channels
  (opt-in), AI analyst over read-only tools (opt-in), paper trading with a journal.

## Still open
- [ ] Live verification of every adapter with fresh credentials (Dhan, FRED, Anthropic, channels).
- [ ] Exchange holiday calendars; persist the data-quota counter; generate TS types from OpenAPI; code-split the bundle.
- [ ] Reconnect, stale-badge and quota-exhaustion e2e tests against fault-injecting local servers.
- [ ] SEC EDGAR fundamentals for US names; RBI DBIE / MoSPI series for India (documented APIs only).
- [ ] Optional: Postgres/Redis and a worker process once the load needs them (ADR-001/003).

## Stage 5: live execution (not authorized)
Only on a separate explicit request, after compliance review, sandbox testing, static-IP setup, per-order confirmation,
idempotency and reconciliation design. Disabled by default at every layer. Nothing in this repository places orders.
