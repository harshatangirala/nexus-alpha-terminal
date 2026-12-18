"""Reinforcement learning for the fund, sized to the data it actually has.

Two learners, each validated before it touches capital:

1. Trade gate (a contextual bandit, i.e. one-step RL). Per agent, Bayesian linear regression of the trade's realised
   NET R on its context: market trend, India VIX, NIFTY momentum, time of day, the stock's ATR, side, the estimated cost
   in R and the signal's strength. Normal-Inverse-Gamma prior centred on zero edge. A proposal from a licensed agent is
   taken only if a Thompson draw of its net R in this context is positive, so uncertain contexts still get explored at
   the licence's small size while contexts that keep losing are shut out. Learns from the lab's replayed trades (down-
   weighted: survivorship and simulated fills) and from every live and shadow trade (full weight).
   Validation: walk-forward on the lab rows (fit on the oldest 70%, test on the newest 30%): does keeping only the
   trades the model rates positive beat taking them all?

2. Exit policy (multi-step RL: optimal stopping). For each agent, the bar-by-bar paths of its replayed trades give, at
   every bar after entry, a state (unrealised net R, how long it has been held, how much of its best R it has given
   back) and two actions: EXIT now or HOLD under the agent's own rules. Prices do not depend on the action, so any
   stopping policy can be evaluated exactly on the logged paths; Monte-Carlo policy iteration finds the best tabular
   policy. The agent's stop and target stay in force: the policy can only close a trade EARLIER. It is adopted for an
   agent only if, on the newest 30% of trades it never saw, it beats the agent's own exits by at least ADOPT_DELTA R with
   a paired t of ADOPT_T.

Why not deep RL: an agent makes a few trades a day; a policy network would memorise noise. These two are the textbook
methods for "learn from few, noisy rewards" and they report their own out-of-sample evidence.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import evidence as E

CTX_NAMES = ("bias", "trend", "vix", "mom20", "time", "atr", "side", "cost_r", "strength")
DIM = len(CTX_NAMES)
LAMBDA, A0, B0 = 4.0, 3.0, 2.0          # prior: theta ~ N(0, sigma^2 / LAMBDA), sigma^2 ~ IG(A0, B0)  (sd of R ~ 1)
LAB_W = 0.2                             # weight of one replayed trade relative to a live or shadow trade
LAB_MAX = 800
READY_N = 20.0                          # effective observations before the gate is used
R_CLIP = (-3.0, 5.0)


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def context(features: dict, side: int, minute: int | None, cost_r: float | None = None, strength: float | None = None) -> np.ndarray:
    """Feature vector of a trade's context (missing values contribute 0)."""
    f = features or {}
    mk, vix, mom, atr = _num(f.get("mkt_up")), _num(f.get("vix")), _num(f.get("nifty_r20")), _num(f.get("atr_pct"))
    s = _num(strength)
    return np.array([
        1.0,
        (mk - 0.5) if mk is not None else 0.0,
        _clip((vix - 15.0) / 5.0, -2.0, 3.0) if vix is not None else 0.0,
        _clip(mom / 5.0, -2.0, 2.0) if mom is not None else 0.0,
        _clip((minute - 750.0) / 195.0, -1.0, 1.0) if minute else 0.0,
        _clip((atr - 2.0) / 1.5, -2.0, 3.0) if atr is not None else 0.0,
        1.0 if side > 0 else -1.0,
        _clip(4.0 * (cost_r or 0.0), 0.0, 2.0),
        (s / (1.0 + abs(s))) if s is not None else 0.0,
    ], float)


class LinTS:
    """Bayesian linear regression with a Normal-Inverse-Gamma prior; Thompson sampling of the reward."""

    def __init__(self, dim: int = DIM) -> None:
        self.dim = dim
        self.P = LAMBDA * np.eye(dim)        # precision (up to sigma^2)
        self.b = np.zeros(dim)
        self.yy = 0.0
        self.n = 0.0
        self._cache: tuple | None = None

    def update(self, x: np.ndarray, y: float, w: float = 1.0) -> None:
        y = _clip(float(y), *R_CLIP)
        self.P += w * np.outer(x, x)
        self.b += w * x * y
        self.yy += w * y * y
        self.n += w
        self._cache = None

    def _post(self) -> tuple[np.ndarray, np.ndarray, float, float]:
        if self._cache is None:
            cov = np.linalg.inv(self.P)
            mu = cov @ self.b
            a = A0 + self.n / 2
            bb = B0 + 0.5 * max(self.yy - float(mu @ self.P @ mu), 0.0)
            self._cache = (mu, cov, a, bb)
        return self._cache

    def predict(self, x: np.ndarray) -> tuple[float, float]:
        """Posterior predictive mean and standard deviation of the net R."""
        mu, cov, a, bb = self._post()
        s2 = bb / a
        return float(x @ mu), float(math.sqrt(s2 * (1.0 + float(x @ cov @ x))))

    def mean_sd(self, x: np.ndarray) -> tuple[float, float]:
        """Mean and sd of the EXPECTED net R in this context (parameter uncertainty only)."""
        mu, cov, a, bb = self._post()
        return float(x @ mu), float(math.sqrt(bb / a * float(x @ cov @ x)))

    def sample(self, x: np.ndarray, rng: np.random.Generator) -> float:
        """Thompson draw of the expected net R in this context."""
        mu, cov, a, bb = self._post()
        sig2 = bb / rng.gamma(a, 1.0)
        L = np.linalg.cholesky(sig2 * cov + 1e-12 * np.eye(self.dim))
        th = mu + L @ rng.standard_normal(self.dim)
        return float(x @ th)

    def coef(self) -> dict[str, float]:
        mu = self._post()[0]
        return {k: round(float(v), 4) for k, v in zip(CTX_NAMES, mu)}

    @property
    def ready(self) -> bool:
        return self.n >= READY_N


