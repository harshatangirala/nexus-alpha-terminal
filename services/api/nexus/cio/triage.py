"""The owner's 48-idea list (40 original ideas + 8 new, 2026-12-18) triaged for THIS fund.

The list was written for a multi-asset institutional desk (US equities, Treasuries, WTI, FX, order-level book data,
analyst-owned models). This fund trades NSE cash, futures and options on paper, fed by Dhan Pro (aggregated depth, no
order-level events), with ₹50 L of capital and no proven edge. Verdicts:

* BUILT_NOW      built in this change (nexus/cio, CIO desk page #/cio)
* ALREADY_BUILT  the terminal already had it; the entry says where
* CAPABILITY     folded into a product instead of standing alone
* DEFERRED       worth building once a named data source or decision exists
* REJECTED       needs data we do not have, a market we do not trade, or would only add untestable trials
"""
from __future__ import annotations

VERDICTS = ("BUILT_NOW", "ALREADY_BUILT", "CAPABILITY", "DEFERRED", "REJECTED")
PILLARS = ("Quant & algorithmic", "Technical & price action", "Fundamental & alternative data", "Multi-pillar confluence")
Q, T, F, M = PILLARS

# (n, pillar, name, verdict, where, reason)
IDEAS: list[tuple[int, str, str, str, str, str]] = [
    (1, Q, "Adaptive statistical arbitrage", "ALREADY_BUILT", "masterai/agents.py PairsFut · quantlib.kalman_beta, ou_fit",
     "PAIRS_FUT tests cointegration and holds at most twice the fitted half-life; Kalman and OU estimators exist. Residual "
     "reversal decayed in both universes, so another variant would only add a trial."),
    (2, Q, "Regime detection", "CAPABILITY", "masterai/rl.py context · lab regime join · CIO desk thesis cards",
     "Trend and India VIX labels condition the RL gate and the lab. An HMM was discarded (it lags the same information). "
     "Thesis cards show the regime at entry against now."),
    (3, Q, "Executable volatility surfaces", "BUILT_NOW", "cio/surface.py · #/cio/surface",
     "Per-expiry SVI fitted inside the bid/ask IV band, butterfly and calendar checks, and a package pricer that crosses "
     "each leg's quote and checks the displayed size: mid, executable and model value side by side."),
    (4, Q, "Queue-aware execution", "REJECTED", "",
     "Needs order-level events and queue position; Dhan streams aggregated depth. The fund's orders are capped at 2% of ADV "
     "and 10% of 5-minute volume, so queue position is immaterial at ₹50 L. Shortfall is already measured on every fill."),
    (5, Q, "Natural language to point-in-time backtests", "DEFERRED", "flow/ (AI Workflow Studio)",
     "The studio already compiles typed graphs with next-bar fills and costs. A text front end needs the LLM (the API key is "
     "empty) and must compile into the same graph, not a second engine."),
    (6, T, "Multi-timeframe market structure (knowable time)", "CAPABILITY", "cio/stoplab.py swing stops",
     "The stop lab places swing stops only at pivots that were confirmed (the low is knowable three bars later). As a chart "
     "product on its own it is folk technical analysis."),
    (7, T, "Liquidity sweep classification", "REJECTED", "",
     "Telling executions from cancellations needs sequenced order-book events; aggregated depth snapshots would make it guesswork."),
    (8, T, "Volume-profile anomalies", "DEFERRED", "",
     "Approximate profiles are possible from 5-minute bars, but no out-of-sample evidence exists for them here; candidate for "
     "the stop lab's level set later."),
    (9, T, "Absorption detection", "REJECTED", "", "Needs aggressor-flagged prints and queue replenishment; not in the feed."),
    (10, T, "Historical analogs", "CAPABILITY", "cio/stoplab.py",
     "Stop-lab base rates can be conditioned on sessions in the same trend state as today, with sample size, effective n and "
     "a confidence interval shown."),
    (11, F, "SEC and SEBI forensic accounting", "DEFERRED", "",
     "NSE XBRL exists from 2018-Q3 (fetched once for MAOIE) but the terminal has no live filings pipeline, and the H6 "
     "fundamentals family added no information coefficient."),
    (12, F, "Earnings-call claim tracking", "REJECTED", "",
     "No point-in-time transcript or audio source for Indian calls; text features lowered IC in H6."),
    (13, F, "Supply-chain shock propagation", "REJECTED", "", "No verified supplier-customer graph for Indian issuers."),
    (14, F, "Filing-to-valuation bridge", "REJECTED", "",
     "The fund is systematic: there are no analyst-owned valuation models to update. Revisit if analyst models are added."),
    (15, F, "Coverage-adjusted alternative-data nowcasts", "REJECTED", "", "No alternative-data panel (card spend, footfall) for India."),
    (16, M, "Catalyst underreaction with a live trigger", "DEFERRED", "strategies/factory.py EVENT_DRIFT (NO DATA)",
     "Needs a point-in-time results calendar and a surprise measure; NSE's calendar API needs a cookie session the owner has "
     "not approved. The information-event analogue VOL_SHOCK exists and is the only family passing the factory gates in F&O."),
    (17, M, "Supply-shock relative value", "REJECTED", "", "Commodity supply data is out of scope."),
    (18, M, "Event variance with a price-action trigger", "DEFERRED", "tangirala/optdesk.py term structure",
     "Needs the results calendar and stock-option IV history; stock chains refresh at about 6 calls a minute. ATM term "
     "structure is already on the Options page."),
    (19, M, "Credit-equity dislocation", "REJECTED", "", "No CDS or corporate-bond spread feed for Indian issuers."),
    (20, M, "Merger-arbitrage odds and entry", "REJECTED", "",
     "Few Indian deals; open offers and delistings have no event database, so odds models would be untestable."),
    (21, Q, "Cross-market lead-lag", "DEFERRED", "",
     "GIFT Nifty and US futures are not in the Dhan feed; NIFTY against BANKNIFTY futures is a roadmap test."),
    (22, Q, "Funded cash-futures basis", "ALREADY_BUILT", "masterai/agents.py CarryArb · quantlib.implied_carry",
     "The Indian version: stock cash-and-carry priced with every charge against the funding rate, and the implied carry. "
     "A Treasury basis is not our market."),
    (23, Q, "Live signal decay attribution", "BUILT_NOW", "cio/attrib.py · #/cio/attribution",
     "Each closed trade is split into signal R at decision prices, execution R, charges R and net R; forecast against "
     "realised; lab expectancy against live; post-fill markouts at 5 and 30 minutes and 1 and 3 sessions."),
    (24, Q, "Dealer hedging scenarios", "DEFERRED", "",
     "Dealer inventory is not observable in India intraday; a sign-assumed gamma profile would show a guess as data. "
     "NSE's daily participant-wise OI could support it later."),
    (25, Q, "Dispersion attribution and capacity", "REJECTED", "masterai/methods.py B1.1.11",
     "Already discarded: no constituent IV history, and about 20 stock-option lots per side with four-leg costs exceed the "
     "premium at ₹50 L."),
    (26, T, "Auction price elasticity", "REJECTED", "",
     "NSE equities have no closing auction (the close is the 30-minute VWAP) and pre-open imbalances are not in the feed."),
    (27, T, "Breakout breadth", "CAPABILITY", "tangirala/board.py breadth", "Advance/decline and bucket breadth are live on the board."),
    (28, T, "Stop and invalidation analysis", "BUILT_NOW", "cio/stoplab.py · #/cio/stops",
     "Candidate stops (ATR multiples, percentages, confirmed swing lows, 20-day low) compared by target-before-stop rate, "
     "gap-through slippage, tail loss and size at a fixed rupee risk, on the stock's own history after costs."),
    (29, T, "Session acceptance", "REJECTED", "", "Chart concept without out-of-sample evidence; adding it only raises the trial count."),
    (30, T, "Outright and spread-leg flow attribution", "REJECTED", "", "Dhan's feed does not tag spread-leg prints."),
    (31, F, "Covenant headroom and liquidity stress", "REJECTED", "", "No loan agreements or credit book."),
    (32, F, "Contract conversion (module)", "REJECTED", "", "Belongs inside analyst valuation models, which this fund does not have."),
    (33, F, "Tariff-to-margin modelling", "REJECTED", "", "No product-to-tariff-code mapping for Indian issuers."),
    (34, F, "Buyback and net dilution (module)", "REJECTED", "", "Belongs inside analyst valuation models (see #14)."),
    (35, F, "Historical segment recasts (module)", "REJECTED", "", "Belongs inside analyst valuation models (see #14)."),
    (36, M, "Spin-off forced selling and stabilisation", "REJECTED", "masterai/methods.py S1.1.22",
     "About ten Indian demergers a year and no event database."),
    (37, M, "FX hedge expiry", "REJECTED", "", "The fund holds no foreign-currency exposure."),
    (38, M, "Physical commodity shock to calendar spread", "REJECTED", "", "MCX is out of scope; no hub inventory data."),
    (39, M, "Central-bank path shock and FX confirmation", "REJECTED", "", "No OIS curve or FX feed; RBI dates appear on the Economy page only."),
    (40, M, "Portfolio allocation across overlapping setups", "BUILT_NOW", "cio/overlap.py · #/cio/allocation",
     "Ledoit-Wolf risk contributions, same-bet clusters and effective number of bets for the book; every proposal gets an "
     "overlap verdict (add, trim, veto) with its marginal risk and beta. Shadow by default: recorded, scored, not enforced "
     "until the owner switches it on."),
    (41, Q, "Research promotion gate", "ALREADY_BUILT", "strategies/factory.py · masterai/governor.py · evidence.py",
     "Every variant is registered and counted (deflated Sharpe, HLZ hurdle); licences go SHADOW -> PROBATION -> LIVE on "
     "session-clustered and always-valid tests, and the shadow book is the shadow-live run. The CIO desk adds the lab-to-live gap."),
    (42, Q, "Decision and non-trade attribution", "BUILT_NOW", "cio/attrib.py · #/cio/attribution",
     "Every decision is persisted (they lived in memory only); vetoed, missed and filled ideas are replayed on later bars "
     "with a fill-uncertainty band and grouped by veto reason and agent: did each gate save or cost money?"),
    (43, T, "Exit capacity at portfolio size", "BUILT_NOW", "cio/thesis.py · #/cio/thesis",
     "Extends the Risk tab's days-to-liquidate: each position's exit cost now and under a correlated-selling stress, and the "
     "position that drives the book's unwind."),
    (44, F, "Market-implied operating expectations", "DEFERRED", "",
     "A reverse valuation needs revenue, margin, reinvestment and net debt per issuer; there is no fundamentals feed yet."),
    (45, F, "Research priority by value of information", "CAPABILITY", "cio/thesis.py attention order",
     "The thesis book orders positions by how near each is to a decision boundary times the capital at stake."),
    (46, M, "Live thesis and invalidation book", "BUILT_NOW", "cio/thesis.py · #/cio/thesis",
     "Every open position with its thesis, horizon, levels and an explicit invalidation rule, re-checked live; P&L split "
     "into market-explained and residual so beta is not mistaken for skill."),
    (47, M, "Hedge selection under path stress", "BUILT_NOW", "cio/hedgelab.py · #/cio/hedge",
     "Index futures, puts, put spreads and collars compared on ordered paths (gap, grind, crash and rebound, correlation "
     "break, rotation, rally, vol crush) with executable premiums, margin, variation-margin calls and lot rounding."),
    (48, M, "Source corrections and decision recall", "BUILT_NOW", "cio/lineage.py · #/cio/recall",
     "Each entry fingerprints the daily bars it used; refreshed data is re-checked, and corrections, corporate-action "
     "adjustments and stale inputs are flagged against the affected positions."),
]


def triage_view() -> dict:
    rows = [{"n": n, "pillar": p, "name": name, "verdict": v, "where": w, "reason": r} for n, p, name, v, w, r in IDEAS]
    counts = {v: sum(1 for x in rows if x["verdict"] == v) for v in VERDICTS}
    return {"rows": rows, "counts": counts, "verdicts": list(VERDICTS), "pillars": list(PILLARS), "total": len(rows)}
