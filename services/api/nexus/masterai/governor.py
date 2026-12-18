"""Governor: which agents may risk capital, how many trades the fund takes, and whether a trade clears its costs.

Why it exists (first live session, 2026-12-16): the fund lost Rs 86,177 (-1.72%) in one day, Rs 84,143 of it on 79
intraday trades, turning over Rs 17.2 crore (3.4x NAV) and paying Rs 38,486 in charges. Most of those trades came from
agents the backtest lab had already rejected (VWAP_REV: 4,961 replayed trades at -0.57R, t = -33), which the old CIO
still let trade at an "exploration" size until they had 25 live trades. Evidence the fund already had was paid for again.

The rules, in the order a proposal meets them:
* Licence ladder per agent. LIVE (Kelly sizing up to the cap), PROBATION (0.10% of NAV at risk, one trade a day),
  SHADOW (no capital: trades go to a separate shadow book with the same fills and charges, so the agent keeps building
  a record), BENCHED (owner only). Arbitrage agents start on probation (their after-cost profit is computed at entry);
  a backtest earns probation only with a session-clustered t of at least PROBATION_T (2026-12-17 review: "PROMISING"
  at t >= 1.0 and "UNPROVEN" with a positive average had licensed agents whose evidence was indistinguishable from
  luck); everything else starts in shadow.
* Promotion uses an always-valid test (evidence.always_valid_pass): the record is looked at every session, and a
  fixed-sample rule peeked at that often promotes no-edge agents most of the time (simulated on the old rule: 65% of
  no-edge shadow agents reached probation and 40% of no-edge probation agents reached LIVE within 250 trades). The
  error is budgeted across the agent family: FAMILY_ALPHA_PROBATION / n_agents per agent for shadow -> probation,
  FAMILY_ALPHA_LIVE / n_agents for probation -> LIVE. Demotion keeps the Bayesian posterior rules (fast to act on
  losses, which is the safe direction).
* Costs. Round-trip charges plus slippage, in R, must stay under MAX_COST_R (a stop too tight for the charges is a
  losing design whatever the signal), and the expected R after costs must clear a hurdle that rises with every trade
  already taken today (the daily budget is scarce, so later trades must be better).
* Timing and cool-downs: no intraday entries in the first 15 minutes or after 14:45; no new trade in a stock that
  stopped out today; an agent that has lost 1.5R today stops for the day.
* Budgets: at most MAX_TRADES new live trades a day (3 intraday), per-agent limits by licence, and a turnover cap.
* P&L throttle: after a 0.75% day loss only LIVE agents trade, at half size and a higher hurdle; after 1.25% only
  arbitrage. The risk manager's 2.5% daily stop and 15% drawdown halt still sit behind all of this.
Shadow trades skip the edge hurdle and the fund-level budgets (they cost nothing and their job is to measure the raw
signal), but they meet the same cost, timing and per-agent limits so the record they build is the one live trading
would get.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

from .. import fees_in as F
from ..strategies import allocator as A
from . import evidence as E
from .costs import PRODUCT_SEGMENT, breakdown, slip_bps

LIVE, PROBATION, SHADOW, BENCHED = "LIVE", "PROBATION", "SHADOW", "BENCHED"
LICENCES = (LIVE, PROBATION, SHADOW, BENCHED)
ARBITRAGE = frozenset({"CARRY_ARB", "PARITY_ARB"})       # profit locked at entry by a no-arbitrage relation
EXTERNAL_GATE = frozenset({"COLAB_NN"})                    # validated out of sample elsewhere (its own AUC gate)
HEDGED = frozenset({"PAIR", "CAL_SPREAD", "BASKET"})       # market-neutral structures: half their gross counts as turnover

DEFAULTS: dict = {
    "max_trades_day": 8,            # new live trades a day across the fund (hedges excluded)
    "max_intraday_day": 3,          # of which intraday (MIS)
    "max_agent_live": 3,            # per agent per day, LIVE licence
    "max_agent_probation": 1,       # per agent per day, PROBATION licence
    "max_agent_shadow": 3,          # per agent per day in the shadow book
    "max_turnover_x": 1.0,          # entry notional per day / NAV (arbitrage exempt: hedged notional)
    "max_cost_r": 0.15,             # round-trip charges + slippage as a share of the trade's risk
    "hurdle_live": 0.05,            # expected net R after costs, LIVE
    "hurdle_probation": 0.02,       # expected net R after costs, PROBATION
    "hurdle_step": 0.02,            # extra R per live trade already taken today
    "agent_day_stop_r": -1.5,       # an agent stops for the day after this many R lost today
    "soft_stop": 0.0075,            # day loss / NAV: defensive mode
    "hard_stop": 0.0125,            # day loss / NAV: arbitrage only
    "open_quiet_min": 15,           # no intraday entries in the first minutes after 09:15
    "last_intraday_entry": 14 * 60 + 45,
}
BOUNDS: dict = {
    "max_trades_day": (0, 40), "max_intraday_day": (0, 20), "max_agent_live": (1, 10), "max_agent_probation": (0, 5),
    "max_agent_shadow": (0, 10), "max_turnover_x": (0.1, 5.0), "max_cost_r": (0.02, 0.5), "hurdle_live": (0.0, 0.5),
    "hurdle_probation": (0.0, 0.5), "hurdle_step": (0.0, 0.2), "agent_day_stop_r": (-5.0, -0.25), "soft_stop": (0.001, 0.05),
    "hard_stop": (0.002, 0.05), "open_quiet_min": (0, 60), "last_intraday_entry": (10 * 60, 15 * 60),
}
PROBATION_RISK = 0.001              # share of NAV at risk per probation (and shadow) trade
DEFENSIVE_EXTRA = 0.05              # added to the hurdle in defensive mode
DEFENSIVE_SIZE = 0.5

# licence review
SHADOW_N, SHADOW_N_STRONG = 30, 60  # shadow trades before promotion (more when the backtest was strongly negative)
STRONG_NEG_T = -3.0
PROMOTE_P = 0.80                    # posterior P(mean R > 0) to move up
PROMOTE_MEAN = 0.05                 # and a mean net R at least this
LIVE_N = 25                         # probation trades before LIVE
DEMOTE_N, DEMOTE_P = 12, 0.25       # probation -> shadow
LIVE_DEMOTE_P, LIVE_KILL_P = 0.35, 0.20
LOSS_R_LIMIT = -5.0                 # cumulative R under the current licence that sends it back to shadow
DD_R_LIMIT = 8.0                    # LIVE drawdown in R
PROBATION_T = 2.0                   # session-clustered backtest t a directional agent needs for probation capital
FAMILY_ALPHA_PROBATION = 0.20       # family-wise false-promotion budget, shadow -> probation (probation risk is small)
FAMILY_ALPHA_LIVE = 0.05            # family-wise false-promotion budget, probation -> LIVE
N_AGENTS = 23                       # the family the budgets are split across (the fund passes its own count)
CUSUM_K, CUSUM_H = 0.5, 5.0         # Page CUSUM (display only: with a fixed +0.05R reference it alarms on the falls
                                    # the 8R drawdown rule already catches; the kill rule is the always-valid test)


def lab_supports_probation(lab: dict | None) -> bool:
    """Backtest evidence strong enough for small capital: WORKING, or a positive mean with clustered t >= PROBATION_T."""
    lab = lab or {}
    if lab.get("verdict") == "WORKING":
        return True
    return lab.get("verdict") in ("PROMISING", "UNPROVEN") and (lab.get("avg_r") or 0) > 0 and (lab.get("t") or 0) >= PROBATION_T


def initial_licence(agent_id: str, lab: dict | None) -> tuple[str, str]:
    """Starting licence from what the fund already knows (the backtest lab), before any live evidence."""
    if agent_id in ARBITRAGE:
        return PROBATION, "arbitrage: the profit after every charge is computed at entry"
    if agent_id in EXTERNAL_GATE:
        return PROBATION, "trades only when its out-of-sample AUC gate passes"
    lab = lab or {}
    v, avg, t = lab.get("verdict"), lab.get("avg_r"), lab.get("t")
    if v == "WORKING":
        return LIVE, f"backtest WORKING (avg {avg:+.2f}R, t {t:.1f} above the multiple-testing hurdle)"
    if lab_supports_probation(lab):
        return PROBATION, f"backtest {v} (avg {avg:+.2f}R, clustered t {t:.1f} >= {PROBATION_T}): small size until the live record proves it"
    if v in ("PROMISING", "UNPROVEN", "WARMING UP") and (avg or 0) > 0:
        return SHADOW, (f"backtest {v} (avg {avg:+.2f}R, t {(t or 0):.1f} < {PROBATION_T}): indistinguishable from luck, "
                        f"shadow trades until the record proves it")
    if v == "NOT WORKING":
        return SHADOW, (f"backtest NOT WORKING (avg {avg:+.2f}R, t {t:+.1f}): shadow trades only, no capital, until its "
                        f"shadow record turns positive")
    return SHADOW, "no backtest evidence: shadow trades first"


def _dd_r(rs: list[float]) -> float:
    eq = np.cumsum([0.0, *rs])
    return float((np.maximum.accumulate(eq) - eq).max()) if len(eq) > 1 else 0.0


BASES = ("lab", "record", "owner", "rule")    # why a licence was granted (see licence_basis)


def licence_basis(entry: dict | None) -> str:
    """Why the current licence was granted: "lab" (backtest evidence alone), "record" (promoted on its own trades),
    "owner" (set by the owner), "rule" (arbitrage / external gate). Licences stored before 2026-12-17 carry no basis:
    it is inferred from the stored reason."""
    e = entry or {}
    if e.get("basis") in BASES:
        return e["basis"]
    why = str(e.get("why", ""))
    if why.startswith("set by the owner"):
        return "owner"
    if "promoted" in why or "full licence" in why or "down to probation" in why:
        return "record"
    if why.startswith(("arbitrage", "trades only when")):
        return "rule"
    return "lab"


def review(agent_id: str, lic: str, live_rs: list[float], shadow_rs: list[float], lab: dict | None,
           n_agents: int = N_AGENTS, basis: str = "lab", live_sessions: list | None = None,
           shadow_sessions: list | None = None) -> tuple[str, str] | None:
    """New (licence, reason) from the trades made under the CURRENT licence (oldest first), or None to keep it.
    BENCHED is the owner's decision and never changed here. ``basis``: why the current licence was granted; only a
    licence granted on the backtest alone is withdrawn when the backtest falls below the probation bar (an agent
    promoted on its own shadow record starts its probation record empty and must not bounce straight back).
    ``*_sessions``: one IST trading-day label per trade; when given, promotion must also clear the bar on session
    sums and the kill rule runs on session sums (trades on one day are one bet on that day)."""
    lab = lab or {}
    fam = max(1, int(n_agents))
    if lic == BENCHED:
        return None
    if lic == SHADOW:
        need = SHADOW_N_STRONG if (lab.get("t") or 0) <= STRONG_NEG_T else SHADOW_N
        if len(shadow_rs) >= need:
            ev = E.record_pass(shadow_rs, shadow_sessions, FAMILY_ALPHA_PROBATION / fam, min_mean=PROMOTE_MEAN)
            if ev["pass"]:
                return PROBATION, (f"shadow record {ev['n']} trades, mean {ev['mean']:+.2f}R, sum {ev['sum']:+.1f}R clears the "
                                   f"always-valid bar {ev['need']:.1f}R: promoted to probation")
        if lab_supports_probation(lab):
            p = A.posterior(shadow_rs)
            if len(shadow_rs) < 10 or p.p_positive >= 0.4:
                return PROBATION, (f"backtest now {lab['verdict']} (clustered t {(lab.get('t') or 0):.1f}) and the shadow "
                                   f"record does not contradict it")
        return None
    rs = live_rs
    p = A.posterior(rs)
    kill = E.record_fail(rs, live_sessions, FAMILY_ALPHA_LIVE / fam)
    if kill["fail"]:
        unit = f"{kill['sessions']} sessions" if kill.get("sessions") else f"{kill['n']} trades"
        return SHADOW, (f"{lic.lower()} record {unit}, sum {kill['sum']:+.1f}R is below the always-valid losing bar "
                        f"{kill['need']:.1f}R (mean R < 0 at family level {FAMILY_ALPHA_LIVE}): retired to shadow")
    if lic == PROBATION:
        ev = E.record_pass(rs, live_sessions, FAMILY_ALPHA_LIVE / fam, min_mean=1e-9)
        if len(rs) >= LIVE_N and ev["pass"]:
            return LIVE, (f"{len(rs)} probation trades, mean {ev['mean']:+.2f}R, sum {ev['sum']:+.1f}R clears the always-valid "
                          f"bar {ev['need']:.1f}R: full licence")
        if len(rs) >= DEMOTE_N and p.p_positive < DEMOTE_P:
            return SHADOW, f"{len(rs)} probation trades, mean {p.mean:+.2f}R, P(edge > 0) {100 * p.p_positive:.0f}%: back to shadow"
        if rs and sum(rs) <= LOSS_R_LIMIT:
            return SHADOW, f"lost {sum(rs):.1f}R on probation: back to shadow"
        if (agent_id not in ARBITRAGE | EXTERNAL_GATE and lab.get("verdict") == "NOT WORKING" and (lab.get("t") or 0) <= STRONG_NEG_T
                and (len(rs) < DEMOTE_N or p.p_positive < 0.6)):
            return SHADOW, f"backtest now NOT WORKING (t {lab.get('t'):+.1f}) and the live record does not outweigh it"
        if (basis == "lab" and agent_id not in ARBITRAGE | EXTERNAL_GATE and lab and not lab_supports_probation(lab)
                and not E.record_pass(rs, live_sessions, FAMILY_ALPHA_PROBATION / fam, min_mean=PROMOTE_MEAN)["pass"]):
            return SHADOW, (f"backtest {lab.get('verdict')} (avg {(lab.get('avg_r') or 0):+.2f}R, t {(lab.get('t') or 0):.1f}) is below "
                            f"the probation bar (clustered t >= {PROBATION_T}) and the live record does not clear it either")
        return None
    if lic == LIVE:
        recent = rs[-60:]
        pr = A.posterior(recent)
        dd = _dd_r(rs)
        if dd >= DD_R_LIMIT or (len(recent) >= 15 and pr.p_positive < LIVE_KILL_P):
            return SHADOW, f"live drawdown {dd:.1f}R, recent P(edge > 0) {100 * pr.p_positive:.0f}%: back to shadow"
        if len(recent) >= 15 and pr.p_positive < LIVE_DEMOTE_P:
            return PROBATION, f"recent {len(recent)} trades, P(edge > 0) {100 * pr.p_positive:.0f}%: down to probation"
    return None


# ------------------------------------------------------------------ costs
def round_trip_cost(legs: list[tuple[dict, str, int, float]], stop_share: float = 0.5, passive_entry: bool = False,
                    target_share: float = 0.0, impact: list[float | None] | None = None) -> dict:
    """Expected charges + slippage of opening and closing the legs at their reference prices.
    legs: (instrument, entry side, quantity, price). Entry slippage is waived for a passive (limit) entry; exits pay the
    slippage schedule except the share expected at a resting target, and stops pay the extra stop slippage.
    ``impact``: per leg, the order's square-root impact in bp (execution.impact_bps) or None. A leg pays the larger of
    its schedule and its impact on every crossing, and its impact even on a passive entry (a resting order that fills
    is filled by flow that moves the price: size is never free)."""
    charges = slip = imp_extra = 0.0
    for i, (inst, side, qty, px) in enumerate(legs):
        if qty <= 0 or px <= 0:
            continue
        seg = PRODUCT_SEGMENT[inst["product"]]
        out = "sell" if side == "buy" else "buy"
        charges += breakdown(side, qty, px, seg)["total"] + breakdown(out, qty, px, seg)["total"]
        sched = slip_bps(inst["product"])
        imp = (impact[i] if impact and i < len(impact) else None) or 0.0
        bps_in = imp if passive_entry else max(sched, imp)
        bps_out = (1 - target_share) * max(sched, imp) + stop_share * F.STOP_EXTRA_BPS
        base = (0.0 if passive_entry else sched) + (1 - target_share) * sched + stop_share * F.STOP_EXTRA_BPS
        slip += qty * px * (bps_in + bps_out) / 1e4
        imp_extra += qty * px * (bps_in + bps_out - base) / 1e4
    return {"charges": round(charges, 2), "slippage": round(slip, 2), "total": round(charges + slip, 2),
            "impact_extra": round(imp_extra, 2)}


# ------------------------------------------------------------------ the gate
@dataclass
class Verdict:
    ok: bool
    why: str
    hurdle: float = 0.0
    edge_net: float = 0.0
    cost_r: float = 0.0
    size_mult: float = 1.0
    mode: str = "normal"


class Governor:
    def __init__(self, state: dict | None = None, cfg: dict | None = None) -> None:
        state = state or {}
        self.lic: dict[str, dict] = {k: dict(v) for k, v in (state.get("lic") or {}).items()}
        self.cfg = {**DEFAULTS, **(state.get("cfg") or {}), **(cfg or {})}
        self.day = state.get("day", "")
        self.used = state.get("used") or self._fresh()

    @staticmethod
    def _fresh() -> dict:
        return {"trades": 0, "intraday": 0, "turnover": 0.0, "by_agent": {}, "shadow_by_agent": {}, "stopped": [],
                "rejects": {}, "baskets": []}

    # -------------------------------------------------------------- state
    def to_state(self) -> dict:
        return {"lic": self.lic, "cfg": self.cfg, "day": self.day, "used": self.used}

    def start_day(self, day: str) -> None:
        if day != self.day:
            self.day, self.used = day, self._fresh()

    def licence(self, agent_id: str) -> str:
        return (self.lic.get(agent_id) or {}).get("lic", SHADOW)

    def set_licence(self, agent_id: str, lic: str, why: str, now: float, basis: str | None = None) -> bool:
        if lic not in LICENCES:
            raise ValueError(f"unknown licence {lic}")
        cur = self.lic.get(agent_id)
        if cur and cur.get("lic") == lic:
            return False
        hist = (cur or {}).get("history", [])
        if cur:
            hist = [*hist, {"lic": cur["lic"], "since": cur["since"], "until": now, "why": cur.get("why", "")}][-12:]
        entry = {"lic": lic, "since": now, "why": why, "history": hist}
        entry["basis"] = basis if basis in BASES else licence_basis(entry)
        self.lic[agent_id] = entry
        return True

    def ensure(self, agent_ids: list[str], lab_agents: dict, now: float) -> list[tuple[str, str, str]]:
        """Give every agent without a licence its starting one. Returns [(agent, licence, why)] for new ones."""
        out = []
        for aid in agent_ids:
            if aid not in self.lic:
                lic, why = initial_licence(aid, lab_agents.get(aid))
                self.set_licence(aid, lic, why, now, basis="rule" if aid in ARBITRAGE | EXTERNAL_GATE else "lab")
                out.append((aid, lic, why))
        return out

    def update_cfg(self, changes: dict) -> dict:
        for k, v in changes.items():
            if k not in BOUNDS:
                raise ValueError(f"unknown governor setting {k}")
            lo, hi = BOUNDS[k]
            v = float(v)
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
            self.cfg[k] = int(v) if isinstance(DEFAULTS[k], int) else v
        return self.cfg

    # -------------------------------------------------------------- day bookkeeping
    @staticmethod
    def turnover_of(agent_id: str, structure: str, notional: float) -> float:
        if agent_id in ARBITRAGE:
            return 0.0
        return abs(notional) * (0.5 if structure in HEDGED else 1.0)

    def record(self, agent_id: str, structure: str, notional: float, shadow: bool, basket: bool = False, sign: int = 1) -> None:
        """Count a trade against today's budgets (sign=-1 gives it back: a passive order that never filled).
        The members of one rebalance basket count as one trade."""
        if shadow:
            d = self.used["shadow_by_agent"]
            d[agent_id] = max(0, d.get(agent_id, 0) + sign)
            return
        self.used["turnover"] = max(0.0, self.used["turnover"] + sign * self.turnover_of(agent_id, structure, notional))
        baskets = self.used.setdefault("baskets", [])
        if basket:
            if sign > 0 and agent_id in baskets:
                return                                     # this basket was counted with its first member
            if sign > 0:
                baskets.append(agent_id)
        self.used["trades"] = max(0, self.used["trades"] + sign)
        if structure == "EQ_MIS":
            self.used["intraday"] = max(0, self.used["intraday"] + sign)
        d = self.used["by_agent"]
        d[agent_id] = max(0, d.get(agent_id, 0) + sign)

    def release(self, agent_id: str, structure: str, notional: float, shadow: bool) -> None:
        self.record(agent_id, structure, notional, shadow, sign=-1)

    def record_stop(self, sym: str) -> None:
        if sym not in self.used["stopped"]:
            self.used["stopped"].append(sym)

    def note_reject(self, why_key: str) -> None:
        r = self.used["rejects"]
        r[why_key] = r.get(why_key, 0) + 1

    def mode(self, day_pnl_frac: float) -> str:
        if day_pnl_frac <= -self.cfg["hard_stop"]:
            return "arbitrage only"
        if day_pnl_frac <= -self.cfg["soft_stop"]:
            return "defensive"
        return "normal"

    def hurdle(self, lic: str, mode: str) -> float:
        base = self.cfg["hurdle_live"] if lic == LIVE else self.cfg["hurdle_probation"]
        return base + self.cfg["hurdle_step"] * self.used["trades"] + (DEFENSIVE_EXTRA if mode == "defensive" else 0.0)

    # -------------------------------------------------------------- the decision
    def gate(self, *, agent: str, lic: str, structure: str, sym: str, edge_r: float, cost: float, risk_inr: float,
             notional: float, minute: int, nav: float, day_pnl_frac: float, agent_day_r: float, basket: bool = False) -> Verdict:
        """May this proposal trade, and in which book? ``edge_r`` is the CIO's expected R before costs (arbitrage
        agents state theirs after costs). Shadow licences are checked against the shadow book's limits. Later members
        of a rebalance basket already admitted today only meet the cost, throttle and turnover checks."""
        c = self.cfg
        shadow = lic == SHADOW
        arb = agent in ARBITRAGE
        member = basket and agent in self.used.setdefault("baskets", [])
        if lic == BENCHED:
            return self._no("benched by the owner", "benched")
        cost_r = cost / risk_inr if risk_inr > 0 else math.inf
        edge_net = edge_r if arb else edge_r - cost_r
        if not arb and cost_r > c["max_cost_r"]:
            return self._no(f"round-trip costs are {100 * cost_r:.0f}% of the risk (limit {100 * c['max_cost_r']:.0f}%): "
                            f"the stop is too tight for the charges", "cost", cost_r=cost_r, edge_net=edge_net)
        if structure == "EQ_MIS":
            if minute < 9 * 60 + 15 + c["open_quiet_min"]:
                return self._no(f"no intraday entries in the first {c['open_quiet_min']} minutes (opening noise, wide spreads)",
                                "timing", cost_r=cost_r, edge_net=edge_net)
            if minute > c["last_intraday_entry"]:
                return self._no("too late in the session for a new intraday trade", "timing", cost_r=cost_r, edge_net=edge_net)
        if sym in self.used["stopped"] and structure in ("EQ_MIS", "EQ_CNC", "FUT"):
            return self._no(f"{sym} stopped out earlier today: cooling off", "cooldown", cost_r=cost_r, edge_net=edge_net)
        if agent_day_r <= c["agent_day_stop_r"]:
            return self._no(f"{agent} is down {agent_day_r:.1f}R today: done for the day", "agent day stop",
                            cost_r=cost_r, edge_net=edge_net)
        if shadow:
            n = self.used["shadow_by_agent"].get(agent, 0)
            if n >= c["max_agent_shadow"] and not member:
                return self._no(f"{agent} already has {n} shadow trades today", "budget", cost_r=cost_r, edge_net=edge_net)
            return Verdict(True, "shadow: no capital, recorded for the agent's track record", 0.0, edge_net, cost_r, 1.0, "shadow")
        mode = self.mode(day_pnl_frac)
        if mode == "arbitrage only" and not arb:
            return self._no(f"day loss {100 * day_pnl_frac:.2f}% of NAV: only arbitrage trades until tomorrow", "pnl throttle",
                            cost_r=cost_r, edge_net=edge_net)
        if mode == "defensive" and lic != LIVE and not arb:
            return self._no(f"day loss {100 * day_pnl_frac:.2f}% of NAV: defensive mode, only fully licensed agents",
                            "pnl throttle", cost_r=cost_r, edge_net=edge_net)
        mult = DEFENSIVE_SIZE if mode == "defensive" else 1.0
        if member:
            if self.used["turnover"] + self.turnover_of(agent, structure, notional) > c["max_turnover_x"] * nav:
                return self._no("turnover cap reached for the rest of this basket", "turnover", 0.0, edge_net, cost_r)
            return Verdict(True, "ok (member of a basket admitted today)", 0.0, edge_net, cost_r, mult, mode)
        h = self.hurdle(lic, mode)
        if edge_net < h:
            return self._no(f"expected {edge_net:+.3f}R after costs, below the {h:.3f}R hurdle "
                            f"({self.used['trades']} trades already taken today)", "hurdle", h, edge_net, cost_r)
        if self.used["trades"] >= c["max_trades_day"]:
            return self._no(f"daily budget of {c['max_trades_day']} trades used", "budget", h, edge_net, cost_r)
        if structure == "EQ_MIS" and self.used["intraday"] >= c["max_intraday_day"]:
            return self._no(f"daily intraday budget of {c['max_intraday_day']} used", "budget", h, edge_net, cost_r)
        lim = c["max_agent_live"] if lic == LIVE else c["max_agent_probation"]
        n = self.used["by_agent"].get(agent, 0)
        if n >= lim:
            return self._no(f"{agent} ({lic.lower()}) already traded {n} time{'s' if n != 1 else ''} today (limit {lim})",
                            "budget", h, edge_net, cost_r)
        add = self.turnover_of(agent, structure, notional)
        if add and self.used["turnover"] + add > c["max_turnover_x"] * nav:
            return self._no(f"turnover cap: Rs {self.used['turnover'] + add:,.0f} would exceed "
                            f"{c['max_turnover_x']:.1f}x NAV today", "turnover", h, edge_net, cost_r)
        return Verdict(True, "ok", h, edge_net, cost_r, mult, mode)

    def _no(self, why: str, key: str, hurdle: float = 0.0, edge_net: float = 0.0, cost_r: float = 0.0) -> Verdict:
        self.note_reject(key)
        return Verdict(False, why, hurdle, edge_net, cost_r)

    def view(self) -> dict:
        return {"cfg": self.cfg, "bounds": BOUNDS, "day": self.day, "used": self.used,
                "licences": {k: {kk: vv for kk, vv in v.items()} for k, v in self.lic.items()}}


def verdict_dict(v: Verdict) -> dict:
    return {k: (round(x, 4) if isinstance(x, float) and math.isfinite(x) else x) for k, x in asdict(v).items()}
