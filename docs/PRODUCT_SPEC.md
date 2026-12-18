# Product specification (working summary)

Source of truth: `docs/reference/NEXUS_TERMINAL_Claude_Code_Master_Prompt.md`. This file records how it is being
interpreted and what each stage ships.

## Product
NEXUS TERMINAL is a single-user, local-first, desktop-grade financial intelligence workspace for Indian and US
markets. It is a personal research tool. It does not claim Bloomberg-equivalent coverage or latency, and it
offers no investment advice.

Operating modes: **DEMO** (deterministic simulated market, the default), **LIVE_READ_ONLY** (Dhan read-only
endpoints), **PAPER** (Stage 4, simulated execution). Real execution is Stage 5 and is not authorized.

## Visual system (implemented in `apps/web/src/theme.css`)
| Token | Value | Use |
|---|---|---|
| background / panel / elevated / separator | `#090E16` / `#101824` / `#162130` / `#263344` | surfaces |
| text primary / secondary | `#E5ECF4` / `#9AA9BB` | text |
| cyan `#45D8D0` · green `#39D9A0` · rose `#FB7185` · amber `#E9B949` | active tools · up · down · warnings |
| violet `#A78BFA` | simulated-data marker (added so SIMULATED never looks like LIVE) |

- Fonts: Inter, falling back to Segoe UI. Numbers use JetBrains Mono, then Cascadia Mono, then Consolas, with tabular numerals. No CDN fonts.
- Density: compact, normal or comfortable. Colour-vision-friendly palette (blue/orange) in the ⚙ menu.
- Direction is never shown by colour alone: values carry a sign, an arrow (▲▼•) and text. Status is a labelled tag with an icon.
- Corners are 4 px with subtle borders. No glassmorphism, gradients or decorative animation.

## Shell (Stage 1)
- Top bar: wordmark, command palette (Ctrl/Cmd+K), IST and ET clocks (DST-aware) with session state, simulated
  clock in DEMO, display preferences, mode badge, token-expiry and "not configured" warnings, stream dot.
- Ribbon: NIFTY 50, SENSEX, BANK NIFTY, INDIA VIX (Dhan); S&P 500, NASDAQ, Dow, VIX, USD/INR, gold, Brent, US 10Y
  (no licensed source yet, so N/A in live mode and simulated in demo).
- Left rail: all 25 workspaces. Built ones focus their panel; planned ones are disabled and show their stage.
- Dock: drag, dock, resize, tab, float and maximize. The layout is saved per browser (versioned, with corrupt/old-schema fallback).
  Link groups A and B: panels in the same group follow the same instrument.
- Status bar: stream state, last tick age, subscription count, provider, daily data quota (live), catalog size, storage.
- Default home: watchlist 22%, chart 53% and intelligence feed 25% across the top; sector heatmap, global macro,
  top movers and risk & alerts (with data admin as a tab) along the bottom.

## Panel contract
Every data panel shows its source, its as-of time (exchange time when supplied) and one status:
`LIVE`, `DELAYED`, `CLOSED`, `STALE`, `SIMULATED` or `N/A`. It also has loading, empty and error states. A failed
refresh keeps the last good data and says so. Panels never mix demo and live values.

## Workspaces by stage
| # | Workspace | Stage | Current state (2026-12-03) |
|---|---|---|---|
| 1 | Global Command Centre | 1 | built |
| 2–4 | India / US markets, Global assets | 2 | built: indices, breadth, leaders/laggards, sectors, FX/commodities/rates |
| 5–6 | Chart Lab, Heatmaps | 1 | built (drawing tools and correlation maps not yet) |
| 7 | Screener | 2 | built: curated universes and full catalog from the local daily-candle store |
| 8 | Company Intelligence | 2 | built: Dhan snapshot and technicals (SEC EDGAR for US not yet) |
| 9–10 | Options Lab, Futures Lab | 2 | built: chains, Greeks, PCR, max pain, payoff; futures basis, carry, fair value, calendar spreads |
| 11–12 | Microstructure, Closing Auction Monitor | 2 | built: 20/200 depth analytics; IEP, imbalance, auction depth, indicative indices |
| 13–15 | Macro Lab, Economic Calendar, Fixed Income | 2 | built on FRED/ALFRED (vintages, YoY, release dates, Treasury curve) |
| 16 | News Intelligence | 1 | built (dedup and clustering not yet) |
| 17 | Institutional Money Flow | 2 | built as quarterly FII/DII holding changes (daily flows: no licensed source) |
| 18–21 | Portfolio, Risk, Quant Lab, Backtesting | 3 | built |
| 22 | AI Research Analyst | 4 | built, opt-in, read-only tools |
| 23 | Alert Command Centre | 4 | built: price alerts, signal rules, email/Telegram (opt-in) |
| 24 | Paper Trading & Execution | 4 | paper trading and journal built; live execution not authorized |
| 25 | Data Administration | 2 | built: capabilities, socket budget, store, backfills, recorder |
| — | Live execution | 5 | not authorized |
