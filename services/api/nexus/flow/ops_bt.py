"""Signal construction, backtests (portfolio, trade-by-trade, index options) and output nodes.

Charges come from ``nexus.fees_in`` (the Dhan schedule the paper fund uses); slippage is extra. Weights decided at
the close of day t trade at the next open or close: no same-bar fills.
"""
from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .. import fees_in as FEES
from .engine import op, thin
from .ops_ml import auc, row_ic
from .panel import FlowError, Panel, cs_rank

SQ252 = math.sqrt(252)


# ====================================================================== charges
def cost_rates(segment: str) -> tuple[float, float, float, float]:
    """(buy rate, sell rate, flat ₹ per order incl. GST, ₹ per delivery sell) - statutory + exchange + GST."""
    if segment == "none":
        return 0.0, 0.0, 0.0, 0.0
    g = FEES.SEGMENTS[segment]
    common = (g["txn"] + FEES.SEBI + FEES.IPFT) * (1 + FEES.GST)
    buy = g["stt_buy"] + g["stamp_buy"] + common
    sell = g["stt_sell"] + common
    flat = (g["flat"] or 0.0) * (1 + FEES.GST)
    return buy, sell, flat, g["dp_sell"] * (1 + FEES.GST)


# ====================================================================== signals
def _cap(w: np.ndarray, cap: float) -> np.ndarray:
    for _ in range(6):
        tot = w.sum()
        if tot <= 0:
            return w
        w = w / tot
        over = w > cap
        if not over.any():
            return w
        w[over] = cap
        rest = ~over
        if w[rest].sum() > 0:
            w[rest] *= (1 - cap * over.sum()) / w[rest].sum()
    return w / max(w.sum(), 1e-12)


@op("sig.rank")
def sig_rank(ctx, ins, p):
    pan: Panel = ins["in"]
    fld = p["field"] or "score"
    pan.need(fld)
    S = pan.f[fld].astype(np.float64).copy()
    if fld == "score" and "score_live" in pan.f:
        live = pan.f["score_live"]
        S = np.where(np.isfinite(S), S, live)          # include today's live scores so the latest row has weights
    if "tradable" in pan.f:
        S[~np.isfinite(pan.f["tradable"])] = np.nan
    T, N = S.shape
    vol = None
    if p["weighting"] == "invvol":
        pan.need("close")
        c = pd.DataFrame(pan.f["close"].astype(np.float64))
        vol = (np.log(c / c.shift(1))).rolling(20, min_periods=10).std().to_numpy()
    has = np.isfinite(S).sum(1) >= 2
    first = int(np.argmax(has)) if has.any() else T
    W = np.zeros((T, N), np.float32)
    rebal = np.full((T, N), np.nan, np.float32)
    cur = np.zeros(N)
    for t in range(first, T):
        if (t - first) % p["rebalance"] == 0:
            s = S[t]
            ok = np.isfinite(s)
            w = np.zeros(N)
            if ok.sum() >= 2:
                idx = np.nonzero(ok)[0]
                order = idx[np.argsort(-s[idx])]
                m = p["mode"]
                if m == "top":
                    long_ = order[: p["n"]]
                    short_ = []
                elif m == "bottom":
                    long_ = order[::-1][: p["n"]]
                    short_ = []
                elif m == "topq":
                    k = max(1, int(len(order) * p["q"]))
                    long_, short_ = order[:k], []
                elif m == "ls":
                    k = max(1, int(len(order) * p["q"]))
                    long_, short_ = order[:k], order[::-1][:k]
                else:
                    long_, short_ = idx[s[idx] > p["threshold"]], []

                def wts(sel, sign):
                    if not len(sel):
                        return
                    if p["weighting"] == "score":
                        v = s[sel] - (s[sel].min() if sign > 0 else s[sel].max())
                        v = np.abs(v) + 1e-6
                    elif p["weighting"] == "invvol" and vol is not None:
                        v = 1.0 / np.where(np.isfinite(vol[t, sel]) & (vol[t, sel] > 0), vol[t, sel], np.nan)
                        v = np.where(np.isfinite(v), v, np.nanmean(v) if np.isfinite(v).any() else 1.0)
                    else:
                        v = np.ones(len(sel))
                    v = _cap(v.astype(float), max(p["max_weight"], 1.0 / len(sel)))
                    side_gross = p["gross"] / (2 if len(short_) else 1)
                    w[sel] += sign * v * side_gross

                wts(np.asarray(long_), 1)
                wts(np.asarray(short_), -1)
            cur = w
            rebal[t] = 1
        W[t] = cur
    n_pos = (np.abs(W) > 0).sum(1)
    out = pan.with_fields({"weight": W, "rebal": rebal})
    ctx.summary(f"{p['mode']} · avg {n_pos[first:].mean():.0f} positions · rebalance {p['rebalance']}d")
    last = np.nonzero(np.abs(W[-1]) > 0)[0]
    ctx.view("table", f"Latest portfolio ({pan.date_str(T - 1)})", columns=["sym", "weight", fld],
             rows=sorted([[pan.syms[j], float(W[-1, j]), float(S[-1, j]) if np.isfinite(S[-1, j]) else None] for j in last], key=lambda r: -abs(r[1])))
    return {"out": out}


