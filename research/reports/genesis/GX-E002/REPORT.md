# GX-E002: Evolutionary vs random factor search on the v3 US universe

*Exploratory, automated run. State: REVIEWED. Decision of the automated auditor: **REJECT** (a human must review before anything becomes a candidate).*

**Hypothesis.** Genetic programming over typed causal expressions finds 5-session cross-sectional factors whose rank IC survives later windows better than random search at an equal budget (R10).

**Data.** nav3_bars_66.zip (50 v3 stocks, daily OHLCV); market US; universe 50 v3 stocks; information dates up to 2026-10-09.

**Design.** fit 2016-10-10..2020-12-31; evaluate 2021, 2022-23, 2024-01..2026-08 (all previously seen: exploratory). Budget 1500 evaluations per method; total trials 3000; null hurdle for the largest |t| among that many trials ≈ 4.00.

## Auditor findings

* no factor positive with Holm p < 0.05 and |t| above the search-size hurdle 4.00 in every evaluation window
* best-factor net excess return CI includes 0 or below in 6/6 windows
* mean last-window IC of top factors: genetic +0.0145 vs random +0.0136 at equal budget
* survivors: none

## random search: distinct top 10 (evaluated 1500, valid 1426)

| Expression | Size | Fit IC | y2021 IC (t, Holm p) | y2022_23 IC (t, Holm p) | y2024_26 IC (t, Holm p) |
|---|---|---|---|---|---|
| `mul(ret, neg(gap))` | 4 | +0.0450 | -0.0230 (-0.73, 1.00) | -0.0133 (-0.61, 1.00) | -0.0190 (-1.19, 0.99) |
| `lag(range, 5)` | 2 | +0.0424 | +0.0124 (+0.45, 1.00) | +0.0153 (+0.57, 1.00) | +0.0139 (+0.82, 0.99) |
| `ts_mean(ts_max(delta(range, 10), 20), 10)` | 4 | +0.0419 | +0.0000 (+0.00, 1.00) | +0.0161 (+0.75, 1.00) | +0.0343 (+1.82, 0.55) |
| `cs_rank(ts_mean(range, 20))` | 3 | +0.0394 | -0.0107 (-0.31, 1.00) | +0.0230 (+0.68, 1.00) | +0.0413 (+1.93, 0.48) |
| `lag(ts_max(range, 60), 60)` | 3 | +0.0374 | -0.0041 (-0.22, 1.00) | +0.0146 (+0.54, 1.00) | +0.0216 (+1.29, 0.99) |
| `lag(range, 60)` | 2 | +0.0368 | -0.0011 (-0.05, 1.00) | +0.0158 (+0.59, 1.00) | +0.0305 (+1.71, 0.61) |
| `lag(gap, 60)` | 2 | +0.0351 | -0.0107 (-0.42, 1.00) | -0.0149 (-0.58, 1.00) | -0.0307 (-1.52, 0.77) |
| `sub(sdiv(ts_sum(gap, 2), ts_std(open, 2)), slog(mul(gap, close)))` | 10 | +0.0387 | -0.0345 (-1.51, 1.00) | -0.0048 (-0.29, 1.00) | +0.0218 (+1.23, 0.99) |
| `ts_sum(ts_rank(high, 60), 60)` | 3 | +0.0351 | -0.0053 (-0.14, 1.00) | +0.0001 (+0.00, 1.00) | -0.0159 (-0.86, 0.99) |
| `ts_std(range, 10)` | 2 | +0.0329 | -0.0352 (-1.39, 1.00) | +0.0119 (+0.51, 1.00) | +0.0382 (+2.24, 0.25) |

## genetic search: distinct top 10 (evaluated 1500, valid 1453)

