# PARITY_ARB: Put-call-futures parity (conversion / reversal)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | arb / Index monthly options and the same-expiry future: buy future + buy put + sell call, or the reverse |
| Thesis | A call minus a put at the same strike and expiry must equal the future minus the strike, discounted: C - P = (F - K) e^(-rT). When the quotes of all three legs, crossed at the bid and the ask, break that by more than every charge to open and to close before settlement, the difference is locked until expiry. Uses only option-chain snapshots under 25 seconds old taken while the index moved under 3 bp since; such gaps are rare and the agent is expected to trade seldom. |
| Source | Stoll (1969) put-call parity; Kamara & Miller (1995) parity violations; Hull ch 11.4 and 18 |
| Licence now | **PROBATION**: arbitrage: the profit after every charge is computed at entry |
| Licence after this branch is merged (expected at the first review) | **PROBATION (rule: arbitrage)** |

## Economic rationale: who is on the other side

Who pays: nobody takes risk if put-call parity is locked at executable prices. The paper fill uses a futures LTP (no futures bid/ask) and an 18-second-old chain: a 3 bp spot move in 25 s is about 27% of a 31-point lock.

## Evidence

* **Lab (fund's own backtest, needs synchronous option bid/ask history the cache does not have):** 0 trades, mean N/AR, verdict NO BACKTEST, t N/A against hurdle N/A.
* **Live paper record:** none.
* **Shadow record:** none.

## Assumptions and whether Indian data meets them

* Universe = today's listed / F&O stocks: **survivorship not met** (delisted and demoted names are missing).
* Daily candles split/bonus adjusted (verified on BAJFINANCE, HDFCBANK, NESTLEIND, IOC), **not dividend adjusted** in the Dhan cache.
* Arbitrage P&L depends on executable prices for every leg at the same moment; the paper fill uses LTP for futures.
* Market beta: the lab's R is raw, not beta-adjusted, unless the agent has an excess-return measure.

## Kill and promotion rules (after this branch)

* SHADOW -> PROBATION: at least 30 shadow trades (60 after a strongly negative lab) and the always-valid boundary at family error 0.20/23 with mean >= +0.05R; or the lab reaching clustered t >= 2.0.
* PROBATION -> LIVE: at least 25 probation trades clearing the always-valid boundary at family error 0.05/23.
* PROBATION -> SHADOW: P(edge > 0) < 25% after 12 trades, a cumulative loss of 5R, a lab at t <= -3, or (lab-granted licences only) a lab below the probation bar with no live record that clears it.
* LIVE -> SHADOW: a drawdown of 8R or P(edge > 0) < 20% over the last 60 trades (15 at least); LIVE -> PROBATION below 35%.
