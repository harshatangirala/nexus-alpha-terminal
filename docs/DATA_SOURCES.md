# Data sources

| Need | Source | Status | Notes |
|---|---|---|---|
| Indian quotes, candles, depth (20/200), option chains, news, movers, technical values, company info (Pro) | Dhan v2 | live adapters built and fixture-tested; **not yet live-verified** | read-only allowlist; see DHAN_CAPABILITIES |
| Instrument identifiers (India, US) | Dhan public instrument masters (CSV, no login) | in use | `scripts/fetch_instrument_masters.ps1`; curated 65-instrument fixture committed |
| US live prices | Dhan Global Stocks feed | built, opt-in (`NEXUS_DHAN_US_STREAM=1`) | verify the entitlement before enabling |
| US history and fundamentals | not provided by Dhan docs | unavailable | licensed provider or SEC EDGAR (fundamentals) later |
| Global indices, FX, commodities, rates (live mode) | FRED end-of-day series | built, needs `FRED_API_KEY` | shown as DELAYED with the observation date; gold stays N/A (FRED dropped LBMA gold); some series (e.g. SP500) carry their own licence terms |
| US macro with vintages, US release calendar, Treasury curve | FRED / ALFRED | built, needs `FRED_API_KEY` | 100 requests/min client cap |
| India macro | India CPI and 10Y via OECD MEI on FRED (monthly); RBI DBIE, MoSPI | partly built / planned | documented APIs or sanctioned exports only |
| AI analyst | Anthropic API (`claude-opus-5-5`) | built, opt-in (`ANTHROPIC_API_KEY`) | the question and the tool results used are sent to Anthropic |
| Alert channels | your SMTP server; Telegram Bot API; WhatsApp via CallMeBot (free, personal use, third party) | built, opt-in | alert text only |
| Corporate filings (US) | SEC EDGAR APIs | planned | fair-access policy, declared User-Agent |
| Corporate actions, index membership, FII/DII (India) | NSE/BSE official or licensed | planned | no private-endpoint scraping |
| Demo market | `nexus/demo.py` | in use | deterministic simulation; never mixed with live |

## Rules
- Every value carries provider, status and timestamps. Missing coverage is N/A, never an invented number.
- No undocumented scraping, browser-cookie extraction or paywall bypass. Open-source code grants no market-data licence.
- Retention is prospective only: Dhan news is stored locally for 30 days (`NEXUS_NEWS_RETENTION_DAYS`). Whether the
  Dhan subscription allows local storage or redistribution has **not been verified**: check before sharing or
  exporting anything.
- No paid subscription is enabled without the owner's approval.
