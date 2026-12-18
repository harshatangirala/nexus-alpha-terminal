# Dhan data capability matrix for research (G0/G1)

Documented limits come from `docs/reference/dhan-api-docs.md` (export 2026-11-25); engineering status from
`docs/DHAN_CAPABILITIES.md`. "Live 2026-12-03" means the NEXUS Terminal received real data from the owner's
account on that day, before the access token was invalidated at 13:52 IST (see Incidents). Every line must be
re-verified after a new token is installed.

| Lane | Endpoint / feed | Documented limit | Live 2026-12-03 | History available | Research use |
|---|---|---|---|---|---|
| Quote snapshot | `POST /marketfeed/quote` | ≤ 1,000 instruments, 1 req/s | yes | none (snapshot) | seed state, gap recovery |
| India live feed | `wss://api-feed.dhan.co` | 5 connections × 5,000, 100/msg | yes (quotes streamed) | none: **record** | tick/quote lane |
| Daily candles | `POST /charts/historical` | since listing | yes (512 RELIANCE bars) | yes | R1/R2/R10 development (≤ 2024-12-31 for India) |
| Intraday candles | `POST /charts/intraday` | 1/5/15/25/60 min, 5 years, ≤ 90 days per request | yes (15 min) | 5 years | intraday programme |
| Expired options (rolling) | `POST /charts/rollingoption` | 5 years, ATM-relative strikes | not tested | 5 years (not full contract history) | R6 development |
| Option chain | `POST /optionchain` (+ expiry list) | 1 req / 3 s per scrip+expiry; 10 unique scrips / 8 s | yes (NIFTY, 51 rows, Greeks/IV/OI) | none: **record snapshots** | R6 |
| 20-level depth | `wss://depth-api-feed.dhan.co/twentydepth` | 50 instruments per connection | yes (RELIANCE, 20 levels, 13:15 IST) | none: **record** | R5 |
| 200-level depth | `wss://full-depth-api.dhan.co/twohundreddepth` | 1 instrument per connection | yes (RELIANCE, 200 levels) | none: **record** | R5 pilot (1 symbol) |
| Closing auction (CAS) | api-feed codes 23/24 | closing session only | subscribed; no packets outside the auction | none: **record** | auction study |
| News + sentiment (Pro) | `POST /data/newsheadline` | latest ≤ 50; no archive; `stockList` filter | yes (60 items; per-stock stockList filter live-verified 2026-12-03 evening) | none: **record first-seen times** | R4 (India) |
| Movers (Pro) | `POST /data/marketmovers` | ≤ 100 rows | yes | today only | screening context only |
| Technical (Pro) | `POST /data/technical` | latest closed candle | yes | none | feature baseline only |
| Company info | `POST /data/companyinfo` | latest snapshot | yes | none: snapshots before first capture do not exist | fundamentals lane (PIT from first capture) |
| US Global Stocks feed | `wss://global-stocks-api-feed.dhan.co/` | 5 connections | yes (AAPL/NVDA/MSFT/TSLA quotes) | **no US history from Dhan** | US live only; history from licensed vendor |
| Account reads | holdings/positions/funds | 20 req/s | yes (no holdings) | — | reconciliation (later phases) |
| Orders, conditional, kill switch, eDIS, static IP | — | — | **not reachable** (read-only allowlist) | — | none |

Rate limits enforced centrally in the terminal (`services/api/nexus/dhan/ratelimit.py`): quote 1/1.1 s, data 4/s
with a 95,000/day budget, option chain per-scrip gate, one shared 5-socket WebSocket budget.

## Recording plan (G1, starts when a valid token is installed)

* Universe: the curated 50-stock large-cap list (`IN_LARGECAP_CURATED`), quotes streamed all session.
* 20-level depth: up to 10 liquid names; 200-level: 1 name (RELIANCE). Book snapshots sampled at ≤ 1 per second
  per instrument to bound storage.
* Option chain: NIFTY and BANKNIFTY nearest expiry every 60 s in session.
* News every 60 s; company info and technicals once a day after the close; CAS during the closing session.
* Storage budget: measured bytes/day are reported by the recorder; recording pauses with an explicit gap marker
  if free disk falls below the configured floor (C: had 19.6 GB free on 2026-12-03, Drive 17.9 GB).

## Incidents

* **2026-12-03 13:52 IST:** the first automatic `RenewToken` call made by the new token manager succeeded at Dhan
  (the old token was invalidated) but the response shape was not recognised, so the new token was discarded.
  Live data stopped. Fixed the same day (parser accepts the token wherever it appears; tests replay the failure).
  The owner pasted a fresh token the same day and saved PIN + TOTP, so the terminal can now also re-login after an
  expiry without the owner. Dhan issues a renewal by invalidating the old token immediately.
