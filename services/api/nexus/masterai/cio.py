"""CIO: turns each agent's track record into a probability and a position size.

Per agent:
* win probability: Beta posterior. Prior Beta(1, 1) plus the backtest lab's wins and losses, capped at LAB_CAP
  pseudo-trades (a replay is evidence, but survivorship-biased and cost-optimistic, so it never outweighs live
  paper results for long); then the live paper trades at full weight;
* payoff ratio b: average winning R over average losing R from the same blend (falls back to the agent's own b);
* skill multiplier: a Thompson draw from the Normal-Inverse-Gamma posterior of mean R (strategies/allocator.py),
  sceptical prior centred on zero edge.

Per proposal: p = blend of the agent's own model probability (if it states one), the posterior win rate and the
meta-label model (if it beats the base rate out of sample). The agent's CLAIM is p*b - (1-p), shown for reference.
The EXPECTED R that the governor's hurdle and LIVE sizing use is the evidence (``evidence_edge``): the shrunk posterior
mean of net R from the lab (verdict measure, at most LAB_CAP independent sessions) and the live/shadow trades, with a
prior of zero worth KAPPA0 trades. 2026-12-17 review: the claim used the agent's own payoff ratio and admitted
ZYDUSLIFE (BREAKOUT_52W) at +0.35R expected when its backtest mean was +0.06R (clustered t 0.8).
LIVE size = quarter-Kelly on that evidence, f = edge / var(R) / 4 of NAV at risk, times the Thompson multiplier and
the drawdown scaler, capped at MAX_RISK.
Agents with no edge yet trade an exploration size (EXPLORE_RISK) until EXPLORE_N live trades, so the fund keeps
learning; after that a negative expected value is a rejection.
"""
from __future__ import annotations

import math

import numpy as np

from ..strategies import allocator as A
from . import quantlib as Q

KELLY_FRACTION = 0.25
MAX_RISK = 0.0075            # share of NAV at risk per trade
EXPLORE_RISK = 0.001
EXPLORE_N = 25
PROBATION_RISK = 0.0025        # cap before EXPLORE_N live trades when the backtest prior is strong
PROBATION_P = 0.90             # ... i.e. P(edge > 0) from the lab-informed posterior at least this
LAB_CAP = 30
MAX_MULT = 2.0


def evidence_edge(lab: dict | None, live_rs: list[float], kappa0: float = A.KAPPA0) -> dict:
    """Shrunk expected net R per trade from what the fund has actually measured.

    mean = (n_lab * lab_mean + sum(live)) / (kappa0 + n_lab + n_live), where n_lab = min(LAB_CAP, the lab's
    independent sessions) and lab_mean is the lab's verdict measure (excess R over NIFTY for long-only books). The
    prior (zero edge, worth kappa0 trades) is the same sceptical prior the allocator uses. ``var`` is the per-trade
    variance of R (floored at 1, about the spread of R for a stop-based trade) for Kelly sizing."""
    lab = lab or {}
    n_lab = 0.0
    m_lab = 0.0
    if lab.get("n") and lab.get("avg_r") is not None and math.isfinite(float(lab["avg_r"])):
        n_lab = float(min(LAB_CAP, lab.get("groups") or lab["n"]))
        m_lab = float(lab["avg_r"])
    xs = np.clip(np.asarray([x for x in live_rs if x is not None and math.isfinite(x)], float), -3.0, 5.0)
    n_live = float(len(xs))
    den = kappa0 + n_lab + n_live
    mean = (n_lab * m_lab + float(xs.sum())) / den
    sd_lab = float(lab.get("sd_r") or 1.0) if n_lab else 1.0
    var = max(1.0, float(xs.var(ddof=1)) if n_live >= 5 else sd_lab ** 2)
    return {"mean": mean, "sd": math.sqrt(var / den), "var": var, "lab_n": int(n_lab), "lab_mean": m_lab,
            "live_n": int(n_live), "live_mean": float(xs.mean()) if n_live else None, "kappa0": kappa0}


