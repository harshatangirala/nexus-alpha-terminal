# TSMOM_FUT: Futures time-series momentum

*Card generated 2026-12-17 from the live snapshot at 22:53 IST (GET only), the offline lab re-score and the factory run. Paper fund only; no live order path exists.*

| | |
|---|---|
| Style / instruments | swing / Stock futures (near month), long and short |
| Thesis | Assets that have risen over 1-12 months tend to keep rising and fallers keep falling (time-series momentum). All four look-backs must agree and price must sit on the right side of its 50- and 200-day averages. |
| Source | Moskowitz, Ooi & Pedersen (2012) Time series momentum; Hurst, Ooi & Pedersen (2017) A century of evidence |
| Licence now | **SHADOW**: backtest NOT WORKING (avg -0.09R, t -5.6): shadow trades only, no capital, until its shadow record turns positive |
| Licence after this branch is merged (expected at the first review) | **SHADOW** |

## Economic rationale: who is on the other side

Who pays: hedgers paying for trend-following insurance (Moskowitz, Ooi & Pedersen 2012). Works across asset classes over decades; single-stock futures over 3 years is far too narrow to see it.

## Evidence

* **Lab (fund's own backtest, cash prices with futures charges; trades every qualifying stock (live takes the strongest 4)):** 3152 trades, mean -0.086R, verdict NOT WORKING, t -5.59 against hurdle 2.97.
* **Re-scored with independence by session (this review):** t per trade -6.04 -> clustered by entry day -4.36 over 475 days (by week -3.74); daily-P&L Sharpe -2.89/yr; deflated Sharpe with 18 trials 0.00, with 135 trials 0.00; beta to NIFTY -0.08; CAPM alpha -72.7%/yr on Rs 10 L (t -2.71).
* **Strategy factory (independent long/short re-implementation):** best of 4 variants on 214 F&O stocks 2010-2026: IDX_TSMOM(hold=21,look=21) net +0.22 bp/day, Newey-West t 0.18 (hurdle 3.39), latest-half t 1.01, DSR 0.01, family PBO 0.84: **REJECTED**.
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
