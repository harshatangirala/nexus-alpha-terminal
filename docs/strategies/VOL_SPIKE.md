# VOL_SPIKE: Volume-burst momentum

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | intraday / F&O stocks, intraday (MIS), long and short |
| Thesis | An unusual volume burst with a strong close signals informed flow that keeps pushing for a while. |
| Source | Gervais, Kaniel & Mingelgrin (2001) volume premium; Fehle-Zdorovtsov (SSRN 298092) for the reversal risk |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.10R, t -4.4): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: participants who react late to an unusual-volume print. No clear risk-bearing reason it should persist intraday.

## Evidence

* **Lab (fund's own backtest, 5-minute bars, about 40 sessions):** 1601 trades, mean -0.103R, verdict NOT WORKING, t -4.40 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -4.36 -> clustered by entry day -4.11 over 39 days (by week -7.26); daily-P&L Sharpe -10.41/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY 0.85; CAPM alpha -464.0%/yr on Rs 10 L (t -9.42).
* **Strategy factory (independent long/short re-implementation):** best of 4 variants on 214 F&O stocks 2010-2026: VOL_SHOCK(hold=21,q=0.2,win=5) net +2.90 bp/day, Newey-West t 4.76 (hurdle 3.39), latest-half t 3.05, DSR 0.99, family PBO 0.07: **SHADOW CANDIDATE**.
* **Live paper record:** 17 trades, net Rs -1,018 (charges Rs 4,148), mean -0.01R.
* **Shadow record:** 3 trades, mean +1.18R.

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
