# Economic profitability report (status 2026-12-03)

**Verdict: no economic advantage has been demonstrated.** Nothing in this report supports live trading.

## Evidence so far

| Source | What was tested | Net of costs? | Result |
|---|---|---|---|
| V1 (legacy, its own audits) | v1.1/v2 ranking books, ATR rule books | yes (10 bps) | ranking beats a volatility-matched null at 5D/20D, but no R interval above 0; break-even 14-20 bps |
| v3 (legacy) | CV/NLP/fusion forecasts | no (cost-free evaluation) | forecasting skill limited; no economics |
| GX-E001 | v3 numeric scores + momentum/reversal/low-vol, top-k long-only vs equal weight | yes (fees, 2 bps spread, impact, 1-3x) | no variant beats equal weight (Holm p ≥ 0.12, DSR ≤ 0.37, PBO 0.77-0.85) |
| GX-E002 | 3,000 searched factors (genetic + random) | yes, best factor per method | no CI of net excess return above 0 in any window |
| GX-E003 | deterministic portfolio policies | yes (6 bps, 1x/3x) | equal weight is a strong benchmark (Sharpe 1.20 / 0.14 / 1.50 across windows) |

## Cost model in use
Fees: `IN-2026-12-03` (Dhan/Zerodha printed rates; delivery round trip ≈ 23.7 bps on ₹1 lakh, dominated by 0.1% STT
each side) and `US-2026-12-03` (SEC/FINRA, zero commission assumed, no FX). Execution: half spread + square-root
impact, next-open fills, 5% ADV cap; stress 1x/2x/3x. India delivery costs (~24 bps round trip before spread) are
roughly 10x the US assumptions: any India strategy needs low turnover or a large edge.

## What would change the verdict
A pre-registered strategy whose lower confidence bound of net excess return is above the hurdle at 2x costs on the
locked India test (AX-IN-HIST) **and** in forward paper trading over a pre-declared number of independent trades,
with PBO < 0.5 and DSR > 0.95 for any searched family. None exists yet.
