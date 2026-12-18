# RESID_REV: Residual reversal basket (market-neutral)

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / Stock futures, one lot each: long the 2 largest 5-day residual losers, short the 2 largest winners |
| Thesis | Over a week, the part of a stock's move not explained by the market or its industry tends to partly reverse: liquidity providers are paid for absorbing order imbalances. A basket long the biggest residual losers and short the biggest winners (industry-demeaned, |z| >= 1.5) is close to market- and industry-neutral; it is held five sessions with a 1R basket stop. |
| Source | Lehmann (1990); Jegadeesh (1990); Da, Liu & Schaumburg (2014) A closer look at the short-term return reversal |
| Licence now | **SHADOW**: no backtest evidence: shadow trades first |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: liquidity demanders pushing a stock away from its industry (Avellaneda & Lee 2010). On 2010-2026 F&O data it worked until 2018 and earns nothing since (latest-half t 0.5-1.7).

## Evidence

* **Lab (fund's own backtest, cash closes with futures charges, 1 bp a side, equal Rs 5 lakh legs; 1R = 1.5% of gross; survivorship applies):** 128 trades, mean -0.047R, verdict NOT WORKING, t -0.38 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -0.83 -> clustered by entry day -0.83 over 129 days (by week -0.81); daily-P&L Sharpe -0.50/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY 0.05; CAPM alpha -14.9%/yr on Rs 10 L (t -0.81).
* **Strategy factory (independent long/short re-implementation):** best of 12 variants on 214 F&O stocks 2010-2026: RESID_REV(hold=5,look=5,q=0.2) net +3.09 bp/day, Newey-West t 5.66 (hurdle 3.39), latest-half t 1.52, DSR 1.00, family PBO 0.04: **REJECTED**.
* **Live paper record:** none.
* **Shadow record:** none.

## Assumptions and whether Indian data meets them

* Universe = today's listed / F&O stocks: **survivorship not met** (delisted and demoted names are missing).
* Daily candles split/bonus adjusted (verified on BAJFINANCE, HDFCBANK, NESTLEIND, IOC), **not dividend adjusted** in the Dhan cache.
* Lab sample about 3 years of daily bars and about 40 sessions of 5-minute bars: one regime.
* Market beta: the lab's R is raw, not beta-adjusted, unless the agent has an excess-return measure.

## Kill and promotion rules (after this branch)

* SHADOW -> PROBATION: at least 30 shadow trades (60 after a strongly negative lab) and the always-valid boundary at family error 0.20/23 with mean >= +0.05R; or the lab reaching clustered t >= 2.0.
* PROBATION -> LIVE: at least 25 probation trades clearing the always-valid boundary at family error 0.05/23.
* PROBATION -> SHADOW: P(edge > 0) < 25% after 12 trades, a cumulative loss of 5R, a lab at t <= -3, or (lab-granted licences only) a lab below the probation bar with no live record that clears it.
* LIVE -> SHADOW: a drawdown of 8R or P(edge > 0) < 20% over the last 60 trades (15 at least); LIVE -> PROBATION below 35%.
