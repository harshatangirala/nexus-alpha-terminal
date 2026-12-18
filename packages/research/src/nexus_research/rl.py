"""Gymnasium portfolio environment and deterministic baseline policies (GENESIS spec sections 7-8).

Simulation only. Decision at the close of session t (observation uses bars <= t), execution at the OPEN of t+1,
holding until the next decision's execution. Actions are raw scores for [cash, asset_1..asset_N]; the environment
projects them to valid long-only weights (non-negative, sum 1, per-asset cap with the excess in cash). The
projection is the same function in training and evaluation, and ``info`` records proposed vs applied weights.

Reward = log(V_t / V_{t-1}) - lambda_turn * turnover - lambda_dd * increase in drawdown. Costs (fees + half spread
+ stress) are charged on traded notional before the return accrues; NAV <= 0 terminates (failure), it is not just
penalised. Observations: per asset [5-day return, 20-day return, 20-day volatility, current weight] + cash weight
+ a feature mask (missing values are zeroed and flagged, never imputed from the future).
"""
from __future__ import annotations

from dataclasses import dataclass

import gymnasium as gym
import numpy as np
import pandas as pd
from gymnasium import spaces


@dataclass
class EnvConfig:
    step_sessions: int = 5
    max_weight: float = 0.25
    cost_bps: float = 6.0              # one-way fees + half spread, in bps of traded notional
    stress: float = 1.0
    lambda_turn: float = 0.0
    lambda_dd: float = 0.0
    initial_nav: float = 1.0


def project(raw: np.ndarray, max_weight: float) -> np.ndarray:
    """Scores -> long-only weights [cash, assets] with per-asset cap; invalid input -> all cash."""
    x = np.asarray(raw, dtype=float).ravel()
    if not np.all(np.isfinite(x)):
        x = np.zeros_like(x)
        x[0] = 1.0
    x = np.clip(x, 0.0, None)
    s = x.sum()
    w = x / s if s > 0 else np.eye(len(x))[0]
    a = np.minimum(w[1:], max_weight)
    return np.concatenate([[1.0 - a.sum()], a])


class PortfolioEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, opens: pd.DataFrame, closes: pd.DataFrame, cfg: EnvConfig | None = None, start: int = 60) -> None:
        self.cfg = cfg or EnvConfig()
        self.opens, self.closes = opens.to_numpy(float), closes.to_numpy(float)
        self.index = closes.index
        self.n = closes.shape[1]
        lr = np.log(closes).diff()
        self.f_r5 = (np.log(closes) - np.log(closes.shift(5))).to_numpy(float)
        self.f_r20 = (np.log(closes) - np.log(closes.shift(20))).to_numpy(float)
        self.f_v20 = (lr.rolling(20, min_periods=20).std()).to_numpy(float)
        self.start = start
        self.observation_space = spaces.Box(-np.inf, np.inf, shape=(5 * self.n + 1,), dtype=np.float32)
        self.action_space = spaces.Box(0.0, 1.0, shape=(self.n + 1,), dtype=np.float32)

    # ----------------------------------------------------------------------------------------------- core
    def _obs(self) -> np.ndarray:
        t = self.t
        feats = np.stack([self.f_r5[t], self.f_r20[t], self.f_v20[t]], axis=1)          # (n, 3)
        mask = np.isfinite(feats).all(1).astype(float)
        feats = np.nan_to_num(feats)
        per = np.concatenate([feats, self.w[1:, None], mask[:, None]], axis=1).ravel()
        return np.concatenate([per, [self.w[0]]]).astype(np.float32)

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        self.t = self.start
        self.nav = self.cfg.initial_nav
        self.peak = self.nav
        self.w = np.eye(self.n + 1)[0]                     # start in cash
        return self._obs(), {"t": str(self.index[self.t])}

    def step(self, action):
        cfg = self.cfg
        proposed = np.asarray(action, dtype=float)
        w_new = project(proposed, cfg.max_weight)
        t_exec = self.t + 1
        t_next = min(self.t + cfg.step_sessions + 1, len(self.index) - 1)
        if t_exec >= len(self.index) - 1:
            return self._obs(), 0.0, True, False, {"reason": "end of data"}
        op = self.opens[t_exec]
        tradable = np.isfinite(op) & (op > 0)
        w_new[1:][~tradable] = self.w[1:][~tradable]       # cannot trade without a valid open: keep the old weight
        w_new[0] = 1.0 - w_new[1:].sum()
        turnover = 0.5 * np.abs(w_new - self.w).sum()
        cost = turnover * 2 * cfg.cost_bps / 1e4 * cfg.stress
        nav_after_cost = self.nav * (1 - cost)
        gross = np.where(tradable, self.opens[t_next] / np.where(op > 0, op, np.nan), 1.0)
        gross = np.nan_to_num(gross, nan=1.0)
        port = w_new[0] + float((w_new[1:] * gross).sum())
        new_nav = nav_after_cost * port
        drift = np.concatenate([[w_new[0]], w_new[1:] * gross]) / max(port, 1e-12)
        dd_before = 1 - self.nav / self.peak
        self.peak = max(self.peak, new_nav)
        dd_after = 1 - new_nav / self.peak if self.peak > 0 else 1.0
        terminated = new_nav <= 0
        reward = (np.log(new_nav / self.nav) if new_nav > 0 else -10.0) - cfg.lambda_turn * turnover \
            - cfg.lambda_dd * max(0.0, dd_after - dd_before)
        info = {"t": str(self.index[self.t]), "proposed": proposed.tolist(), "applied": w_new.tolist(), "turnover": turnover,
                "cost": cost, "nav": new_nav}
        self.nav, self.w, self.t = new_nav, drift, t_next - 1
        truncated = self.t + cfg.step_sessions + 1 >= len(self.index)
        return self._obs(), float(reward), bool(terminated), bool(truncated), info


