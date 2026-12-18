"""Capital allocation across strategies from their paper results: a contextual Thompson-sampling bandit.

Why a bandit and not deep RL: each strategy yields a handful of trades a day, far too few samples for a policy
network, while a bandit with posterior uncertainty is the textbook answer to "explore new strategies, exploit
proven ones" (Thompson 1933; Russo et al. 2018 tutorial). Deep RL stays in the offline research track.

Model per strategy (and per market context once it has enough trades): trade outcomes in R units (net P&L over
the planned risk) ~ Normal(mu, sigma^2) with a Normal-Inverse-Gamma prior centred on ZERO edge (sceptical: it
takes evidence to earn capital). Older trades are down-weighted with a half-life so the allocator follows regime
changes. Each end of day:
* draw mu and sigma^2 from the posterior; multiplier = clip((mu / sigma^2) / KELLY_REF, MIN_MULT, MAX_MULT), i.e. a
  fraction of the Kelly bet relative to a reference edge, applied to the strategy's risk per trade;
* SUSPEND (shadow trading only, no capital) when at least KILL_N trades give P(mu > 0) < KILL_P;
* REVIVE a suspended strategy when its recent shadow trades give P(mu > 0) > REVIVE_P;
* PAUSE for PAUSE_DAYS sessions when its drawdown exceeds the owner's limit.
The owner's limits (capital, maximum multiplier, daily loss stop) are inputs here and never changed by it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

KAPPA0, ALPHA0, BETA0 = 10.0, 3.0, 2.0      # prior: mean 0 worth 10 trades; prior sd of R about 1
HALF_LIFE = 60.0                             # trades
KELLY_REF = 0.10                             # mu/sigma^2 that earns a 1.0x multiplier (0.1R edge at 1R sd)
MIN_MULT = 0.25
KILL_N, KILL_P = 30, 0.10
REVIVE_N, REVIVE_P = 20, 0.50
PAUSE_DAYS = 5
CONTEXT_MIN = 15                             # trades before a context-specific posterior is used


@dataclass
class Posterior:
    n_eff: float
    mean: float
    sd: float
    p_positive: float
    mu_n: float
    kappa: float
    alpha: float
    beta: float


def posterior(rs: list[float], half_life: float = HALF_LIFE, draws: int = 4000, seed: int = 0) -> Posterior:
    """NIG posterior of the mean R with exponentially decayed weights (newest trade weight 1)."""
    x = np.asarray(rs, float)
    if len(x):
        w = 0.5 ** (np.arange(len(x))[::-1] / half_life)
        n = float(w.sum())
        xbar = float((w * x).sum() / n)
        ss = float((w * (x - xbar) ** 2).sum())
    else:
        n, xbar, ss = 0.0, 0.0, 0.0
    kappa = KAPPA0 + n
    mu_n = n * xbar / kappa
    alpha = ALPHA0 + n / 2
    beta = BETA0 + 0.5 * ss + KAPPA0 * n * xbar ** 2 / (2 * kappa)
    rng = np.random.default_rng(seed)
    sig2 = beta / rng.gamma(alpha, 1.0, draws)
    mu = rng.normal(mu_n, np.sqrt(sig2 / kappa))
    return Posterior(n, xbar, math.sqrt(ss / n) if n > 0 else 0.0, float((mu > 0).mean()), mu_n, kappa, alpha, beta)


def thompson_multiplier(p: Posterior, max_mult: float, rng: np.random.Generator) -> float:
    sig2 = p.beta / rng.gamma(p.alpha, 1.0)
    mu = rng.normal(p.mu_n, math.sqrt(sig2 / p.kappa))
    if mu <= 0:
        return MIN_MULT
    return float(min(max_mult, max(MIN_MULT, (mu / sig2) / KELLY_REF)))


def drawdown(pnls: list[float]) -> float:
    if not pnls:
        return 0.0
    eq = np.cumsum(np.r_[0.0, pnls])
    return float((np.maximum.accumulate(eq) - eq).max())


def decide(strategies: dict[str, dict], context: str, limits: dict, today: int, seed: int) -> dict[str, dict]:
    """``strategies[id]`` = {"rs": [R oldest..newest, live], "ctx_rs": {context: [R]}, "shadow_rs": [R since suspension],
    "status": ..., "paused_until": day ordinal, "pnls": [net P&L of live trades]}. Returns the new state per strategy."""
    rng = np.random.default_rng(seed)
    out = {}
    max_mult = float(limits.get("max_multiplier", 2.0))
    dd_limit = float(limits.get("max_drawdown_pct", 8.0)) / 100 * float(limits.get("capital_per_strategy", 1_000_000))
    for sid, s in strategies.items():
        status = s.get("status", "ACTIVE")
        paused_until = int(s.get("paused_until") or 0)
        post = posterior(s.get("rs", []), seed=seed)
        ctx_rs = s.get("ctx_rs", {}).get(context, [])
        use = posterior(ctx_rs, seed=seed) if len(ctx_rs) >= CONTEXT_MIN else post
        note = ""
        if status == "SUSPENDED":
            shadow = posterior(s.get("shadow_rs", []), seed=seed)
            if shadow.n_eff >= REVIVE_N and shadow.p_positive > REVIVE_P:
                status, note = "ACTIVE", f"revived: {int(shadow.n_eff)} shadow trades, P(edge>0) {shadow.p_positive:.2f}"
        elif status == "PAUSED" and today >= paused_until:
            status, note = "ACTIVE", "pause ended"
        # The kill rule judges only trades since the last revival, or a revived strategy would be re-killed by
        # the same losses that suspended it.
        kill = posterior(s["kill_rs"], seed=seed) if "kill_rs" in s else post
        if status == "ACTIVE" and not note.startswith("revived"):
            if kill.n_eff >= KILL_N and kill.p_positive < KILL_P:
                status, note = "SUSPENDED", f"suspended: P(edge>0) {kill.p_positive:.2f} after {len(s.get('kill_rs', s.get('rs', [])))} trades"
            elif drawdown(s.get("pnls", [])[-200:]) > dd_limit:
                status, paused_until, note = "PAUSED", today + PAUSE_DAYS, f"paused {PAUSE_DAYS} sessions: drawdown above {limits.get('max_drawdown_pct', 8.0)}% of capital"
        mult = thompson_multiplier(use, max_mult, rng) if status == "ACTIVE" else 0.0
        out[sid] = {"status": status, "paused_until": paused_until, "multiplier": round(mult, 3), "n": len(s.get("rs", [])),
                    "mean_r": round(post.mean, 4), "p_positive": round(post.p_positive, 3), "context": context,
                    "context_n": len(ctx_rs), "note": note}
    return out
