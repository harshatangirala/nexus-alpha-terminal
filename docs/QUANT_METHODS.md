# Quantitative methods and conventions

Reference implementations: `services/api/nexus/indicators.py` (pytest) and its mirror `apps/web/src/lib/indicators.ts`
(vitest), checked against the same hand-computed values. Outputs align with the input index. Warm-up positions
are `None`/`null`, never 0.

## Indicators
| Indicator | Convention |
|---|---|
| SMA(n) | arithmetic mean of the last n closes |
| EMA(n) | α = 2/(n+1), seeded with SMA of the first n values |
| RSI(n), Wilder | first average gain/loss = simple mean of the first n changes, then `(prev·(n−1)+x)/n`; no movement → 50, no losses → 100 |
| MACD(12,26,9) | EMA12 − EMA26; signal = EMA9 of MACD from its first defined value; histogram = MACD − signal |
| Bollinger(20,2) | SMA20 ± 2 × **population** standard deviation (ddof = 0) |
| ATR(n), Wilder | first value = mean of the first n true ranges; TR₀ = high − low |

The chart computes SMA20 and EMA50 locally over the loaded candles. Dhan's `/data/technical` returns only the
latest value, with periods and parameters fixed by Dhan. Local and Dhan values can differ through the input
window, adjustment and session filtering, and the UI must say which one it shows.

## Time
UTC for storage. A candle `t` is the bar start as a UTC epoch. Daily bars use UTC midnight of the exchange trading
date. Intraday bars are shifted by the exchange offset (IST +05:30; America/New_York with DST) for display only.
Hourly bars align to the session open (09:15 IST), as Dhan's do. Exchange holiday calendars are **not loaded**:
weekdays are assumed to be trading days, and every session object says so.

## Staleness
A `LIVE` or `SIMULATED` quote older than `NEXUS_STALE_AFTER_S` (default 30 s) is shown as `STALE`, keeping its
last value. Stale quotes are never used for alerts.

## Sector heatmap
Uses the curated 50-name large-cap universe with hand-assigned sector tags, which are approximate and are not
official NIFTY membership. Sector change = size-tier-weighted mean of member % changes (weights 5…1). Coverage is
shown as covered/members. Planned: market-cap weights from Dhan company info, and point-in-time membership.

## Alert evaluation (`nexus/alerts.py`)
- Level rules (`price_above/below`) fire while the condition holds and the rule is armed. Crossing rules need a
  previous observation on the other side. %-change rules use percentage points against the previous close.
- After firing, a rule disarms. It re-arms only after the value moves back through a hysteresis band (price:
  threshold × h%; % rules: h percentage points; default h = 0.2). The cooldown blocks re-firing within `cooldown_s`.
  `repeat = false` disables the rule after its first firing.
- Skipped (and counted per reason): disabled, non-evaluable status (closed, stale, unavailable), age > stale
  window, out of order, outside the regular session (when `session_only`), no value.
- Dedupe key `rule_id:fire_count` is unique in SQLite, so restarts and replays cannot double-record a firing.
  DEMO firings are tagged SIMULATED.
- Notification only: no alert can place an order or create a broker conditional trigger.

## Options (`nexus/options.py`)
- Model: Black-Scholes-Merton for European options with a continuous dividend yield. Index options on NSE and BSE
  are European-style. Only index underlyings are supported (NIFTY, BANKNIFTY, FINNIFTY, SENSEX).
- Time: T = ACT/365 calendar time from now to 15:30 IST on the expiry date.
- Rates: r = `NEXUS_OPTIONS_RATE` (default 6%; set it to the current 91-day T-bill yield). Dividend yields are
  fixed assumptions per index (NIFTY 1.2%, BANKNIFTY 0.8%, FINNIFTY 0.9%, SENSEX 1.2%). Both are shown with every chain.