def _cond(pan: Panel, r: dict) -> np.ndarray:
    a = r["a"].strip()
    pan.need(a)
    A = pan.f[a].astype(np.float64)
    b = r["b"].strip()
    try:
        B = float(b)
    except ValueError:
        pan.need(b)
        B = pan.f[b].astype(np.float64)
    o = r["op"]
    with np.errstate(invalid="ignore"):
        if o == "<":
            return A < B
        if o == ">":
            return A > B
        if o == "<=":
            return A <= B
        if o == ">=":
            return A >= B
        if o in ("==", "="):
            return np.isclose(A, B)
        Bs = B if np.isscalar(B) else np.vstack([np.full((1, A.shape[1]), np.nan), B[:-1]])
        As = np.vstack([np.full((1, A.shape[1]), np.nan), A[:-1]])
        if o == "xa":
            return (A > B) & (As <= Bs)
        if o == "xb":
            return (A < B) & (As >= Bs)
    raise FlowError(f"unknown operator {o!r} (use <, >, <=, >=, ==, xa = crosses above, xb = crosses below)")


@op("sig.rules")
def sig_rules(ctx, ins, p):
    pan: Panel = ins["in"]
    if not p["entry"]:
        raise FlowError("add at least one entry rule")
    T, N = pan.T, pan.N
    ent = np.ones((T, N), bool)
    for r in p["entry"]:
        ent &= _cond(pan, r)
    ex = np.zeros((T, N), bool)
    for r in p["exit"]:
        ex |= _cond(pan, r)
    if "tradable" in pan.f:
        ent &= np.isfinite(pan.f["tradable"])
    prio = pan.f[p["entry"][0]["a"].strip()].astype(np.float64)
    asc = p["entry"][0]["op"] in ("<", "<=", "xb")
    side = 1.0 if p["side"] == "long" else -1.0
    W = np.zeros((T, N), np.float32)
    rebal = np.full((T, N), np.nan, np.float32)
    held = np.zeros(N, bool)
    age = np.zeros(N, int)
    slot = 1.0 / p["max_pos"]
    n_trades = 0
    for t in range(T):
        changed = False
        age[held] += 1
        out_ = held & (ex[t] | ((age >= p["max_hold"]) if p["max_hold"] else False))
        if out_.any():
            held[out_] = False
            age[out_] = 0
            changed = True
        free = p["max_pos"] - held.sum()
        cand = np.nonzero(ent[t] & ~held)[0]
        if free > 0 and len(cand):
            pr = prio[t, cand]
            pr = np.where(np.isfinite(pr), pr, np.inf if asc else -np.inf)
            cand = cand[np.argsort(pr if asc else -pr)][:free]
            held[cand] = True
            age[cand] = 0
            n_trades += len(cand)
            changed = True
        W[t] = np.where(held, side * slot, 0)
        if changed:
            rebal[t] = 1
    ctx.summary(f"{n_trades} entries · max {p['max_pos']} positions")
    return {"out": pan.with_fields({"weight": W, "rebal": rebal})}


@op("sig.combine")
def sig_combine(ctx, ins, p):
    a, b = ins["a"], ins["b"]
    a.need("weight")
    b.need("weight")
    if a.T != b.T or a.N != b.N:
        raise FlowError("both inputs must share dates and symbols")
    A, B = a.f["weight"].astype(np.float64), b.f["weight"].astype(np.float64)
    if p["how"] == "avg":
        W = (A + B) / 2
    elif p["how"] == "and":
        W = np.where((np.sign(A) == np.sign(B)) & (A != 0), (A + B) / 2, 0)
    else:
        W = np.where((A != 0) & (B != 0), (A + B) / 2, A + B)
    ra = np.isfinite(a.f.get("rebal", np.full(A.shape, np.nan)))
    rb = np.isfinite(b.f.get("rebal", np.full(A.shape, np.nan)))
    return {"out": a.with_fields({"weight": W, "rebal": np.where(ra | rb, 1, np.nan)})}


# ====================================================================== statistics
def perf_stats(rets: np.ndarray, dates: np.ndarray, bench: np.ndarray | None = None) -> dict:
    r = np.asarray(rets, float)
    r = np.where(np.isfinite(r), r, 0.0)
    n = len(r)
    if n < 2:
        return {}
    eq = np.cumprod(1 + r)
    yrs = max((dates[-1] - dates[0]) / (365.25 * 86400), 1 / 252)
    cagr = eq[-1] ** (1 / yrs) - 1 if eq[-1] > 0 else -1.0
    vol = r.std(ddof=1) * SQ252
    sr_d = r.mean() / r.std(ddof=1) if r.std() > 0 else 0.0
    dn = r[r < 0]
    sortino = r.mean() / dn.std(ddof=1) * SQ252 if len(dn) > 2 and dn.std() > 0 else None
    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1
    mdd = dd.min()
    skew = float(pd.Series(r).skew())
    kurt = float(pd.Series(r).kurt()) + 3
    psr_den = math.sqrt(max(1e-12, 1 - skew * sr_d + (kurt - 1) / 4 * sr_d ** 2))
    psr = 0.5 * (1 + math.erf(sr_d * math.sqrt(n - 1) / psr_den / math.sqrt(2)))
    out = {"total": eq[-1] - 1, "cagr": cagr, "vol": vol, "sharpe": sr_d * SQ252, "sortino": sortino, "max_dd": mdd,
           "calmar": cagr / abs(mdd) if mdd < 0 else None, "hit": float((r > 0).mean()), "psr": psr, "skew": skew, "days": n}
    if bench is not None:
        b = np.where(np.isfinite(bench), bench, 0.0)
        if b.std() > 0:
            beta = float(np.cov(r, b, ddof=1)[0, 1] / b.var(ddof=1))
            res = r - beta * b
            alpha_d = res.mean()
            se = res.std(ddof=1) / math.sqrt(n)
            act = r - b
            out.update({"beta": beta, "alpha": alpha_d * 252, "alpha_t": alpha_d / se if se > 0 else None,
                        "ir": act.mean() / act.std(ddof=1) * SQ252 if act.std() > 0 else None,
                        "bench_cagr": float(np.cumprod(1 + b)[-1] ** (1 / yrs) - 1)})
    return out


