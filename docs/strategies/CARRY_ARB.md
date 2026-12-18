# CARRY_ARB: Cash-futures carry arbitrage

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | arb / Buy the stock (CNC) and sell its near-month future; hold to convergence |
| Thesis | A future must converge to the stock at expiry. When it trades above fair value S*exp((r-q)T) by more than every charge on both legs, buying the stock and selling the future locks in the difference. |
| Source | Cost-of-carry arbitrage; Hull ch 5 |
| Licence now | **PROBATION**: arbitrage: the profit after every charge is computed at entry |
| Licence after this branch is merged (expected at the first review) | **PROBATION (rule: arbitrage)** |

## Economic rationale: who is on the other side

Who pays: nobody takes risk: cash-and-carry locks the basis at entry. Risks are execution (legs not filled together), dividends inside the window and margin funding.

## Evidence

* **Lab (fund's own backtest, needs futures basis history the cache does not have):** 0 trades, mean N/AR, verdict NO BACKTEST, t N/A against hurdle N/A.
* **Live paper record:** 1 trades, net Rs 2,543 (charges Rs 1,237), mean +0.60R.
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
