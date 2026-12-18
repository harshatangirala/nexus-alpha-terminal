"""Portfolio allocation across overlapping setups (idea #40).

The book is a vector of signed rupee deltas per underlying. Daily returns aligned by trading date over the last ~250
sessions give a Ledoit-Wolf covariance (masterai.construct.ledoit_wolf). From it:

* book volatility (rupees a day) and each position's Euler risk contribution (they sum to the book volatility);
* same-bet clusters: positions whose P&L streams correlate at >= 0.6 (correlation x sign of each position, so a long
  and a short in correlated names offset rather than cluster);
* effective number of bets = 1 / sum of squared absolute risk shares;
* net beta to NIFTY in rupees.

A proposal is judged by what it ADDS: the change in book volatility, its correlation with the book's P&L, the share of
book risk its cluster would carry, and the net beta it adds. Verdicts: veto (same bet, or market beta dressed as an
idea), trim (it would dominate book risk), add (diversifies or hedges). The share rules need a book of at least
MIN_POSITIONS names after the trade (in a two-name book every position carries half the risk). Shadow by default: recorded with every
decision and scored by the attribution replay; the owner can switch it to enforce.
"""
from __future__ import annotations

import math

import numpy as np

from ..masterai.construct import ledoit_wolf

RHO_SAME = 0.6          # P&L correlation that makes two positions the same bet
CLUSTER_MAX = 0.40      # share of book risk one cluster may carry after a trade
BETA_MAX = 0.30         # |net beta rupees| / NAV beyond which a beta-adding trade is vetoed
SHARE_TRIM = 0.35       # a proposal carrying more than this share of book risk is trimmed ...
SHARE_TARGET = 0.25     # ... to about this share
MIN_POSITIONS = 4       # risk shares mean little in a smaller book: below this only the beta rule applies
NEUTRAL = ("CARRY", "PARITY", "CAL_SPREAD")
OPTIONS = ("IRON_CONDOR", "STRADDLE")