def stat_items(s: dict, extra: list | None = None) -> list[dict]:
    it = [{"label": "CAGR", "value": s.get("cagr"), "fmt": "pct"}, {"label": "Sharpe", "value": s.get("sharpe"), "fmt": "f2", "sub": "rf = 0"},
          {"label": "Sortino", "value": s.get("sortino"), "fmt": "f2"}, {"label": "Volatility", "value": s.get("vol"), "fmt": "pct"},
          {"label": "Max drawdown", "value": s.get("max_dd"), "fmt": "pct"}, {"label": "Calmar", "value": s.get("calmar"), "fmt": "f2"},
          {"label": "Total return", "value": s.get("total"), "fmt": "pct"}, {"label": "Daily hit rate", "value": s.get("hit"), "fmt": "pct"},
          {"label": "P(Sharpe > 0)", "value": s.get("psr"), "fmt": "pct", "sub": "probabilistic Sharpe"}]
    if "beta" in s:
        it += [{"label": "Beta vs NIFTY", "value": s["beta"], "fmt": "f2"},
               {"label": "Alpha (annual)", "value": s["alpha"], "fmt": "pct", "sub": f"t = {s['alpha_t']:.2f}" if s.get("alpha_t") is not None else ""},
               {"label": "Information ratio", "value": s.get("ir"), "fmt": "f2"}, {"label": "NIFTY CAGR", "value": s.get("bench_cagr"), "fmt": "pct"}]
    return it + (extra or [])


def monthly_heat(dates: np.ndarray, rets: np.ndarray) -> dict:
    idx = pd.to_datetime(dates, unit="s")
    s = pd.Series(np.where(np.isfinite(rets), rets, 0), index=idx)
    m = (1 + s).resample("ME").prod() - 1
    years = sorted(set(m.index.year))
    vals = [[None] * 13 for _ in years]
    for d, v in m.items():
        vals[years.index(d.year)][d.month - 1] = float(v)
    for i, y in enumerate(years):
        yr = s[s.index.year == y]
        vals[i][12] = float((1 + yr).prod() - 1)
    return {"rows": [str(y) for y in years], "cols": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Year"],
            "values": vals}