def _ist_minute(t: float) -> int:
    return int(((t + 19800) % 86400) // 60)


def row_context(row: dict) -> np.ndarray:
    """Context of a trade row (lab ml_rows, or closed live / shadow trades)."""
    f = row.get("features") or {}
    p = row.get("p") or {}
    minute = _ist_minute(row["t"]) if row.get("intraday") else None
    return context(f, int(row.get("side") or 1), minute, p.get("cost_r") if isinstance(p, dict) else None, f.get("priority"))


def fit_gate(lab_rows: list[dict], trades: list[dict]) -> LinTS:
    """lab_rows: {t, side, features, r, intraday}; trades: closed live and shadow trades {opened, side, features, p, r, intraday}."""
    m = LinTS()
    for r in sorted((x for x in lab_rows if x.get("r") is not None), key=lambda x: x["t"])[-LAB_MAX:]:
        m.update(row_context(r), r["r"], LAB_W)
    for tr in trades:
        if tr.get("r") is None:
            continue
        m.update(row_context({**tr, "t": tr.get("opened") or 0}), tr["r"], 1.0)
    return m


GATE_T, GATE_MIN_KEPT = 2.0, 0.2


def family_t(base_t: float, n_family: int) -> float:
    """t a learner must reach when n_family of them (one per agent) are validated at once: the larger of its own bar and
    the HLZ / Bonferroni hurdle for the family. One agent alone keeps its own bar."""
    return float(base_t) if int(n_family) <= 1 else max(float(base_t), E.hlz_hurdle(int(n_family)))


def gate_validated(v: dict | None, n_family: int = 1) -> bool:
    """The gate may refuse trades only if, walk-forward, the trades it would have kept beat all trades (t >= 2, raised to
    the family hurdle when every agent's gate is tested) while keeping at least a fifth of them. A gate that cannot show
    this out of sample stays in learning mode."""
    return bool(v and v.get("kept_r") is not None and v.get("t_vs_all") is not None
                and v["t_vs_all"] >= family_t(GATE_T, n_family)
                and v["kept_r"] > v["base_r"] and v.get("kept_share", 0.0) >= GATE_MIN_KEPT)


def validate_gate(lab_rows: list[dict], split: float = 0.7) -> dict | None:
    """Walk-forward check of the gate on one agent's lab rows."""
    rows = sorted((x for x in lab_rows if x.get("r") is not None), key=lambda x: x["t"])
    if len(rows) < 60:
        return None
    k = int(len(rows) * split)
    train, test = rows[:k], rows[k:]
    m = LinTS()
    for r in train:
        m.update(row_context(r), r["r"], 1.0)
    keep = [r["r"] for r in test if m.mean_sd(row_context(r))[0] > 0]
    allr = [r["r"] for r in test]
    base, kept = float(np.mean(allr)), (float(np.mean(keep)) if keep else None)
    t = None
    if keep and len(keep) > 2:
        sd = float(np.std(keep, ddof=1))
        t = (kept - base) / (sd / math.sqrt(len(keep))) if sd > 0 else None
    return {"n_train": len(train), "n_test": len(test), "base_r": round(base, 4), "kept_r": None if kept is None else round(kept, 4),
            "kept_share": round(len(keep) / len(test), 3), "t_vs_all": None if t is None else round(t, 2)}


# ====================================================================== exit policy (optimal stopping)
U_EDGES = (-0.75, -0.25, 0.25, 0.75, 1.25)      # unrealised net R
P_EDGES = (0.25, 0.5, 1.0)                      # bars held / typical length (75th percentile)
G_EDGES = (0.25, 0.75)                          # best R so far minus current R
N_STATES = (len(U_EDGES) + 1) * (len(P_EDGES) + 1) * (len(G_EDGES) + 1)
MIN_VISITS = 30
MARGIN = 0.02
ADOPT_DELTA, ADOPT_T, ADOPT_N = 0.03, 2.0, 80


def state_of(u: float, prog: float, give: float) -> int:
    iu = int(np.searchsorted(U_EDGES, u, side="right"))
    ip = int(np.searchsorted(P_EDGES, prog, side="right"))
    ig = int(np.searchsorted(G_EDGES, max(give, 0.0), side="right"))
    return (iu * (len(P_EDGES) + 1) + ip) * (len(G_EDGES) + 1) + ig


@dataclass
class Episode:
    t: int                      # entry time (for the chronological split)
    us: np.ndarray              # net R if exited at the close of each decision bar (exit costs included)
    final: float                # the trade's actual net R under the agent's own rules


def _states(ep: Episode, length: float) -> np.ndarray:
    mfe = np.maximum.accumulate(ep.us)
    k = np.arange(1, len(ep.us) + 1)
    return np.array([state_of(float(u), float(kk / length), float(m - u)) for u, kk, m in zip(ep.us, k, mfe)], int)


def evaluate(policy: np.ndarray, eps: list[Episode], length: float) -> np.ndarray:
    """Per-episode net R when exiting at the first bar whose state the policy marks EXIT."""
    out = np.empty(len(eps))
    for i, ep in enumerate(eps):
        st = _states(ep, length)
        hit = np.nonzero(policy[st])[0]
        out[i] = ep.us[hit[0]] if len(hit) else ep.final
    return out


def learn_policy(eps: list[Episode], length: float, iters: int = 5) -> tuple[np.ndarray, dict]:
    """Monte-Carlo policy iteration on logged paths (exogenous prices: every stopping rule is evaluated exactly)."""
    pol = np.zeros(N_STATES, bool)
    sts = [_states(ep, length) for ep in eps]
    q_exit = q_hold = n = None
    for _ in range(iters):
        se = np.zeros(N_STATES)
        sh = np.zeros(N_STATES)
        n = np.zeros(N_STATES)
        for ep, st in zip(eps, sts):
            # outcome of holding past bar k and following the policy afterwards
            g = np.empty(len(st))
            nxt = ep.final
            for k in range(len(st) - 1, -1, -1):
                g[k] = nxt
                nxt = ep.us[k] if pol[st[k]] else nxt
            np.add.at(se, st, ep.us)
            np.add.at(sh, st, g)
            np.add.at(n, st, 1.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            q_exit, q_hold = se / n, sh / n
        new = (n >= MIN_VISITS) & (q_exit > q_hold + MARGIN)
        if np.array_equal(new, pol):
            break
        pol = new
    return pol, {"q_exit": q_exit, "q_hold": q_hold, "visits": n}


def train_validate(eps: list[Episode], split: float = 0.7, n_family: int = 1) -> dict:
    """Learn on the oldest 70% of episodes, adopt only if the newest 30% beat the agent's own exits by ADOPT_DELTA with a
    paired t at least family_t(ADOPT_T, n_family) (every agent's policy is a separate test)."""
    eps = sorted((e for e in eps if math.isfinite(e.final)), key=lambda e: e.t)     # 0-bar trades count in both arms
    need_t = family_t(ADOPT_T, n_family)
    out: dict = {"adopted": False, "n": len(eps), "need_t": round(need_t, 2)}
    if len(eps) < 200:
        out["why"] = f"only {len(eps)} replayed trades with paths (need 200)"
        return out
    k = int(len(eps) * split)
    train, test = eps[:k], eps[k:]
    length = float(max(2.0, np.percentile([len(e.us) for e in train], 75)))
    pol, q = learn_policy(train, length)
    base = np.array([e.final for e in test])
    rl = evaluate(pol, test, length)
    d = rl - base
    sd = float(d.std(ddof=1)) if len(d) > 2 else 0.0
    t = float(d.mean() / (sd / math.sqrt(len(d)))) if sd > 0 else 0.0
    exits = int(sum(1 for i, e in enumerate(test) if rl[i] != e.final))
    out.update({"n_train": len(train), "n_test": len(test), "length": round(length, 1), "states_exit": int(pol.sum()),
                "base_r": round(float(base.mean()), 4), "rl_r": round(float(rl.mean()), 4), "delta": round(float(d.mean()), 4),
                "t": round(t, 2), "early_exit_share": round(exits / len(test), 3)})
    ok = len(test) >= ADOPT_N and out["delta"] >= ADOPT_DELTA and t >= need_t
    out["adopted"] = bool(ok)
    out["why"] = ("beats the agent's own exits out of sample" if ok else
                  f"not adopted: out-of-sample gain {out['delta']:+.3f}R, t {t:.2f} (needs +{ADOPT_DELTA}R and t {need_t:.2f})")
    if ok:                                           # the live policy is refit on every trade
        pol_all, _ = learn_policy(eps, length)
        out["policy"] = [int(i) for i in np.nonzero(pol_all)[0]]
    else:
        out["policy"] = []
    return out


def should_exit(policy_states: list[int], u: float, bars: float, length: float, mfe: float) -> bool:
    if not policy_states:
        return False
    return state_of(u, bars / max(length, 1.0), mfe - u) in set(policy_states)
