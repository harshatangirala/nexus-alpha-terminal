# Dhan capability matrix

Contract: `docs/reference/dhan-api-docs.md` (165-document export, 2026-11-25) and
`github.com/dhan-oss/DhanHQ-py` (main = 2.4.0rc1, PyPI stable 2.3.0, read 2026-12-02).

**Account (owner-reported, tested 2026-12-02 with credentials that have since been retired):** Data plan active
until 2027-01-02. Active segment `E` only. DDPI and MTF off. Pro-only technical, movers and news endpoints
answered HTTP 200. Nothing below has been re-verified with fresh credentials. The app shows each capability's
state in Data admin.

| Capability | Endpoint | Documented limit | NEXUS status |
|---|---|---|---|
| Quote snapshot | `POST /marketfeed/quote` | ≤1,000 instruments/req, 1 req/s | adapter + parser (doc sample) tested; live poll path; larger sets are split into paced requests of ≤ 1,000 |
| India live feed | `wss://api-feed.dhan.co` (binary) | 5 conn × 5,000 instr, 100/msg | codec + client tested against a local WS server; wired to hub; not live-verified |
| Intraday candles | `POST /charts/intraday` | 1/5/15/25/60 m, 5 y, ≤90 days/req | adapter + parser tested |
| Daily candles | `POST /charts/historical` | since listing, `toDate` exclusive | adapter + parser tested |
| News (Pro) | `POST /data/newsheadline` | latest ≤50, no archive | adapter + parser tested; stored prospectively (30-day retention) |
| Movers (Pro) | `POST /data/marketmovers` | ≤100 rows | gainers/losers via NIFTY_50 universe; "volume" ranks the curated snapshot (TOP_VOLUME is documented for F&O only) |
| Technical (Pro) | `POST /data/technical` | latest closed candle only | Technicals panel (Dhan column beside NEXUS values); NSE_EQ and IDX_I only; 60 s cache; parser tested on the observed shape |
| Company info | `POST /data/companyinfo` | latest snapshot | Company panel (overview, ratios, shareholding); 6 h cache; parser tested on the documented sample |
| 20 / 200-level depth (200 = Pro) | `wss://depth-api-feed.dhan.co/twentydepth` / `wss://full-depth-api.dhan.co/twohundreddepth` | 50 / 1 instr per conn | Depth panel; codec (12-byte header, 16-byte levels) and 200-level client tested against a local WS server; NEXUS opens one 20-level socket and at most two 200-level sockets; NSE_EQ and NSE_FNO only; not live-verified |
| CAS (Pro) | `wss://api-feed.dhan.co` (codes 23/24) | closing session | Closing auction panel; codec (128-byte packets, 33-byte index packets; recognised by documented size because the annexure lists no response code) and client tested against a local WS server; not live-verified |
| Option chain | `POST /optionchain`, `POST /optionchain/expirylist` | 1 req/3 s per scrip+expiry, 10 unique scrips/8 s | Options Lab; `OptionChainGate` spaces requests 3.2 s per (scrip, expiry) and allows ≤ 9 scrips per 8 s; 3.5 s chain cache, 10 min expiry-list cache; parser tested on the documented sample |
| US feed | `wss://global-stocks-api-feed.dhan.co/` | 5 conn, 5,000 subs (Trade and OHLC separately), 100/request | wired and opt-in (`NEXUS_DHAN_US_STREAM=1`); requestCode 15/17 subscriptions, error 806 = not entitled; tested against a local WS server; not live-verified |
| Account reads | GET /holdings, /positions, /fundlimit (orders, trades, ledger allowlisted, unused) | 20 req/s non-trading | Portfolio → Broker (read-only) view; parsers tolerate the documented `availabelBalance` spelling |
| WebSocket budget | all feeds | 5 per client (6th disconnects the oldest, 805) | NEXUS shares one budget across India, US, depth and CAS feeds and reports refusals |
| Orders, conditional triggers, kill switch, P&L exit, eDIS, static IP | — | — | **blocked by allowlist** (tests cover 21 paths) |
| RenewToken / generateAccessToken | `GET /v2/RenewToken`, `POST auth.dhan.co/app/generateAccessToken` | 24 h tokens | not on the market-data allowlist; called only by `nexus/tokens.py` (see Token lifecycle) |