# ====================================================================== portfolio backtest
@op("bt.portfolio")
def bt_portfolio(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("weight", "close")
    W = pan.f["weight"].astype(np.float64)
    if not p["allow_short"] and (W < 0).any():
        ctx.log("short weights set to zero (delivery shares cannot be shorted overnight; enable 'allow shorts' for a futures-style test)")
        W = np.clip(W, 0, None)
    T, N = W.shape
    c = pan.f["close"].astype(np.float64)
    o = pan.f["open"].astype(np.float64) if "open" in pan.f else c
    rb = pan.f.get("rebal")
    rebal = np.isfinite(rb).any(1) if rb is not None else np.r_[True, (np.abs(np.diff(W, axis=0)) > 1e-12).any(1)]
    buy_r, sell_r, flat, dp = cost_rates(p["costs"])
    slip = p["slippage_bps"] / 1e4
    nav = float(p["capital"])
    w = np.zeros(N)
    navs = np.full(T, np.nan)
    rets = np.zeros(T)
    turn = np.zeros(T)
    costs = np.zeros(T)
    expo = np.zeros(T)
    started = False
    nxt_open = p["execution"] == "next_open"
    for d in range(1, T):
        nav0 = nav

        def move(ret_vec):
            nonlocal nav, w
            rv = np.where(np.isfinite(ret_vec), ret_vec, 0.0)
            pr = float(np.dot(w, rv))
            nav *= 1 + pr
            if abs(1 + pr) > 1e-12:
                w = w * (1 + rv) / (1 + pr)

        def trade(target):
            nonlocal nav, w
            dv = (target - w) * nav
            buys, sells = dv[dv > 0].sum(), -dv[dv < 0].sum()
            n_ord = int((np.abs(dv) > 1).sum())
            n_sell = int((dv < -1).sum())
            cst = buys * (buy_r + slip) + sells * (sell_r + slip) + n_ord * flat + (n_sell * dp if p["costs"] == "delivery" else 0)
            nav -= cst
            costs[d] += cst
            turn[d] += (buys + sells) / 2 / max(nav, 1)
            w = target.copy()

        with np.errstate(divide="ignore", invalid="ignore"):
            if nxt_open:
                move(o[d] / c[d - 1] - 1)
                if rebal[d - 1]:
                    trade(W[d - 1])
                    started = True
                move(c[d] / o[d] - 1)
            else:
                move(c[d] / c[d - 1] - 1)
                if rebal[d - 1]:
                    trade(W[d - 1])
                    started = True
        if started:
            navs[d] = nav
            rets[d] = nav / nav0 - 1
            expo[d] = np.abs(w).sum()
    live = np.isfinite(navs)
    if not live.any():
        raise FlowError("the strategy never traded (no weights)")
    i0 = int(np.argmax(live))
    dates = pan.dates[i0:]
    r = rets[i0:]
    b = pan.bench.get("NIFTY")
    br = None
    if b is not None:
        bb = b.astype(np.float64)
        br = np.r_[0.0, bb[1:] / bb[:-1] - 1][i0:]
    st = perf_stats(r, dates, br)
    tot_cost = float(costs.sum())
    st.update({"turnover_annual": float(turn[i0:].mean() * 252), "costs": tot_cost, "cost_drag": tot_cost / p["capital"] / max(1e-9, (dates[-1] - dates[0]) / (365.25 * 86400))})
    extra = [{"label": "Turnover (annual, one-way)", "value": st["turnover_annual"], "fmt": "x"},
             {"label": "Charges + slippage", "value": tot_cost, "fmt": "inr", "sub": f"{st['cost_drag']:.2%} of capital a year"},
             {"label": "Avg gross exposure", "value": float(expo[i0:].mean()), "fmt": "x"}, {"label": "Final NAV", "value": nav, "fmt": "inr"}]
    ctx.view("metrics", f"Backtest {pan.date_str(i0)} → {pan.date_str(T - 1)}", items=stat_items(st, extra))
    eq = [[int(t) * 1000, float(v)] for t, v in zip(dates, np.cumprod(1 + r) * p["capital"])]
    series = [{"name": "Strategy", "pts": thin(eq)}]
    if br is not None:
        series.append({"name": "NIFTY 50", "pts": thin([[int(t) * 1000, float(v)] for t, v in zip(dates, np.cumprod(1 + np.nan_to_num(br)) * p["capital"])])})
    ctx.view("line", "Equity (₹, after charges)", series=series, x="time", fmt="inr", area=True)
    eqv = np.cumprod(1 + r)
    dd = eqv / np.maximum.accumulate(eqv) - 1
    ctx.view("line", "Drawdown", series=[{"name": "drawdown", "pts": thin([[int(t) * 1000, float(v)] for t, v in zip(dates, dd)])}], x="time", fmt="pct", area=True, neg=True)
    ctx.view("heat", "Monthly returns", fmt="pct", diverging=True, **monthly_heat(dates, r))
    ctx.view("text", "Honesty notes", text="Survivorship: the universe is today's stock list, so delisted losers are missing and returns are biased up. "
                                            "Compare alpha (not raw return) with NIFTY: a long-only book mostly earns market beta. "
                                            "Charges follow Dhan's schedule; slippage is a flat assumption.")
    sh = st.get("sharpe") or 0
    ctx.summary(f"CAGR {st['cagr']:.1%} · Sharpe {sh:.2f} · MaxDD {st['max_dd']:.1%}")
    return {"report": {"kind": "backtest", "summary": ctx.headline, "metrics": {k: v for k, v in st.items() if isinstance(v, (int, float))},
                       "equity": thin([[x[0], x[1] / p["capital"] * 100] for x in eq], 600)}}


# ====================================================================== trade-by-trade backtest
@op("bt.trades")
def bt_trades(ctx, ins, p):
    pan: Panel = ins["in"]
    pan.need("weight", "close", "high", "low", "open")
    W = pan.f["weight"].astype(np.float64)
    c, h, lo, o = (pan.f[k].astype(np.float64) for k in ("close", "high", "low", "open"))
    T, N = W.shape
    pc = np.vstack([np.full((1, N), np.nan), c[:-1]])
    tr = np.fmax(np.fmax(h - lo, np.abs(h - pc)), np.abs(lo - pc))
    atr = pd.DataFrame(tr).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().to_numpy()
    seg = p["costs"]
    slip = p["slippage_bps"] / 1e4
    cap0 = float(p["capital"])
    cash_pnl = 0.0
    open_: dict[int, dict] = {}
    trades = []
    curve = np.full(T, np.nan)

    def fee(side, qty, px):
        return 0.0 if seg == "none" else FEES.fees(side, qty, px, seg)

    for d in range(1, T):
        # exits on day d (intraday stop/target, then time / signal exit at the open)
        for j in list(open_):
            t = open_[j]
            side = t["side"]
            exit_px = reason = None
            if np.isfinite(o[d, j]) and (W[d - 1, j] == 0 or d - t["d"] >= p["max_hold"]):
                exit_px, reason = o[d, j], ("signal" if W[d - 1, j] == 0 else "time")
            elif np.isfinite(lo[d, j]):
                stop_hit = lo[d, j] <= t["stop"] if side > 0 else h[d, j] >= t["stop"]
                tgt_hit = t["tgt"] is not None and (h[d, j] >= t["tgt"] if side > 0 else lo[d, j] <= t["tgt"])
                if stop_hit:
                    gap = o[d, j] < t["stop"] if side > 0 else o[d, j] > t["stop"]
                    exit_px, reason = (o[d, j] if gap else t["stop"]), "stop"
                elif tgt_hit:
                    exit_px, reason = t["tgt"], "target"
            if exit_px is not None:
                px = exit_px * (1 - slip * side)
                gross = (px - t["px"]) * t["qty"] * side
                fees_ = t["fee_in"] + fee("sell" if side > 0 else "buy", t["qty"], px)
                net = gross - fees_
                cash_pnl += gross - fees_ + t["fee_in"]          # entry fee was already booked
                trades.append([pan.syms[j], pan.date_str(t["d"]), round(t["px"], 2), pan.date_str(d), round(px, 2), reason, int(t["qty"]),
                               round(net, 0), round(net / t["risk"], 2) if t["risk"] > 0 else None, d - t["d"]])
                del open_[j]
        # entries decided at close d-1, filled at the open of d
        if len(open_) < p["max_pos"]:
            new = np.nonzero((W[d - 1] != 0) & ((W[d - 2] == 0) if d >= 2 else True))[0]
            for j in new:
                if len(open_) >= p["max_pos"] or j in open_:
                    continue
                a = atr[d - 1, j]
                if not (np.isfinite(a) and a > 0 and np.isfinite(o[d, j])):
                    continue
                side = 1 if W[d - 1, j] > 0 else -1
                px = o[d, j] * (1 + slip * side)
                stop_d = p["stop_atr"] * a
                eq_now = cap0 + cash_pnl
                qty = math.floor(eq_now * p["risk_pct"] / 100 / stop_d)
                qty = min(qty, math.floor(0.2 * eq_now / px))
                if qty < 1:
                    continue
                f_in = fee("buy" if side > 0 else "sell", qty, px)
                cash_pnl -= f_in
                open_[j] = {"d": d, "px": px, "qty": qty, "side": side, "stop": px - side * stop_d,
                            "tgt": px + side * p["target_atr"] * a if p["target_atr"] > 0 else None, "risk": qty * stop_d, "fee_in": f_in}
        mtm = sum((c[d, j] - t["px"]) * t["qty"] * t["side"] for j, t in open_.items() if np.isfinite(c[d, j]))
        curve[d] = cap0 + cash_pnl + mtm
    if not trades:
        raise FlowError("no completed trades (check the entry rules and the data range)")
    df = pd.DataFrame(trades, columns=["sym", "entry", "entry px", "exit", "exit px", "reason", "qty", "net ₹", "R", "days"])
    wins = df[df["net ₹"] > 0]
    loss = df[df["net ₹"] <= 0]
    pf = wins["net ₹"].sum() / abs(loss["net ₹"].sum()) if len(loss) and loss["net ₹"].sum() != 0 else None
    ok = np.isfinite(curve)
    eqv = curve[ok]
    r = np.r_[0.0, eqv[1:] / eqv[:-1] - 1]
    st = perf_stats(r, pan.dates[ok])
    items = [{"label": "Trades", "value": len(df)}, {"label": "Win rate", "value": float((df["net ₹"] > 0).mean()), "fmt": "pct"},
             {"label": "Avg win", "value": float(wins["net ₹"].mean()) if len(wins) else None, "fmt": "inr"},
             {"label": "Avg loss", "value": float(loss["net ₹"].mean()) if len(loss) else None, "fmt": "inr"},
             {"label": "Payoff ratio", "value": float(wins["net ₹"].mean() / abs(loss["net ₹"].mean())) if len(wins) and len(loss) and loss["net ₹"].mean() else None, "fmt": "f2"},
             {"label": "Expectancy", "value": float(df["R"].mean()), "fmt": "f2", "sub": "R per trade"}, {"label": "Profit factor", "value": pf, "fmt": "f2"},
             {"label": "Net P&L", "value": float(df["net ₹"].sum()), "fmt": "inr"}, {"label": "Max drawdown", "value": st.get("max_dd"), "fmt": "pct"},
             {"label": "CAGR on capital", "value": st.get("cagr"), "fmt": "pct"}, {"label": "Sharpe", "value": st.get("sharpe"), "fmt": "f2"},
             {"label": "Avg holding", "value": float(df["days"].mean()), "fmt": "f1", "sub": "sessions"}]
    ctx.view("metrics", "Trade statistics (after Dhan charges and slippage)", items=items)
    ctx.view("line", "Equity (₹, marked to market)", series=[{"name": "equity", "pts": thin([[int(t) * 1000, float(v)] for t, v in zip(pan.dates[ok], eqv)])}], x="time", fmt="inr", area=True)
    rc = df["reason"].value_counts()
    ctx.view("bar", "Exit reasons", labels=list(rc.index), series=[{"name": "trades", "values": rc.values.tolist()}])
    hist, edges = np.histogram(df["R"].dropna().clip(-5, 10), bins=20)
    ctx.view("bar", "R-multiple distribution", labels=[f"{edges[i]:.1f}" for i in range(len(hist))], series=[{"name": "trades", "values": hist.tolist()}])
    ctx.view("table", "Trades (latest first)", columns=list(df.columns), rows=df.iloc[::-1].head(400).values.tolist(), total=len(df))
    ctx.summary(f"{len(df)} trades · win {(df['net ₹'] > 0).mean():.0%} · {df['R'].mean():+.2f}R")
    return {"report": {"kind": "trades", "summary": ctx.headline, "metrics": {"trades": len(df), "win_rate": float((df['net ₹'] > 0).mean()),
                                                                                "expectancy_r": float(df["R"].mean()), **{k: v for k, v in st.items() if isinstance(v, float)}},
                       "equity": thin([[int(t) * 1000, float(v) / cap0 * 100] for t, v in zip(pan.dates[ok], eqv)], 600)}}


# ====================================================================== options strategy backtest
def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(kind: str, s: float, k: float, t: float, sig: float, r: float = 0.065, q: float = 0.0) -> float:
    if t <= 0 or sig <= 0:
        return max(0.0, s - k) if kind == "C" else max(0.0, k - s)
    st = sig * math.sqrt(t)
    d1 = (math.log(s / k) + (r - q + 0.5 * sig * sig) * t) / st
    d2 = d1 - st
    if kind == "C":
        return s * math.exp(-q * t) * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * math.exp(-q * t) * _ncdf(-d1)


def strategy_legs(name: str, s: float, em: float, otm: float, wing: float, step: float) -> list[tuple[str, float, int]]:
    """(kind C/P/U for underlying, strike, signed quantity per lot)."""
    rnd = lambda x: max(step, round(x / step) * step)  # noqa: E731
    atm = rnd(s)
    up, dn = rnd(s + otm * em), rnd(s - otm * em)
    wu, wd = rnd(s + (otm + wing) * em), rnd(s - (otm + wing) * em)
    if name == "short_straddle":
        return [("C", atm, -1), ("P", atm, -1)]
    if name == "short_strangle":
        return [("C", up, -1), ("P", dn, -1)]
    if name == "iron_condor":
        return [("C", up, -1), ("P", dn, -1), ("C", max(wu, up + step), 1), ("P", min(wd, dn - step), 1)]
    if name == "iron_fly":
        return [("C", atm, -1), ("P", atm, -1), ("C", rnd(s + wing * em), 1), ("P", rnd(s - wing * em), 1)]
    if name == "long_straddle":
        return [("C", atm, 1), ("P", atm, 1)]
    if name == "bull_put":
        return [("P", dn, -1), ("P", min(wd, dn - step), 1)]
    if name == "bear_call":
        return [("C", up, -1), ("C", max(wu, up + step), 1)]
    if name == "covered_call":
        return [("U", 0.0, 1), ("C", up, -1)]
    if name == "protective_put":
        return [("U", 0.0, 1), ("P", dn, 1)]
    raise FlowError(f"unknown strategy {name}")


@op("bt.options")
def bt_options(ctx, ins, p):
    pan: Panel = ins["in"]
    if "NIFTY 50" in pan.syms:
        S = pan.f["close"][:, pan.syms.index("NIFTY 50")].astype(np.float64)
    elif pan.bench.get("NIFTY") is not None:
        S = pan.bench["NIFTY"].astype(np.float64)
    else:
        raise FlowError("needs NIFTY 50 closes (Index prices with NIFTY 50 + INDIA VIX)")
    if "INDIA VIX" in pan.syms:
        V = pan.f["close"][:, pan.syms.index("INDIA VIX")].astype(np.float64)
    elif pan.bench.get("INDIAVIX") is not None:
        V = pan.bench["INDIAVIX"].astype(np.float64)
    else:
        raise FlowError("needs INDIA VIX (add it in Index prices) to price the options")
    T = len(S)
    dates = pan.dates
    lot = p["lot_size"] * p["lots"]
    step = 50.0 if np.nanmedian(S) > 5000 else 10.0
    open_, trades = [], []
    daily = np.zeros(T)
    realized = 0.0
    curve = np.full(T, np.nan)
    last_mtm = 0.0
    for d in range(T):
        s, v = S[d], V[d]
        if not (np.isfinite(s) and np.isfinite(v) and v > 0):
            continue
        sig = v / 100 * p["iv_mult"]
        # mark and exit open positions
        still = []
        for tr in open_:
            t_rem = max(0.0, (tr["exp"] - dates[d]) / (365 * 86400.0))
            val = sum(q * (s if k == "U" else bs(k, s, kk, t_rem, sig)) for k, kk, q in tr["legs"])
            pnl = (val - tr["val0"]) * lot
            reason = None
            if t_rem <= 0:
                reason = "expiry"
            elif tr["credit"] > 0 and p["take_profit"] and pnl >= p["take_profit"] / 100 * tr["credit"] * lot:
                reason = "take profit"
            elif tr["credit"] > 0 and p["stop"] and -pnl >= p["stop"] / 100 * tr["credit"] * lot:
                reason = "stop"
            elif tr["credit"] <= 0 and p["take_profit"] and pnl >= p["take_profit"] / 100 * abs(tr["val0"]) * lot:
                reason = "take profit"
            elif tr["credit"] <= 0 and p["stop"] and -pnl >= min(100.0, p["stop"]) / 100 * abs(tr["val0"]) * lot:
                reason = "stop"
            tr["pnl"] = pnl
            if reason:
                net = pnl - tr["cost"]
                realized += net
                trades.append([pan.date_str(tr["d"]), pan.date_str(d), round(tr["s0"], 1), round(s, 1), reason, round(tr["credit"] * lot, 0), round(net, 0),
                               ", ".join(f"{'+' if q > 0 else '−'}{'IDX' if k == 'U' else f'{kk:.0f}{k}E'}" for k, kk, q in tr["legs"])])
            else:
                still.append(tr)
        open_ = still
        # new entry
        if d % p["every"] == 0 and d < T - 1:
            t0 = p["dte"] / 365.0
            em = s * sig * math.sqrt(t0)
            legs = strategy_legs(p["strategy"], s, em, p["otm"], p["wing"], step)
            val0 = sum(q * (s if k == "U" else bs(k, s, kk, t0, sig)) for k, kk, q in legs)
            n_opt = sum(1 for k, _, _ in legs if k != "U")
            credit = -sum(q * bs(k, s, kk, t0, sig) for k, kk, q in legs if k != "U")
            open_.append({"d": d, "s0": s, "exp": dates[d] + p["dte"] * 86400.0, "legs": legs, "val0": val0, "credit": credit,
                          "cost": p["cost_per_leg"] * n_opt * p["lots"] * 2, "pnl": 0.0})
        mtm = sum(tr["pnl"] for tr in open_)
        curve[d] = realized + mtm
        daily[d] = curve[d] - last_mtm
        last_mtm = curve[d]
    if not trades:
        raise FlowError("no completed option trades in the range")
    df = pd.DataFrame(trades, columns=["entry", "exit", "spot in", "spot out", "reason", "credit ₹", "net ₹", "legs"])
    wins, loss = df[df["net ₹"] > 0], df[df["net ₹"] <= 0]
    ok = np.isfinite(curve)
    cv = curve[ok]
    peak = np.maximum.accumulate(cv)
    mdd = float((cv - peak).min())
    pf = wins["net ₹"].sum() / abs(loss["net ₹"].sum()) if len(loss) and loss["net ₹"].sum() else None
    dd_ = daily[ok]
    sh = float(dd_.mean() / dd_.std() * SQ252) if dd_.std() > 0 else None
    items = [{"label": "Trades", "value": len(df)}, {"label": "Win rate", "value": float((df["net ₹"] > 0).mean()), "fmt": "pct"},
             {"label": "Net P&L", "value": float(df["net ₹"].sum()), "fmt": "inr", "sub": f"{p['lots']} lot(s) × {p['lot_size']}"},
             {"label": "Avg trade", "value": float(df["net ₹"].mean()), "fmt": "inr"}, {"label": "Avg win", "value": float(wins["net ₹"].mean()) if len(wins) else None, "fmt": "inr"},
             {"label": "Avg loss", "value": float(loss["net ₹"].mean()) if len(loss) else None, "fmt": "inr"},
             {"label": "Worst trade", "value": float(df["net ₹"].min()), "fmt": "inr"}, {"label": "Profit factor", "value": pf, "fmt": "f2"},
             {"label": "Max drawdown", "value": mdd, "fmt": "inr"}, {"label": "Sharpe (daily P&L)", "value": sh, "fmt": "f2"}]
    ctx.view("metrics", f"{p['strategy'].replace('_', ' ')} · {p['dte']} DTE · every {p['every']} sessions", items=items)
    ctx.view("line", "Cumulative P&L (₹, marked to model)", series=[{"name": "P&L", "pts": thin([[int(t) * 1000, float(v)] for t, v in zip(dates[ok], cv)])}], x="time", fmt="inr", area=True)
    hist, edges = np.histogram(df["net ₹"], bins=24)
    ctx.view("bar", "Trade P&L distribution (₹)", labels=[f"{edges[i]:,.0f}" for i in range(len(hist))], series=[{"name": "trades", "values": hist.tolist()}])
    ctx.view("table", "Trades (latest first)", columns=list(df.columns), rows=df.iloc[::-1].head(400).values.tolist(), total=len(df))
    ctx.view("text", "Model caveat", text="Prices are Black-Scholes with INDIA VIX as the volatility for every strike: no smile (OTM puts are cheaper "
                                           "here than in reality, flattering short puts), no real bid-ask, lot size fixed. Short-premium curves look "
                                           "smooth until a gap: check the worst trade and drawdown, not the win rate.")
    ctx.summary(f"{len(df)} trades · win {(df['net ₹'] > 0).mean():.0%} · net ₹{df['net ₹'].sum():,.0f}")
    base = 100.0
    eq = [[int(t) * 1000, base + float(v) / max(1.0, lot * float(np.nanmedian(S)) * 0.15) * 100] for t, v in zip(dates[ok], cv)]
    return {"report": {"kind": "options", "summary": ctx.headline, "metrics": {"trades": len(df), "win_rate": float((df['net ₹'] > 0).mean()),
                                                                                "net": float(df["net ₹"].sum()), "max_dd": mdd, "sharpe": sh},
                       "equity": thin(eq, 600)}}


# ====================================================================== compare
@op("eval.compare")
def eval_compare(ctx, ins, p):
    reps = [(k.upper(), ins[k]) for k in ("a", "b", "c", "d") if ins.get(k) is not None]
    keys = []
    for _, r in reps:
        for k in (r.get("metrics") or {}):
            if k not in keys:
                keys.append(k)
    rows = [[k] + [(r.get("metrics") or {}).get(k) for _, r in reps] for k in keys[:40]]
    ctx.view("table", "Metrics", columns=["metric"] + [f"{n}: {r.get('kind', '')}" for n, r in reps], rows=rows)
    series = [{"name": f"{n} · {r.get('summary', '')[:40]}", "pts": r["equity"]} for n, r in reps if r.get("equity")]
    if series:
        ctx.view("line", "Equity (rebased to 100)", series=series, x="time")
    ctx.summary(" vs ".join(n for n, _ in reps))
    return {"report": {"kind": "compare", "summary": ctx.headline, "metrics": {}}}


# ====================================================================== outputs
@op("out.table")
def out_table(ctx, ins, p):
    pan: Panel = ins["in"]
    names = [s.strip() for s in p["fields"].split(",") if s.strip()] or pan.fields[:40]
    pan.need(*names)
    if p["mode"] == "symbol":
        s = p["symbol"].strip().upper()
        if s not in pan.syms:
            raise FlowError(f"{s} is not in the panel")
        j = pan.syms.index(s)
        rows = [[pan.date_str(t)] + [pan.f[k][t, j] for k in names] for t in range(pan.T - 1, max(-1, pan.T - 1 - p["rows"]), -1)]
        ctx.view("table", f"{s} history", columns=["date"] + names, rows=rows, total=pan.T)
        ctx.summary(f"{s} · {len(rows)} rows")
        return {}
    cnt = np.zeros(pan.T)
    for k in names:
        cnt += np.isfinite(pan.f[k]).sum(1)
    t = int(np.nonzero(cnt)[0][-1]) if cnt.any() else pan.T - 1
    rows = [[pan.syms[j], pan.meta.get(pan.syms[j], {}).get("industry", "")] + [pan.f[k][t, j] for k in names] for j in range(pan.N)]
    if p["sort"] and p["sort"] in names:
        ci = 2 + names.index(p["sort"])
        rows.sort(key=lambda r: -(r[ci] if r[ci] is not None and np.isfinite(r[ci]) else -1e18))
    ctx.view("table", f"Cross-section on {pan.date_str(t)}", columns=["sym", "industry"] + names, rows=rows[: p["rows"]], total=pan.N)
    ctx.summary(f"{min(p['rows'], pan.N)} rows on {pan.date_str(t)}")
    return {}


@op("out.chart")
def out_chart(ctx, ins, p):
    pan: Panel = ins["in"]
    names = [s.strip() for s in p["fields"].split(",") if s.strip()] or ["close"]
    pan.need(*names)
    syms = [s.strip().upper() for s in p["symbols"].split(",") if s.strip()]
    series = []
    for k in names:
        a = pan.f[k].astype(np.float64)
        targets = [(s, a[:, pan.syms.index(s)]) for s in syms if s in pan.syms] if syms else [("mean", np.nanmean(np.where(np.isfinite(a), a, np.nan), 1))]
        for s, v in targets:
            if p["normalize"]:
                fv = v[np.isfinite(v)]
                v = v / fv[0] * 100 if len(fv) and fv[0] else v
            series.append({"name": f"{s} {k}", "pts": thin([[int(t) * 1000, float(x)] for t, x in zip(pan.dates, v) if np.isfinite(x)])})
    if not series:
        raise FlowError("nothing to plot (check the symbols)")
    ctx.view("line", ", ".join(names), series=series[:12], x="time")
    ctx.summary(f"{len(series)} series")
    return {}


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", s.strip())[:60] or "untitled"


@op("out.publish")
def out_publish(ctx, ins, p):
    pan: Panel = ins["in"]
    fld = p["field"] or "score_live"
    if fld not in pan.f:
        fld = "score"
    pan.need(fld)
    a = pan.f[fld]
    cnt = np.isfinite(a).sum(1)
    if not cnt.any():
        raise FlowError(f"{fld} has no values (enable 'refit on all labels' in the model)")
    t = int(np.nonzero(cnt)[0][-1])
    row = a[t]
    ok = np.isfinite(row)
    rk = pd.Series(row[ok]).rank(pct=True).to_numpy()
    syms = [pan.syms[j] for j in np.nonzero(ok)[0]]
    metrics = {}
    if "is_test" in pan.f and "label" in pan.f:
        tst = np.isfinite(pan.f["is_test"])
        y, s = pan.f["label"][tst], pan.f["score"][tst]
        if set(np.unique(y[np.isfinite(y)]).tolist()) <= {0.0, 1.0}:
            metrics["oos_auc"] = auc(y, s)
        if "fwd_ret" in pan.f:
            ic = row_ic(np.where(tst, pan.f["score"], np.nan), pan.f["fwd_ret"])
            metrics["oos_ic"] = float(np.nanmean(ic)) if np.isfinite(ic).any() else None
    name = _safe_name(p["name"])
    doc = {"name": name, "created": time.time(), "asof": pan.date_str(t), "field": fld, "horizon": p["horizon"], "model": pan.info.get("_model"),
           "target": pan.info.get("_label"), "metrics": metrics, "paper_only": True,
           "scores": [{"sym": s, "key": pan.meta.get(s, {}).get("key"), "score": float(v), "rank": float(r)} for s, v, r in zip(syms, row[ok], rk)]}
    d = ctx.sources.path("published")
    if d is None:
        raise FlowError("no publish directory configured")
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{name}.tmp"
    tmp.write_text(json.dumps(doc, default=lambda x: None), encoding="utf-8")
    tmp.replace(d / f"{name}.json")
    top = sorted(zip(syms, row[ok], rk), key=lambda z: -z[1])[:20]
    ctx.view("table", f"Published '{name}' · {len(syms)} symbols as of {doc['asof']}", columns=["sym", fld, "rank"], rows=[[s, float(v), float(r)] for s, v, r in top])
    ctx.view("text", "Where it goes", text="Agentic Recommendations lists this as a model vote (research, paper only). It is never sent to a broker.")
    ctx.summary(f"published {name} · {len(syms)} symbols")
    return {}


@op("out.csv")
def out_csv(ctx, ins, p):
    d = ctx.sources.path("exports")
    if d is None:
        raise FlowError("no export directory configured")
    d.mkdir(parents=True, exist_ok=True)
    name = _safe_name(p["name"])
    if ins.get("table") is not None:
        df = ins["table"]
    elif ins.get("in") is not None:
        pan: Panel = ins["in"]
        rows = np.arange(max(0, pan.T - p["last_n"]), pan.T)
        m = np.zeros((pan.T, pan.N), bool)
        m[rows] = True
        df = pan.long(pan.fields, m)
    else:
        raise FlowError("connect a panel or a table")
    path = d / f"{name}.csv"
    df.to_csv(path, index=False)
    ctx.view("text", "Exported", text=f"{len(df):,} rows → {path}")
    ctx.summary(f"{len(df):,} rows → {path.name}")
    return {}


@op("out.text_table")
def out_text_table(ctx, ins, p):
    df: pd.DataFrame = ins["in"]
    if p["sort"] and p["sort"] in df:
        df = df.sort_values(p["sort"], ascending=False)
    cols = [c for c in df.columns if not str(c).startswith("emb_")][:30]
    ctx.view("table", "Table", columns=[str(c) for c in cols], rows=df[cols].head(p["rows"]).fillna("").values.tolist(), total=len(df))
    ctx.summary(f"{len(df)} rows")
    return {}


__all__ = ["bs", "cost_rates", "perf_stats", "strategy_legs", "cs_rank", "Path", "datetime", "timezone"]
