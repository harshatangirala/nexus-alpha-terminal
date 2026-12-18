# Strategy cards

One card per Master AI agent (generated 2026-12-17) and one for the strategy factory run. Cards are evidence records, not recommendations: **no strategy here has shown an edge that survives costs, clustering and multiple-testing correction in live or out-of-sample paper trading.**

| agent | name | style | licence now | after merge | lab verdict | clustered t | live trades | live net (Rs) |
|---|---|---|---|---|---|---|---|---|
| [ORB](ORB.md) | Opening-range breakout | intraday | SHADOW | SHADOW | NOT WORKING | -1.92 | 9 | -19,017 |
| [VWAP_REV](VWAP_REV.md) | VWAP mean reversion | intraday | SHADOW | SHADOW | NOT WORKING | -17.91 | 39 | -53,075 |
| [VOL_SPIKE](VOL_SPIKE.md) | Volume-burst momentum | intraday | SHADOW | SHADOW | NOT WORKING | -4.11 | 17 | -1,018 |
| [GAP_GO](GAP_GO.md) | Gap and go | intraday | SHADOW | SHADOW | NOT WORKING | -0.69 | 5 | 6,475 |
| [GAP_FADE](GAP_FADE.md) | Gap fade | intraday | SHADOW | SHADOW | NOT WORKING | -0.83 | 4 | -2,863 |
| [PM_MOMO](PM_MOMO.md) | Late-session momentum | intraday | SHADOW | SHADOW | NOT WORKING | -6.49 | 5 | -14,644 |
| [BREAKOUT_52W](BREAKOUT_52W.md) | 52-week-high breakout | swing | PROBATION | SHADOW | PROMISING | 0.77 | 0 | 0 |
| [RSI2_MR](RSI2_MR.md) | RSI-2 pullback in uptrend | swing | SHADOW | SHADOW | NOT WORKING | -0.93 | 1 | 1,296 |
| [TREND_PULLBACK](TREND_PULLBACK.md) | Trend pullback to 20-day EMA | swing | SHADOW | SHADOW | NOT WORKING | -1.24 | 0 | 0 |
| [SQUEEZE](SQUEEZE.md) | Volatility-squeeze breakout | swing | SHADOW | SHADOW | NOT WORKING | -2.72 | 0 | 0 |
| [MOM_12_1](MOM_12_1.md) | 12-1 momentum (monthly) | swing | PROBATION | SHADOW | UNPROVEN | 0.33 | 0 | 0 |
| [LOW_VOL](LOW_VOL.md) | Low-volatility leaders (monthly) | swing | SHADOW | SHADOW | UNPROVEN | -0.00 | 0 | 0 |
| [SECTOR_ROT](SECTOR_ROT.md) | Sector rotation (monthly) | swing | PROBATION | SHADOW | PROMISING | 1.09 | 0 | 0 |
| [TSMOM_FUT](TSMOM_FUT.md) | Futures time-series momentum | swing | SHADOW | SHADOW | NOT WORKING | -4.36 | 0 | 0 |
| [FUT_OI](FUT_OI.md) | Futures open-interest buildup | swing | SHADOW | SHADOW | NO BACKTEST | N/A | 0 | 0 |
| [PAIRS_FUT](PAIRS_FUT.md) | Cointegrated pairs (futures) | swing | PROBATION | SHADOW | PROMISING | 1.60 | 0 | 0 |
| [CARRY_ARB](CARRY_ARB.md) | Cash-futures carry arbitrage | arb | PROBATION | PROBATION | NO BACKTEST | N/A | 1 | 2,543 |
| [VRP_CONDOR](VRP_CONDOR.md) | Index iron condor (volatility risk premium) | options | PROBATION | SHADOW | UNPROVEN | 0.51 | 0 | 0 |
| [LONG_VOL](LONG_VOL.md) | Long straddle when IV is cheap | options | PROBATION | SHADOW | WARMING UP | 0.70 | 0 | 0 |
| [COLAB_NN](COLAB_NN.md) | Colab neural / boosted-tree model | ml | PROBATION | PROBATION | NO BACKTEST | N/A | 0 | 0 |
| [CAL_SPREAD](CAL_SPREAD.md) | Index futures calendar spread | arb | SHADOW | SHADOW | NO BACKTEST | N/A | 0 | 0 |
| [PARITY_ARB](PARITY_ARB.md) | Put-call-futures parity (conversion / reversal) | arb | PROBATION | PROBATION | NO BACKTEST | N/A | 0 | 0 |
| [RESID_REV](RESID_REV.md) | Residual reversal basket (market-neutral) | swing | SHADOW | SHADOW | NOT WORKING | -0.83 | 0 | 0 |

Factory: [FACTORY_2026-12-17.md](FACTORY_2026-12-17.md). Review: [../REVIEW_2026-12-17.md](../REVIEW_2026-12-17.md).