# --------------------------------------------------------------------------------------- baselines
def policy_cash(obs: np.ndarray, n: int) -> np.ndarray:
    return np.eye(n + 1)[0]


def policy_equal_weight(obs: np.ndarray, n: int) -> np.ndarray:
    return np.concatenate([[0.0], np.ones(n)])


def policy_momentum(obs: np.ndarray, n: int, k: int = 5) -> np.ndarray:
    r20 = obs[: 5 * n].reshape(n, 5)[:, 1]
    a = np.zeros(n + 1)
    a[1 + np.argsort(-r20)[:k]] = 1.0
    return a


def policy_inverse_vol(obs: np.ndarray, n: int) -> np.ndarray:
    v = obs[: 5 * n].reshape(n, 5)[:, 2]
    return np.concatenate([[0.0], np.where(v > 0, 1.0 / np.maximum(v, 1e-6), 0.0)])


BASELINES = {"cash": policy_cash, "equal_weight": policy_equal_weight, "momentum_top5": policy_momentum,
             "inverse_vol": policy_inverse_vol}


def run_policy(env: PortfolioEnv, policy, seed: int = 0) -> dict:
    obs, _ = env.reset(seed=seed)
    navs, turns, done = [env.nav], [], False
    while not done:
        obs, r, term, trunc, info = env.step(policy(obs, env.n))
        if "nav" in info:
            navs.append(info["nav"])
            turns.append(info["turnover"])
        done = term or trunc
    nav = np.array(navs)
    ret = nav[1:] / nav[:-1] - 1
    per_year = 252 / env.cfg.step_sessions
    return {"final_nav": float(nav[-1]), "steps": len(ret),
            "ann_return": float(nav[-1] ** (per_year / max(len(ret), 1)) - 1),
            "sharpe": float(ret.mean() / ret.std(ddof=1) * np.sqrt(per_year)) if len(ret) > 2 and ret.std() > 0 else float("nan"),
            "max_drawdown": float((nav / np.maximum.accumulate(nav) - 1).min()), "avg_turnover": float(np.mean(turns)) if turns else 0.0}
