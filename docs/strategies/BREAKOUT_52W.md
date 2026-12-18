# BREAKOUT_52W: 52-week-high breakout

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / F&O stocks, delivery (CNC), long only |
| Thesis | Anchoring to the 52-week high delays reaction to good news; breakouts on volume drift higher. |
| Source | George & Hwang (2004) 52-week high and momentum |
| Licence now | **PROBATION**: backtest PROMISING (avg +0.07R): small size until the live record proves it |
| Licence after this branch is merged (expected at the first review) | **SHADOW (lab evidence below clustered t 2.0)** |

## Economic rationale: who is on the other side

Who pays: investors anchored to the 52-week high (George & Hwang 2004). On 2010-2026 F&O data the factory finds the opposite sign (t -1.9 to -3.9).

## Evidence

* **Lab (fund's own backtest, daily bars; R in excess of NIFTY is the verdict measure (long-only books earn beta)):** 411 trades, mean +0.063R, verdict PROMISING, t 1.03 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade 0.76 -> clustered by entry day 0.77 over 227 days (by week 0.77); daily-P&L Sharpe -0.69/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY 0.14; CAPM alpha -14.6%/yr on Rs 10 L (t -0.93).
* **Strategy factory (independent long/short re-implementation):** best of 4 variants on 214 F&O stocks 2010-2026: HIGH_52W(hold=63,q=0.2) net -2.82 bp/day, Newey-West t -1.91 (hurdle 3.39), latest-half t 1.10, DSR 0.00, family PBO 0.0: **REJECTED**.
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