def aligned_returns(daily: dict[str, np.ndarray], names: list[str], ref: np.ndarray | None, n: int = 250,
                    min_cover: float = 0.9) -> tuple[np.ndarray, list[str], np.ndarray | None]:
    """Simple daily returns of ``names`` on the reference calendar's last n sessions (rows t, o, h, l, c, v). Names
    covering fewer than ``min_cover`` of the sessions are dropped; a missing session counts as no move. Returns
    (T x N matrix, kept names, reference returns)."""
    if ref is None or len(ref) < 30:
        return np.zeros((0, 0)), [], None
    days = (ref[-(n + 1):, 0] // 86400).astype(np.int64)
    idx = {int(d): i for i, d in enumerate(days)}
    cols, kept = [], []
    for k in names:
        a = daily.get(k)
        if a is None or len(a) < 30:
            continue
        px = np.full(len(days), np.nan)
        for row in a[-(n + 40):]:
            i = idx.get(int(row[0] // 86400))
            if i is not None and row[4] > 0:
                px[i] = row[4]
        if np.isfinite(px).mean() < min_cover:
            continue
        # carry the last price over a missing session (no move), then returns
        for i in range(1, len(px)):
            if not np.isfinite(px[i]) and np.isfinite(px[i - 1]):
                px[i] = px[i - 1]
        r = np.diff(px) / px[:-1]
        cols.append(np.nan_to_num(r, nan=0.0))
        kept.append(k)
    rc = ref[-(n + 1):, 4]
    mret = np.diff(rc) / rc[:-1]
    if not cols:
        return np.zeros((len(mret), 0)), [], mret
    return np.column_stack(cols), kept, mret


def _clusters(cs: np.ndarray, names: list[str]) -> list[list[int]]:
    parent = list(range(len(names)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            if cs[i, j] >= RHO_SAME:
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(names)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def book_risk(w: np.ndarray, R: np.ndarray, names: list[str], mret: np.ndarray | None, labels: dict[str, str] | None = None) -> dict:
    """Risk anatomy of rupee positions ``w`` over return matrix R (T x N, same order as names)."""
    labels = labels or {}
    if R.shape[1] == 0 or not np.any(w):
        return {"sigma": 0.0, "rows": [], "clusters": [], "eff_bets": None, "beta_inr": 0.0, "shrink": None}
    S, shrink = ledoit_wolf(R)
    var = float(w @ S @ w)
    sd = math.sqrt(max(var, 0.0))
    rc = w * (S @ w) / sd if sd > 0 else np.zeros(len(w))
    betas = np.zeros(len(names))
    if mret is not None and len(mret) == R.shape[0] and np.var(mret) > 0:
        mv = float(np.var(mret, ddof=1))
        betas = np.array([float(np.cov(R[:, i], mret, ddof=1)[0, 1]) / mv for i in range(len(names))])
    dv = np.sqrt(np.clip(np.diag(S), 1e-18, None))
    C = S / np.outer(dv, dv)
    sg = np.sign(w)
    cs = C * np.outer(sg, sg)
    groups = _clusters(cs, names)
    absum = float(np.abs(rc).sum()) or 1.0
    shares = rc / sd if sd > 0 else np.zeros(len(w))
    eff = 1.0 / float(((np.abs(rc) / absum) ** 2).sum()) if absum > 0 else None
    rows = [{"und": names[i], "label": labels.get(names[i], names[i]), "inr": round(float(w[i]), 0), "rc_inr": round(float(rc[i]), 2),
             "share": round(float(shares[i]), 4), "beta": round(float(betas[i]), 3), "vol_d": round(float(dv[i]), 5)}
            for i in range(len(names))]
    cl = []
    for g in groups:
        if len(g) < 2:
            continue
        cl.append({"members": [labels.get(names[i], names[i]) for i in g], "share": round(float(sum(shares[i] for i in g)), 4),
                   "inr": round(float(sum(w[i] for i in g)), 0)})
    cl.sort(key=lambda x: -x["share"])
    return {"sigma": round(sd, 2), "rows": sorted(rows, key=lambda x: -abs(x["share"])), "clusters": cl,
            "eff_bets": round(eff, 2) if eff else None, "beta_inr": round(float(w @ betas), 0), "shrink": round(shrink, 3),
            "n_days": int(R.shape[0])}


def judge(*, book_w: dict[str, float], cand: str, cand_inr: float, structure: str, daily: dict[str, np.ndarray],
          ref: np.ndarray | None, nav: float, labels: dict[str, str] | None = None, n: int = 250) -> dict:
    """Overlap verdict for adding ``cand_inr`` rupees of delta in ``cand`` to the book ``book_w`` (key -> rupees)."""
    if structure in NEUTRAL:
        return {"action": "add", "why": "market-neutral structure: no directional overlap to judge"}
    if structure in OPTIONS:
        return {"action": "n/a", "why": "option structure: delta-adjusted overlap not judged"}
    names = sorted(set(k for k, v in book_w.items() if v) | {cand})
    R, kept, mret = aligned_returns(daily, names, ref, n)
    if cand not in kept:
        return {"action": "n/a", "why": "not enough aligned daily history for this underlying"}
    w0 = np.array([float(book_w.get(k, 0.0)) for k in kept])
    w1 = w0.copy()
    ci = kept.index(cand)
    w1[ci] += cand_inr
    before = book_risk(w0, R, kept, mret, labels) if np.any(w0) else {"sigma": 0.0, "beta_inr": 0.0, "clusters": []}
    after = book_risk(w1, R, kept, mret, labels)
    pnl_book = R @ w0
    rho = None
    if np.std(pnl_book) > 0 and np.std(R[:, ci]) > 0:
        rho = float(np.corrcoef(R[:, ci], pnl_book)[0, 1]) * (1 if cand_inr > 0 else -1)
    label = (labels or {}).get(cand, cand)
    share_after = next((r["share"] for r in after["rows"] if r["und"] == cand), None)
    cluster = next((c for c in after["clusters"] if label in c["members"]), None)
    beta_c = next((r["beta"] for r in after["rows"] if r["und"] == cand), 0.0)
    b0, b1 = float(before.get("beta_inr") or 0.0), float(after["beta_inr"])
    out = {"rho": None if rho is None else round(rho, 3), "sigma_before": before["sigma"], "sigma_after": after["sigma"],
           "d_sigma": round(after["sigma"] - float(before["sigma"]), 2), "beta_before": round(b0, 0), "beta_after": round(b1, 0),
           "share_after": share_after, "cluster": cluster["members"] if cluster else None,
           "cluster_share_after": cluster["share"] if cluster else None, "eff_bets_after": after["eff_bets"]}
    n_after = int(np.count_nonzero(w1))
    out["positions_after"] = n_after
    big = n_after >= MIN_POSITIONS
    if big and rho is not None and rho >= RHO_SAME and cluster and cluster["share"] >= CLUSTER_MAX:
        others = [m for m in cluster["members"] if m != label]
        return {**out, "action": "veto", "why": f"same bet as {', '.join(others[:4])}: that cluster would carry "
                                               f"{100 * cluster['share']:.0f}% of book risk (limit {100 * CLUSTER_MAX:.0f}%)"}
    if abs(b1) >= BETA_MAX * nav and abs(b1) > abs(b0) and beta_c * np.sign(cand_inr) * np.sign(b1) >= 0.6:
        return {**out, "action": "veto", "why": f"net beta would reach Rs {b1:,.0f} ({100 * abs(b1) / nav:.0f}% of NAV, limit "
                                               f"{100 * BETA_MAX:.0f}%): this adds market exposure, not a new idea"}
    if big and share_after is not None and share_after > SHARE_TRIM and out["d_sigma"] > 0:
        scale = SHARE_TARGET / share_after
        return {**out, "action": "trim", "scale": round(scale, 3),
                "why": f"would carry {100 * share_after:.0f}% of book risk; about {100 * scale:.0f}% of the size keeps it near "
                       f"{100 * SHARE_TARGET:.0f}%"}
    if rho is not None and rho <= -0.2:
        return {**out, "action": "add", "why": f"hedges the book (P&L correlation {rho:+.2f})"}
    if not big:
        return {**out, "action": "add", "why": f"book of {n_after} name(s) after the trade: too small to judge risk shares"
                                               + (f" (P&L correlation {rho:+.2f})" if rho is not None else "")}
    if rho is None or rho < 0.2:
        return {**out, "action": "add", "why": "diversifies: low correlation with the book" if rho is not None else "first position"}
    return {**out, "action": "add", "why": f"overlaps moderately (correlation {rho:+.2f}) but within the limits"}