- Units: theta per calendar day; vega and rho per 1 percentage point of vol or rate.
- Implied volatility: solved from the bid/ask mid when both exist, else from the last price. Newton steps are
  safeguarded by bisection over [0.01%, 500%]. The result is `None` when the price breaks no-arbitrage bounds;
  nothing is extrapolated. In LIVE mode the provider's IV and Greeks are shown as delivered, beside the NEXUS model
  values computed from the same quotes.
- PCR: put ÷ call open interest (and volume), summed over all strikes returned for the expiry. The panel shows only a
  window around the at-the-money strike, but the scope label says the totals cover every strike.
- Max pain: the strike that minimises the total intrinsic payout to option holders, holding today's OI constant.
  It is an estimate, not a forecast.
- Lot sizes: from the instrument master for each expiry (they change between expiries). Without the master a
  default is used and labelled "verify before use".
- Payoff: P&L per leg = signed lots × lot size × (value − entry premium), at expiry (intrinsic) and at T+0 (BSM
  with each leg's IV). Breakevens are found on a fine grid from 0.5× to 1.5× spot. Maximum profit or loss is
  reported as unbounded when the net call position makes it so. Brokerage, taxes, slippage and margin are
  excluded. The plotted range covers every strike and about 3 standard deviations of the expected move, clamped to
  2–30% of spot.

## Microstructure (`nexus/microstructure.py`)
Everything is computed from displayed limit-order depth. Hidden and iceberg liquidity are not visible, depth carries
no trade aggressor side, and nothing here can show intent (no spoofing or manipulation inference).
- Spread = best ask − best bid; spread (bps) = spread ÷ mid × 10⁴.
- Microprice = (ask × bid qty + bid × ask qty) ÷ (bid qty + ask qty), using level-1 sizes.
- Imbalance(n) = (Σ bid qty − Σ ask qty) ÷ (Σ bid qty + Σ ask qty) over the top n levels (1, 5, 20 and all).
- Book walk and slippage: consume displayed levels best-first; report fill VWAP, levels used, the unfilled
  remainder, and slippage vs mid in bps (positive = cost). Indicative only: it ignores queue position, latency and
  the book's reaction to the order.
- A depth snapshot is STALE after 10 s without an update.

## Technicals and screener (`nexus/research.py`)
- Indicators come from the tested reference implementations above, computed on the most recent daily candles
  (400 requested; the panel shows how many bars it actually used and their adjustment status).
- Returns: simple % change over 20, 60 and 250 bars. Realised vol: sample standard deviation (ddof = 1) of the last
  20 daily log returns × √252. 52-week high and low use the last 252 bars.
- States are descriptive labels (above or below the 50/200-day SMA, SMA50 vs SMA200, RSI zone). They are not
  trade signals.
- The screener counts a row as complete only when every field is present. A filter on a field excludes rows where
  that field is missing, and the excluded count is shown, so missing data never passes a filter silently.
- Universes are curated lists (50 Indian large caps, 10 US names), not official index membership.

## Futures (`nexus/markets.py`)
Fair value F* = S·exp((r − q)·T) with the options-lab r and q and T = ACT/365 to 15:30 IST. Basis = F − S;
carry = ln(F/S)/T annualised; "vs fair" = (F/F* − 1)·10⁴ bp; calendar spread = next − near. Contracts come from the
master (FUTIDX); without it the last-Tuesday calendar rule is used in DEMO and labelled. Demo futures add a small
seeded deviation to F*.

## Closing auction (`nexus/cas.py`)
Matched quantity = min(buy, sell at IEP); imbalance = buy − sell (sign gives the side); deviation = IEP/reference − 1.
The demo auction converges from the last-30-minute VWAP of the last completed session to its close.

## Macro (`nexus/macro.py`)
YoY = value / (latest observation at least 365 days earlier, within 400 days) − 1; change = difference from the previous
observation. Vintages ask FRED for realtime_start = realtime_end = the chosen date. Curve changes in bp vs the latest
observation at least 1, 30 and 365 days earlier; 2s10s = 10Y − 2Y, 3m10y = 10Y − 3M.

## Portfolio (`nexus/portfolio.py`)
Exact `Decimal` arithmetic; FIFO lots; buy cost includes fees, sale proceeds net of fees; dividends are income. XIRR
solves Σ CFᵢ/(1+r)^(daysᵢ/365) = 0 by bisection on [−99.99%, 1000%]; None without a sign change. TWR chains period
returns between transaction dates, valuing each period end with the holdings before that date's flow, at daily closes.
USD positions convert at the current USD/INR.

## Risk (`nexus/risk.py`)
Simple daily returns on dates common to all positions; P&L = Σ valueᵢ·rᵢ with values held constant. Historical VaR =
−5th (1st) percentile of P&L; ES = −mean of P&L at or below that quantile. Parametric VaR = z·σ_p with
σ_p = √(vᵀΣv), z = 1.645 / 2.326 (zero-mean normal). Risk share = vᵢ(Σv)ᵢ/σ_p² (sums to 1). Beta = cov(r_p, r_b)/var(r_b)
vs NIFTY 50. Stresses: equities −10% × each beta; INR −5% (USD assets +5% in INR); largest sector −15%; worst day.

## Quant lab (`nexus/quant.py`)
Log returns on common dates; correlation matrix; PCA by eigen-decomposition of the correlation matrix (loadings signed
so the largest is positive); betas vs the benchmark (excluded from pairs). Engle-Granger cointegration on log prices for
every pair (statsmodels `coint`), Benjamini-Hochberg adjustment across all pairs at 5%; hedge ratio by OLS;
half-life = −ln 2 / ln(1+b) from an AR(1) fit of the spread changes. In-sample and descriptive.

## Backtesting (`nexus/backtest.py`)
Long/flat. Signal at the close of day t, fill at the open of t+1. Daily return = (1 + p_{t−1}·gap)(1 + p_t·intraday) − 1
with gap = O_t/C_{t−1} − 1 and intraday = C_t/O_t − 1, minus |Δp|·(cost + slippage) bp. Metrics: CAGR = equity^(252/n) − 1;
vol = σ·√252; Sharpe = mean/σ·√252 (rf 0); Sortino uses the root-mean-square of negative returns; max drawdown on the
equity curve; Calmar = CAGR/|MDD|. Walk-forward: 252-day training, 63-day test windows; parameters chosen by in-sample
Sharpe; only out-of-sample returns are stitched. A test changes future prices and checks the past equity does not move.

## Signal rules (`nexus/signals.py`)
Indicator rules use completed daily bars only and fire on the false → true transition, then respect the cooldown.
News rules match whole words case-insensitively; each headline fires once. Data-health rules fire when a capability
enters degraded or unauthorized.

## Paper fills (`nexus/paper.py`)
Market: last × (1 ± 5 bp). Limit: when last reaches the limit, at the better of limit and last. Stop: when last crosses
the stop, then as market. Fees 3 bp of notional. Only fresh LIVE/SIMULATED quotes fill (LIVE only in session); cash
and holdings are checked at fill time (no short sales, no credit).

## Demo market model (`nexus/demo.py`)
Daily log-return `r = σ_d(ρ·z_mkt + √(1−ρ²)·z_idio)`, with optional mean reversion (VIX, macro). Overnight gap
`0.25·σ_d·z`. Intraday is a 1-minute Brownian bridge from the open to the close using the same market/idiosyncratic
mix, with a U-shaped volume profile. Levels are anchored so that the close on 2026-11-20 equals the circuit-band
midpoint from the public instrument master. σ: stocks 30%, indices 15%, ETFs 17%, India VIX 85% with ρ = −0.8.
The generator is vectorised with NumPy and caches daily summaries and the 1,500 most recent intraday paths.
Demo option chains price a skewed smile with BSM. Demo order books use a 1–2 tick spread with size growing away from
the touch. Demo fundamentals are drawn around sector profiles. All of it is labelled SIMULATED.
This is a toy for UI work. It has no statistical claim and must never feed research.