| Expression | Size | Fit IC | y2021 IC (t, Holm p) | y2022_23 IC (t, Holm p) | y2024_26 IC (t, Holm p) |
|---|---|---|---|---|---|
| `lag(lag(ts_mean(range, 2), 60), 60)` | 4 | +0.0525 | -0.0172 (-0.58, 1.00) | +0.0570 (+2.13, 0.33) | +0.0214 (+1.21, 1.00) |
| `lag(lag(add(ts_sum(range, 10), ts_max(ret, 20)), 60), 60)` | 7 | +0.0474 | +0.0008 (+0.03, 1.00) | +0.0373 (+1.20, 1.00) | +0.0327 (+1.65, 0.88) |
| `ts_max(lag(mul(ts_max(high, 60), sdiv(gap, close)), 60), 2)` | 8 | +0.0459 | +0.0128 (+0.46, 1.00) | -0.0070 (-0.32, 1.00) | +0.0024 (+0.13, 1.00) |
| `ts_max(lag(lag(delta(range, 5), 60), 60), 2)` | 5 | +0.0442 | -0.0149 (-0.53, 1.00) | +0.0179 (+0.86, 1.00) | -0.0167 (-1.05, 1.00) |
| `lag(cs_rank(ts_min(range, 10)), 60)` | 4 | +0.0428 | +0.0030 (+0.11, 1.00) | +0.0062 (+0.20, 1.00) | +0.0199 (+1.13, 1.00) |
| `lag(add(range, range), 5)` | 4 | +0.0424 | +0.0124 (+0.45, 1.00) | +0.0153 (+0.57, 1.00) | +0.0139 (+0.82, 1.00) |
| `lag(lag(ts_mean(gap, 60), 60), 60)` | 4 | +0.0411 | +0.0109 (+0.38, 1.00) | +0.0154 (+0.81, 1.00) | +0.0350 (+1.98, 0.48) |
| `lag(lag(lag(ts_sum(range, 10), 60), 60), 60)` | 5 | +0.0415 | +0.0070 (+0.19, 1.00) | +0.0354 (+1.18, 1.00) | +0.0268 (+1.45, 1.00) |
| `lag(lag(ts_max(gap, 10), 60), 60)` | 4 | +0.0408 | -0.0177 (-0.66, 1.00) | +0.0411 (+1.70, 0.81) | +0.0120 (+0.58, 1.00) |
| `lag(lag(delta(range, 5), 60), 60)` | 4 | +0.0406 | -0.0006 (-0.03, 1.00) | +0.0139 (+0.69, 1.00) | -0.0021 (-0.13, 1.00) |

## Economics of each method's best factor (top-10 long-only vs equal weight, net of costs, weekly)

| Method:window | Expression | Net ann. | EW ann. | Excess ann. [95% CI] | p | Turnover |
|---|---|---|---|---|---|---|
| random:y2021 | `mul(ret, neg(gap))` | +0.183 | +0.243 | -0.044 [-0.217, +0.129] | 0.64 | 0.76 |
| random:y2022_23 | `mul(ret, neg(gap))` | +0.151 | +0.034 | +0.112 [-0.023, +0.265] | 0.11 | 0.75 |
| random:y2024_26 | `mul(ret, neg(gap))` | +0.126 | +0.192 | -0.052 [-0.173, +0.058] | 0.34 | 0.79 |
| genetic:y2021 | `lag(lag(ts_mean(range, 2), 60), 60)` | +0.274 | +0.243 | +0.034 [-0.143, +0.208] | 0.71 | 0.54 |
| genetic:y2022_23 | `lag(lag(ts_mean(range, 2), 60), 60)` | +0.027 | +0.034 | +0.017 [-0.184, +0.230] | 0.93 | 0.49 |
| genetic:y2024_26 | `lag(lag(ts_mean(range, 2), 60), 60)` | +0.314 | +0.192 | +0.114 [-0.069, +0.302] | 0.25 | 0.58 |

## Limitations

* All evaluation windows were already seen by earlier NEXUS studies: exploratory only.
* 50 large US stocks; bar-level fills with an assumed 2 bps spread; zero commission; no FX cost.
* Runtime 48.0 s. Reproduce: `python -m nexus_research.genesis.orchestrator run` with the same catalog (deterministic seeds).