**Live verification 2026-12-03** (owner's account, before the token was lost at 13:52 IST): quotes, India stream,
daily and intraday candles, news, movers, technical, company info, option chain, 20-level and 200-level depth,
US Global Stocks feed and account reads all returned real data; CAS subscribed (packets only in the auction).
Re-verify after installing a new token.

## Observed vs documented (verify again live)
- Technical data returned key `RSI` with an `action` field for request `RSI_14` (docs show `RSI_14` and `value`).
- News sentiment came back lower-case (`positive`); docs show `NEUTRAL`. NEXUS lower-cases it.
- Quote previous close is inferred from the doc sample (`net_change == last_price − ohlc.close`).
- Daily candle timestamps in the docs are IST midnight. NEXUS normalises them to UTC midnight of that IST date.
- Feed `LTT` and `LUT` epoch semantics are unverified (some brokers send IST-shifted epochs). NEXUS stamps
  `observed_at` itself and does not rely on LTT for staleness.
- Instrument-master `TICK_SIZE` appears to be in paise for India (5.0 means ₹0.05). Kept raw as `tick_size_raw`.
- Header length field in the India feed is ambiguous, so the decoder advances by documented fixed sizes.
- The public detailed master (fetched 2026-12-02) lists NIFTY options with underlying id 26000, while the option-chain
  docs use `UnderlyingScrip` 13 with `IDX_I`. NEXUS sends 13/`IDX_I` as documented; confirm live.
- Expiry calendar in that master: NIFTY weekly on Tuesdays (2026-12-08, -15, -22, -29, 2027-01-05); BANKNIFTY and
  FINNIFTY monthly only; SENSEX weekly on Thursdays (first 2026-12-03). Lot sizes differ per expiry (NIFTY 65,
  BANKNIFTY 30, FINNIFTY 60, SENSEX 20, then 25 for later SENSEX expiries), so NEXUS reads them per expiry.

## SDK findings (why it is not used at runtime)
- The docs' "Python SDK" page uses method names that do not exist (`get_ltp`, `get_quote`, `get_historical_data`,
  `get_option_chain`). Real names: `ticker_data`, `quote_data`, `historical_daily_data`, `intraday_minute_data`, `option_chain`.
- `OrderUpdate.connect_order_update` prints the auth message, including the access token, to stdout.
- `FullDepth`: disconnect reason read from the wrong offset; `subscribe_symbols` uses `ws.closed` (removed in
  websockets ≥ 14); 200-level URL differs from the docs; `get_data()` returns formatted strings.
- `MarketFeed` returns prices as formatted strings and `HH:MM:SS` times without a date.
- `place_order` rejects `amoTime=PRE_OPEN`, which the docs allow. `open_browser_for_tpin` uses `/edis/form` (docs: `/edis/bulkform`).
- Forever (GTT) orders exist in the SDK but are absent from this docs export.
- Docs snippet bug: the market-hours check uses `15 * 30` instead of `15 * 60 + 30`.

## Token lifecycle
Tokens last 24 h. `GET /RenewToken` renews only still-active Dhan Web tokens. TOTP generation is limited to once
per 2 minutes. NEXUS reads the JWT `exp` locally, stops calling after an auth error (no retry storm) and, since
2026-12-03 (owner request), keeps the token alive itself (`services/api/nexus/tokens.py`, its own HTTP client, not
the read-only allowlist): `RenewToken` when < 6 h remain; `generateAccessToken` with PIN + TOTP after an expiry if
`DHAN_PIN`/`DHAN_TOTP_SECRET` are set; new tokens are written to `.env` atomically and applied live; hand edits to
`.env` are picked up within a minute; the top-bar "Dhan" pill takes a pasted token.

**Observed live 2026-12-03:** a successful `RenewToken` invalidates the old token at once, and an invalidated token
is answered with HTTP 400 `DH-906` "Invalid Token" (errorType `Order_Error`), now classified as an auth error. The
first automatic renewal lost the new token because its response shape was not recognised; the parser now accepts
the token wherever it appears and logs only the response's key names on failure.
