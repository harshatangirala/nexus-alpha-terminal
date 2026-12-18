# CAL_SPREAD: Index futures calendar spread

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | arb / NIFTY / BANKNIFTY near-month vs next-month futures (long one, short the other) |
| Thesis | The next-month future should sit above the near month by the carry for the extra time, F2 = F1 x exp((r - q)(T2 - T1)). When the spread strays from that by more than the uncertainty in carry plus every charge on four fills, sell the rich month, buy the cheap one, and exit when the spread is back near fair. Relative value, not a riskless arbitrage: the fair carry is a model. |
| Source | Cost-of-carry calendar spreads; Hull ch 5.4-5.6; roll-period spread dynamics in index futures |
| Licence now | **SHADOW**: no backtest evidence: shadow trades first |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: roll flow mispricing near expiry. Near-arbitrage; no backtest exists.

## Evidence

* **Lab (fund's own backtest, needs near- and next-month futures history the cache does not have):** 0 trades, mean N/AR, verdict NO BACKTEST, t N/A against hurdle N/A.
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