def agent_posterior(live: list[dict], lab: dict | None, agent_b: float | None = None) -> dict:
    """live: closed trades [{r, net}], newest last. lab: backtest summary {n, win_rate, avg_win_r, avg_loss_r, rs}."""
    lw = sum(1 for t in live if (t.get("net") or 0) > 0)
    ll = len(live) - lw
    a, b = 1.0, 1.0
    lab_rs: list[float] = []
    w = 0.0
    if lab and lab.get("n"):
        w = min(1.0, LAB_CAP / lab["n"])
        a += w * lab["n"] * lab.get("win_rate", 0.0)
        b += w * lab["n"] * (1 - lab.get("win_rate", 0.0))
        lab_rs = list(lab.get("rs") or [])[-LAB_CAP:]
    a += lw
    b += ll
    p_post = a / (a + b)
    live_rs = [float(t["r"]) for t in live if t.get("r") is not None and math.isfinite(t["r"])]
    rs = lab_rs + live_rs
    wins = [x for x in rs if x > 0]
    losses = [-x for x in rs if x < 0]
    b_emp = (float(np.mean(wins)) / float(np.mean(losses))) if len(wins) >= 5 and len(losses) >= 5 else None
    post = A.posterior(rs)
    return {"p_post": p_post, "alpha": a, "beta": b, "live_n": len(live), "live_wins": lw, "lab_weight": w,
            "b_emp": b_emp, "b_agent": agent_b, "mean_r": post.mu_n, "p_edge": post.p_positive, "n_eff": post.n_eff,
            "edge": evidence_edge(lab, live_rs), "_post": post}


def blend_p(p_raw: float | None, p_post: float, p_meta: float | None) -> float:
    parts, ws = [p_post], [0.4]
    if p_raw is not None:
        parts.append(p_raw)
        ws.append(0.4)
    if p_meta is not None:
        parts.append(p_meta)
        ws.append(0.2)
    return float(np.dot(parts, ws) / sum(ws))


def size(nav: float, p: float, b: float, unit_risk: float, mult: float, dd_scale: float, live_n: int,
         max_n: int, risk_mult: float = 1.0, p_edge: float = 0.5, edge: float | None = None, var_r: float = 1.0) -> dict:
    """Units to trade and why. Returns {n, risk_frac, kelly, edge_r, explore, reason}.

    Until an agent has EXPLORE_N live trades it is on probation: its own probability claim and a lucky Thompson draw
    cannot buy full Kelly size. It trades EXPLORE_RISK, or PROBATION_RISK when its backtest-informed P(edge > 0) is
    at least PROBATION_P. Probation trades still count towards its live record."""
    if edge is None:                                     # legacy: the binary-payoff plug-in
        edge = Q.expected_r(p, b)
        k = Q.kelly(p, b)
    else:                                                # continuous Kelly on the evidence: f* = mu / sigma^2
        k = edge / max(var_r, 0.5)
    explore = False
    if edge <= 0 or k <= 0:
        if live_n >= EXPLORE_N:
            return {"n": 0, "risk_frac": 0.0, "kelly": k, "edge_r": edge, "explore": False,
                    "reason": f"negative expected value ({edge:+.2f}R) after {live_n} live trades"}
        risk_frac, explore = EXPLORE_RISK, True
    else:
        risk_frac = min(MAX_RISK, KELLY_FRACTION * k * mult * dd_scale * risk_mult)
        if live_n < EXPLORE_N:
            cap = (PROBATION_RISK if p_edge >= PROBATION_P else EXPLORE_RISK) * min(1.0, dd_scale * risk_mult)
            if risk_frac > cap:
                risk_frac, explore = cap, True
    if unit_risk <= 0:
        return {"n": 0, "risk_frac": risk_frac, "kelly": k, "edge_r": edge, "explore": explore, "reason": "no defined risk"}
    n = int(math.floor(nav * risk_frac / unit_risk))
    n = min(n, max_n)
    if n < 1:
        return {"n": 0, "risk_frac": risk_frac, "kelly": k, "edge_r": edge, "explore": explore,
                "reason": f"one unit risks Rs {unit_risk:,.0f}, more than the Rs {nav * risk_frac:,.0f} allowed"}
    return {"n": n, "risk_frac": risk_frac, "kelly": k, "edge_r": edge, "explore": explore, "reason": "ok"}


def thompson(post: dict, rng: np.random.Generator) -> float:
    return A.thompson_multiplier(post["_post"], MAX_MULT, rng)


def drawdown_scale(nav: float, hwm: float) -> float:
    """Halve risk from an 8% drawdown, quarter it from 12%; the risk manager halts at 15%."""
    dd = 1 - nav / hwm if hwm > 0 else 0.0
    return 1.0 if dd < 0.08 else 0.5 if dd < 0.12 else 0.25
