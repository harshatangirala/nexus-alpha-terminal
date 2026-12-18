"""Retrieval for the fund: a BM25 index over knowledge cards and the trade journal.

What it is used for: (1) each proposal shows the most similar past journal notes of that agent and their outcomes
(the fund's own memory of what happened last time); (2) the optional LLM CIO retrieves cards and notes as tools;
(3) the Research tab searches it. It never changes a probability by itself: outcomes enter the numbers only through
the agent posteriors and the meta-label model.

The knowledge cards are short notes in this project's own words on methods covered in J. C. Hull, *Options, Futures,
and Other Derivatives* (chapters cited) and on this fund's rules.
"""
from __future__ import annotations

import math
import re
from collections import Counter

TOKEN = re.compile(r"[a-z0-9]+")
STOP = set("a an the of to in on for and or is are be by with as at it its this that from into than then when which "
           "not no can will was were has have had do does per vs".split())

CARDS: list[tuple[str, str, str]] = [
    ("Cost of carry", "Hull ch 5", "A future on a stock or index should trade near S*exp((r-q)T): the cash price grown at the "
     "funding rate less the dividend yield. If the future is richer than that by more than all charges, buy the cash and sell "
     "the future (cash-and-carry); if cheaper, the reverse needs stock borrowing, which retail accounts in India do not have."),
    ("Basis risk", "Hull ch 3.3", "The basis is spot minus futures. A hedge that is lifted before expiry carries basis risk: the "
     "basis at the exit date is unknown. Cross hedges (hedging one asset with a future on another) add the risk that the two "
     "assets move differently."),
    ("Minimum-variance hedge ratio", "Hull ch 3.4", "The hedge ratio that minimises the variance of the hedged position is "
     "rho*sigma_S/sigma_F, estimated by regressing changes in the asset on changes in the futures. Hedge effectiveness is "
     "rho squared, the share of variance removed. Number of contracts = ratio x units held / units per contract."),
    ("Beta hedging with index futures", "Hull ch 3.5", "To remove the market exposure of an equity book sell beta x portfolio "
     "value / (futures price x lot) index futures; to move beta from b to b* trade (b - b*) x V / F contracts. What remains is "
     "the stock-specific return plus the futures' financing, which is how a long-only momentum book becomes market neutral."),
    ("Stack and roll", "Hull ch 3.6", "A hedge longer than the listed contracts is kept by closing the near contract before "
     "expiry and opening the next one. Each roll costs charges and exposes the hedger to the calendar spread at that date."),
    ("Put-call parity", "Hull ch 11.4", "For European options c + K*exp(-rT) = p + S*exp(-qT). Index options in India are "
     "European. A violation larger than the costs of the four legs is an arbitrage; in practice quoted prices respect it within "
     "the spread, and stale last-traded prices on illiquid strikes create false violations."),
    ("Bull, bear and box spreads", "Hull ch 12.1", "Spreads combine options of the same type at different strikes to cap "
     "both gain and loss. Because the worst case is known, the exchange margins a fully hedged spread near its maximum loss."),
    ("Iron condor", "Hull ch 12", "Selling a call and a put away from the money and buying further wings gives a position that "
     "keeps the credit if the index stays between the short strikes and loses at most the wing width minus the credit. It is a "
     "short-volatility trade: it profits from time decay when realised volatility comes in below implied."),
    ("Straddle", "Hull ch 12.3", "Buying a call and a put at the same strike profits from a large move either way; the "
     "breakevens are strike +/- the total premium. Time decay works against the holder every day, fastest near expiry."),
    ("Black-Scholes-Merton", "Hull ch 15", "Lognormal prices, constant volatility, continuous hedging and no costs give the BSM "
     "price. N(d2) is the risk-neutral probability of finishing in the money. Real markets break every assumption, which is "
     "why implied volatility differs by strike and maturity."),
    ("Delta hedging", "Hull ch 19.4", "A delta-neutral book holds futures against options so small moves do not change its "
     "value. Rebalancing more often tracks the theoretical hedge better but pays more charges, so practitioners rehedge only "
     "when delta leaves a band. A short-gamma book loses on large moves even when hedged."),
    ("Theta, gamma and vega", "Hull ch 19.5-19.8", "For a delta-neutral book, theta and gamma are tied: collecting time decay "
     "means being short gamma. Vega measures the change for one volatility point; short options are short vega and lose when "
     "implied volatility jumps, which tends to happen exactly when the market falls."),
    ("Scenario analysis and stress testing", "Hull ch 19.10, 22.5", "Greeks describe small moves. Revaluing the whole book "
     "under large index moves and volatility shocks (for example -10% with implied volatility up by half) shows the losses "
     "that delta-gamma approximations miss."),
    ("Portfolio insurance", "Hull ch 19.12", "Creating a put synthetically by selling index futures as the market falls fails "
     "in a crash when everyone tries to sell at once (1987). Dynamic hedges assume liquidity that disappears in a gap."),
    ("Volatility smile and skew", "Hull ch 20", "Index options show a skew: out-of-the-money puts trade at higher implied "
     "volatility than calls, pricing crash risk. A 25-delta risk reversal measures the skew, a butterfly its curvature. Sticky-"
     "strike and sticky-delta are rules of thumb for how the smile moves with the index."),
    ("Monte Carlo and numerical methods", "Hull ch 21", "When no closed form exists, simulate many paths of the risk factors "
     "and revalue the portfolio on each. Antithetic draws and control variates reduce the noise; the estimate's error falls "
     "only with the square root of the number of paths."),
    ("Historical simulation VaR", "Hull ch 22.2", "Apply each of the last few hundred daily changes in the market variables "
     "to today's book, fully revalued, and read the loss at the chosen percentile. With 500 scenarios the 99% one-day VaR is "
     "the fifth-worst loss. It assumes the past window contains the kind of day that hurts."),
    ("Expected shortfall", "Hull ch 22.1", "Expected shortfall is the average loss beyond VaR. Unlike VaR it is subadditive "
     "(diversification never increases it) and it looks into the tail rather than stopping at its edge."),
    ("Model-building VaR", "Hull ch 22.4", "With exposures to normally distributed factor returns, the P&L standard deviation is "
     "sqrt(e' C e) and VaR is z times it. Quick and smooth, but it ignores fat tails and the non-linearity of options."),
    ("Backtesting VaR", "Hull ch 22.10", "Count the days when the loss exceeded the VaR. At 99% about 1 day in 100 should. "
     "Kupiec's test says whether too many (or too few) exceptions reject the model."),
    ("EWMA volatility", "Hull ch 23.3", "The RiskMetrics estimate updates the variance as lambda x yesterday's variance + "
     "(1 - lambda) x yesterday's squared return, lambda 0.94 for daily data. It reacts quickly but has no long-run anchor."),
    ("GARCH(1,1)", "Hull ch 23.4-23.6", "Variance = omega + alpha x last squared return + beta x last variance; with alpha + "
     "beta < 1 volatility reverts to a long-run level. Fitted by maximum likelihood, it gives a term structure of expected "
     "volatility: the average over the next T days lies between today's level and the long-run level."),
    ("Correlations in a crisis", "Hull ch 23.7", "Correlations estimated in calm markets understate how assets move together "
     "in a sell-off. Diversification across stocks and strategies is weakest exactly when it is needed."),
    ("Variance risk premium", "Hull ch 26 (variance swaps)", "Implied variance on equity indices has historically exceeded "
     "the realised variance that followed on average. Option sellers earn it as compensation for crash risk, so returns are "
     "small and steady with rare large losses: size it for the tail, not for the average."),
    ("Stochastic volatility", "Hull ch 27", "Volatility itself moves and is negatively correlated with the index. Models with "
     "stochastic volatility produce the skew that BSM cannot; for risk, assume volatility rises when the market falls."),
    ("Lessons from derivatives losses", "Hull ch 37", "Set risk limits and enforce them even for profitable traders; do not "
     "assume you can outguess the market; watch liquidity; beware of models you do not understand and of marking your own "
     "positions; leverage turns small mispricings into ruin (Barings, LTCM, Amaranth). A strategy that makes a little most days "
     "and loses a lot rarely deserves suspicion, not more capital."),
    ("Indian F&O charges", "This fund", "Options STT is on the sell-side premium; exercising an in-the-money option at expiry "
     "pays STT on the intrinsic value, so the fund closes options before expiry. Futures STT is on the sell-side notional. "
     "Every order pays a flat Rs 20 brokerage plus exchange, SEBI, stamp duty and GST."),
    ("Indian market structure", "This fund", "NIFTY options expire weekly (Tuesday) and monthly; BANKNIFTY and stock options "
     "monthly. Intraday (MIS) equity positions are squared off before the close. Stocks cannot be sold short overnight in "
     "cash, so overnight shorts use futures."),
    ("Fund risk rules", "This fund", "Quarter-Kelly sizing capped at 0.75% of NAV at risk per trade; daily loss stop at 2.5% "
     "of NAV (no new trades, intraday book flattened); risk halved from an 8% drawdown and halted at 15%; margin use capped at "
     "80% of NAV; one underlying at most 25% of NAV gross (index derivatives excepted); options books delta-hedged in bands."),
    ("Probability, not prediction", "This fund", "Each proposal carries a win probability (agent model, track-record posterior "
     "and meta-label blended) and a payoff ratio. Only positive expected value earns capital; unproven agents trade an "
     "exploration size until 25 live trades. Backtests are survivorship-biased and their R is often market beta."),
]


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs, self.k1, self.b = docs, k1, b
        self.toks = [Counter(tokenize(d["title"] + " " + d["text"] + " " + d.get("tags", ""))) for d in docs]
        self.lens = [sum(c.values()) for c in self.toks]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for c in self.toks:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 8, kind: str | None = None, agent: str | None = None) -> list[dict]:
        q = tokenize(query)
        scored = []
        for i, c in enumerate(self.toks):
            d = self.docs[i]
            if kind and d["kind"] != kind:
                continue
            if agent and d.get("agent") != agent:
                continue
            s = 0.0
            for t in q:
                f = c.get(t)
                if f:
                    s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1)))
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [{**self.docs[i], "score": round(s, 3)} for s, i in scored[:k]]


def build_index(agent_meta: list[dict], journal: list[dict]) -> BM25:
    docs = [{"kind": "card", "title": t, "src": src, "text": txt} for t, src, txt in CARDS]
    for m in agent_meta:
        docs.append({"kind": "agent", "title": f"{m['id']}: {m['name']}", "src": m.get("source", ""), "agent": m["id"],
                     "text": f"{m['thesis']} Instruments: {m['instruments']}. Methods: {m.get('hull', '')}.",
                     "tags": f"{m['family']} {m['style']}"})
    for j in journal:
        docs.append({"kind": "journal", "title": f"{j['agent']} {j['sym']}", "src": "trade journal", "agent": j["agent"],
                     "text": j["text"], "tags": j.get("tags") or "", "outcome": j.get("outcome"), "ts": j.get("ts")})
    return BM25(docs)
