// Agentic recommendations: seven analysis agents (market strategist, equity analyst, futures desk, options strategist,
// index analyst, news analyst, risk manager) and a CIO read the live board, option chains, news and stored history every
// minute in market hours. Every idea carries its sizing, stop/target and a calibrated probability with a 95% interval.
// RESEARCH / PAPER ONLY: nothing on this page or its API can place an order.
import { useEffect, useMemo, useState } from "react";
import { LineChart, usePoll, dm, hm } from "../deriv";
import { go, openChart } from "../ui";
import { stocks } from "../util";
import "./recs.css";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = any;
const API = "/api/v1/recs";
const TABS: [string, string][] = [
  ["overview", "Overview"], ["stocks", "Stocks"], ["futures", "Futures"], ["options", "Options"], ["indices", "Indices & market"],
  ["news", "News"], ["risk", "Risk"], ["track", "Track record"], ["method", "Method & settings"],
];

const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const inr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `₹${inrFmt.format(v)}`);
const sinr = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}₹${inrFmt.format(Math.abs(v))}`);
const lakh = (v: number | null | undefined) => (v == null ? "—" : v >= 1e7 ? `₹${(v / 1e7).toFixed(2)} Cr` : `₹${(v / 1e5).toFixed(2)} L`);
const pc = (v: number | null | undefined, d = 1) => (v == null || !isFinite(v) ? "—" : `${(100 * v).toFixed(d)}%`);
const f = (v: number | null | undefined, d = 2) => (v == null || !isFinite(v) ? "—" : v.toFixed(d));
const sf = (v: number | null | undefined, d = 2) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);
const sg = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "up" : v < 0 ? "dn" : "");
const pxf = (v: number | null | undefined) => (v == null || !isFinite(v) ? "—" : v >= 1000 ? inrFmt.format(Math.round(v * 10) / 10) : v.toFixed(2));
const when = (s: number | null | undefined) => (s ? `${dm(s * 1000)} ${hm(s * 1000)}` : "—");

function useR<T = Any>(path: string | null, ms: number) {
  const [n, setN] = useState(0);
  useEffect(() => {
    const h = () => setN((x) => x + 1);
    window.addEventListener("recs-refresh", h);
    return () => window.removeEventListener("recs-refresh", h);
  }, []);
  return usePoll<T>(path ? `${API}/${path}${path.includes("?") ? "&" : "?"}n=${n}` : null, ms);
}

async function post(path: string, body: Any = {}): Promise<Any> {
  const r = await fetch(`${API}/${path}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Nexus-Client": "web" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => null);
  window.setTimeout(() => window.dispatchEvent(new Event("recs-refresh")), 400);
  return r.ok ? j : { error: j?.detail ? JSON.stringify(j.detail) : `HTTP ${r.status}` };
}

function chartSym(sym: string) {
  const r = stocks().find((x) => x.sym === sym);
  if (r) openChart(r.key);
}

// ====================================================================== page
export default function Recs({ tab }: { tab: string }) {
  const { data: st, err } = useR(`state`, 15000);
  const t = TABS.some(([id]) => id === tab) ? tab : "overview";
  const [busy, setBusy] = useState(false);
  return (
    <div className="recs">
      <div className="h1">
        <h1>🎯 Agentic Recommendations</h1>
        <span className="tag dn" title="Research and paper-trading output. No order can be placed from here.">RESEARCH · NOT ADVICE</span>
        <span className="sub">
          {st ? <>
            {st.state === "ready" ? <>updated {when(st.cycle?.last)} · {st.live ? <b className="up">live market</b> : <b className="warnc">market closed: last prices</b>}
              {" · "}{st.compute_s ?? "—"} s compute</> : st.state}
            {st.cycle?.next ? ` · next ${hm(st.cycle.next * 1000)}` : ""}
          </> : err ? `gateway: ${err}` : "connecting…"}
        </span>
        <span style={{ flex: 1 }} />
        <button className="chip" disabled={busy} onClick={async () => { setBusy(true); await post("refresh"); window.setTimeout(() => setBusy(false), 4000); }}>
          {busy || st?.busy ? "⟳ thinking…" : "⟳ Re-run agents"}</button>
      </div>
      <div className="seg" style={{ marginBottom: 12 }}>
        {TABS.map(([id, l]) => <button key={id} className={t === id ? "on" : ""} onClick={() => go(`#/recs/${id}`)}>{l}</button>)}
      </div>
      {!st ? <div className="empty">Loading the desk…</div>
        : st.state !== "ready" || !st.cio ? <Starting st={st} />
          : <>
            {t === "overview" && <Overview st={st} />}
            {t === "stocks" && <StocksTab st={st} />}
            {t === "futures" && <FuturesTab st={st} />}
            {t === "options" && <OptionsTab st={st} />}
            {t === "indices" && <IndicesTab st={st} />}
            {t === "news" && <NewsTab st={st} />}
            {t === "risk" && <RiskTab st={st} />}
            {t === "track" && <TrackTab />}
            {t === "method" && <MethodTab st={st} />}
          </>}
      <p className="note rc-disc">{st?.disclaimer ?? "Research and paper-trading output only. Not investment advice."}</p>
    </div>
  );
}

function Starting({ st }: { st: Any }) {
  return (
    <div className="card rc-start">
      <div className="rc-spinner" />
      <div>
        <h3>The agents are warming up <small>{st.state}</small></h3>
        <p className="note">The desk waits for the live board, loads ~4 years of daily history for ~930 stocks, calibrates its rules on that history
          (a few seconds), then refreshes every minute during market hours and every 15 minutes otherwise.</p>
        {st.errors?.length > 0 && <p className="note dn">Last error: {st.errors.at(-1).where}: {st.errors.at(-1).error}</p>}
      </div>
    </div>
  );
}

// ====================================================================== small visual pieces
function Stat({ label, value, sub, cls }: { label: string; value: React.ReactNode; sub?: React.ReactNode; cls?: string }) {
  return <div className="stat"><span>{label}</span><b className={cls}>{value}</b>{sub != null && <small className="muted">{sub}</small>}</div>;
}

/** Probability bar: fill = estimate, band = 95% interval, tick = no-edge baseline. */
function Prob({ p, lo, hi, base, label }: { p: number | null | undefined; lo?: number | null; hi?: number | null; base?: number | null; label?: string }) {
  if (p == null) return <span className="muted">—</span>;
  const good = base != null ? p > base : p >= 0.5;
  return (
    <div className="rc-prob" title={`${label ?? "estimate"} ${pc(p)}${lo != null ? ` (95% CI ${pc(lo)}–${pc(hi)})` : ""}${base != null ? ` vs ${pc(base)} baseline` : ""}`}>
      <div className="bar">
        <i className={`fill ${good ? "g" : "b"}`} style={{ width: `${100 * p}%` }} />
        {lo != null && hi != null && <i className="ci" style={{ left: `${100 * lo}%`, width: `${Math.max(0.6, 100 * (hi - lo))}%` }} />}
        {base != null && <i className="base" style={{ left: `${100 * base}%` }} />}
      </div>
      <b>{pc(p, 1)}</b>
    </div>
  );
}

function SideTag({ side }: { side: string }) {
  const up = /BUY|LONG|bull/i.test(side), dn = /SELL|SHORT|bear/i.test(side);
  return <span className={`tag ${up ? "up" : dn ? "dn" : ""}`}>{side.replace("_", " ").toUpperCase()}</span>;
}

function Why({ items, n = 6 }: { items: string[] | undefined; n?: number }) {
  if (!items?.length) return null;
  return <ul className="rc-why">{items.slice(0, n).map((w, i) => <li key={i}>{w}</li>)}</ul>;
}

function Gauge({ score, stance }: { score: number; stance: string }) {
  const v = Math.max(-3, Math.min(3, score));
  const a = Math.PI * (1 - (v + 3) / 6);
  const x = 60 + 46 * Math.cos(a), y = 62 - 46 * Math.sin(a);
  const col = stance === "risk-on" ? "var(--up)" : stance === "risk-off" ? "var(--dn)" : "var(--warn)";
  return (
    <svg viewBox="0 0 120 72" className="rc-gauge">
      <defs><linearGradient id="rcg" x1="0" x2="1"><stop offset="0" stopColor="#f43f5e" /><stop offset="0.5" stopColor="#f59e0b" /><stop offset="1" stopColor="#22c55e" /></linearGradient></defs>
      <path d="M14 62 A46 46 0 0 1 106 62" fill="none" stroke="url(#rcg)" strokeWidth="9" strokeLinecap="round" opacity="0.9" />
      <line x1="60" y1="62" x2={x} y2={y} stroke={col} strokeWidth="3" strokeLinecap="round" />
      <circle cx="60" cy="62" r="5" fill={col} />
    </svg>
  );
}

function Payoff({ pts, spot, be, h = 120 }: { pts: [number, number][]; spot: number; be?: number[]; h?: number }) {
  if (!pts?.length) return null;
  const W = 300, L = 4, R = 4, T = 6, B = 14;
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs);
  let y0 = Math.min(0, ...ys), y1 = Math.max(0, ...ys);
  if (y1 === y0) { y1 += 1; y0 -= 1; }
  const X = (v: number) => L + ((v - x0) / (x1 - x0)) * (W - L - R);
  const Y = (v: number) => T + (1 - (v - y0) / (y1 - y0)) * (h - T - B);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  const area = `${d}L${X(x1)},${Y(0)}L${X(x0)},${Y(0)}Z`;
  return (
    <svg viewBox={`0 0 ${W} ${h}`} className="rc-payoff" preserveAspectRatio="none">
      <clipPath id={`pa${Math.round(spot)}a`}><rect x="0" y="0" width={W} height={Y(0)} /></clipPath>
      <clipPath id={`pa${Math.round(spot)}b`}><rect x="0" y={Y(0)} width={W} height={h} /></clipPath>
      <path d={area} fill="rgba(34,197,94,0.22)" clipPath={`url(#pa${Math.round(spot)}a)`} />
      <path d={area} fill="rgba(244,63,94,0.2)" clipPath={`url(#pa${Math.round(spot)}b)`} />
      <line x1={L} x2={W - R} y1={Y(0)} y2={Y(0)} stroke="var(--line2)" />
      <path d={d} fill="none" stroke="#e2e8f0" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      <line x1={X(spot)} x2={X(spot)} y1={T} y2={h - B} stroke="#60a5fa" strokeDasharray="3 3" />
      {(be ?? []).filter((b) => b > x0 && b < x1).map((b) => <line key={b} x1={X(b)} x2={X(b)} y1={Y(0) - 4} y2={Y(0) + 4} stroke="#f59e0b" strokeWidth="2" />)}
      <text x={L} y={h - 3} className="ax">{pxf(x0)}</text>
      <text x={W - R} y={h - 3} className="ax" textAnchor="end">{pxf(x1)}</text>
      <text x={X(spot)} y={h - 3} className="ax" textAnchor="middle">spot</text>
    </svg>
  );
}

function Freshness({ st }: { st: Any }) {
  const d = st.data ?? {};
  const h = d.history ?? {};
  return (
    <div className="rc-fresh">
      <span>Board <b className={st.live ? "up" : "warnc"}>{st.live ? "live" : st.board_state ?? "—"}</b> · {d.stocks_live ?? 0} stocks priced</span>
      <span>History to <b>{h.asof ?? "—"}</b> · {h.symbols ?? 0} symbols{h.dropped_bad_data?.length ? ` (${h.dropped_bad_data.length} dropped: bad data)` : ""}</span>
      <span>Option chains <b>{d.chains ?? 0}</b>{d.chain_age_median_s != null ? ` · median age ${Math.round(d.chain_age_median_s / 60)} min` : ""}</span>
      <span>News 72 h <b>{d.news_72h ?? 0}</b></span>
      <span>Model signals <b>{d.model_sources ?? 0}</b> source(s)</span>
      {st.failed?.length > 0 && <span className="dn">agent errors: {st.failed.join(", ")}</span>}
      {!d.stocks_live && <span className="warnc">no live prices yet: entries use the last stored close ({h.asof ?? "—"}) until the board is seeded</span>}
    </div>
  );
}

// ====================================================================== overview
function Overview({ st }: { st: Any }) {
  const m = st.market, c = st.cio;
  const alloc = Object.entries(c.allocation ?? {}) as [string, number][];
  const colors: Record<string, string> = { stocks: "#60a5fa", futures: "#a78bfa", options: "#f59e0b", cash: "#475569" };
  return (
    <>
      <Freshness st={st} />
      <div className="rc-hero">
        <div className={`rc-stance ${m.stance}`}>
          <Gauge score={m.score} stance={m.stance} />
          <div>
            <small>CIO market stance</small>
            <h2>{m.stance.toUpperCase()}</h2>
            <span className="muted">score {sf(m.score, 1)} · exposure ≤ {m.exposure_pct}% · hedge {Math.round(100 * m.hedge_ratio)}%</span>
          </div>
        </div>
        <div className="rc-summary">
          <p className="strong">{c.summary}</p>
          {c.edge_note && <p className="note">{c.edge_note}</p>}
          <div className="rc-alloc">{alloc.map(([k, v]) => <i key={k} style={{ width: `${v}%`, background: colors[k] ?? "#64748b" }} title={`${k} ${v}%`}>{v >= 10 ? `${k} ${v}%` : ""}</i>)}</div>
        </div>
        <div className="rc-mk">
          <div className="kv"><span>NIFTY</span><b>{pxf(m.trend?.last)} <span className={sg(m.trend?.r20)}>{m.trend?.r20 != null ? `${sf(100 * m.trend.r20, 1)}% 1m` : ""}</span></b></div>
          <div className="kv"><span>Breadth</span><b><span className="up">{m.breadth?.adv}↑</span> <span className="dn">{m.breadth?.dec}↓</span> · {pc(m.breadth?.above200, 0)} &gt; 200d</b></div>
          <div className="kv"><span>India VIX</span><b>{f(m.vix, 2)}{m.vix_pct != null ? ` · ${Math.round(100 * m.vix_pct)}th pct` : ""}</b></div>
          {m.bands?.day_1s && <div className="kv"><span>NIFTY 1-day 1σ</span><b>{m.bands.day_1s[0].toLocaleString("en-IN")} – {m.bands.day_1s[1].toLocaleString("en-IN")}</b></div>}
          {m.bands?.expiry_em && <div className="kv"><span>Expiry range ({m.bands.expiry})</span><b>{m.bands.expiry_em[0].toLocaleString("en-IN")} – {m.bands.expiry_em[1].toLocaleString("en-IN")}</b></div>}
        </div>
      </div>

      <div className="rc-room">
        {c.room.map((a: Any) => (
          <div key={a.agent} className="rc-agent">
            <div className="hd"><span className="ic">{a.icon}</span><div><small>{a.agent}</small><b>{a.title}</b></div></div>
            <p>{a.text}</p>
            <div className="conf"><i style={{ width: `${100 * a.conf}%` }} /></div>
          </div>
        ))}
      </div>

      <div className="card" style={{ marginTop: 10 }}>
        <h3>CIO's top ideas now <small>best stocks, futures and options by expected result per unit of risk (each class ranked on its own) · only positive-expectancy ideas that fit your sizing</small></h3>
        {!c.top.length ? <div className="empty">No idea passes the filters right now. Waiting is a position too.</div> : (
          <div className="rc-top">
            {c.top.map((x: Any, i: number) => (
              <div key={i} className={`rc-idea k-${x.kind}`} onClick={() => go(`#/recs/${x.kind === "stock" ? "stocks" : x.kind === "future" ? "futures" : "options"}`)}>
                <div className="hd"><span className="rank">{i + 1}</span><b>{x.label}</b><span className="tag">{x.kind}</span></div>
                <Prob p={x.p} base={x.p_base} label="P(success)" />
                <div className="row" title={x.basis}><span>exp. result</span><b className={sg(x.exp_r)}>{sf(x.exp_r, 3)} R</b></div>
                <div className="muted dt">{x.detail}</div>
                {x.basis && <div className="muted dt basis">basis: {x.basis}</div>}
                <Why items={x.why} n={2} />
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", marginTop: 10 }}>
        <div className="card">
          <h3>Why the strategist says {m.stance} <small>{m.regime_label ?? ""}</small></h3>
          <Why items={m.why} n={10} />
        </div>
        <div className="card">
          <h3>Sector rotation <small>20-session return · % above 50-day average</small></h3>
          <SectorBars rows={m.sectors ?? []} />
        </div>
      </div>
    </>
  );
}

function SectorBars({ rows }: { rows: Any[] }) {
  if (!rows.length) return <div className="empty">No sector data.</div>;
  const mx = Math.max(1, ...rows.map((r) => Math.abs(r.r20 ?? 0)));
  return (
    <div className="rc-sect">
      {rows.slice(0, 16).map((r) => (
        <div key={r.industry} className="r">
          <span className="n" title={r.industry}>{r.industry}</span>
          <div className="b"><i className={r.r20 >= 0 ? "u" : "d"} style={{ width: `${(50 * Math.abs(r.r20 ?? 0)) / mx}%`, [r.r20 >= 0 ? "left" : "right"]: "50%" } as React.CSSProperties} /></div>
          <b className={sg(r.r20)}>{sf(r.r20, 1)}%</b>
          <small className="muted">{r.above50 ?? "—"}%</small>
        </div>
      ))}
    </div>
  );
}

// ====================================================================== stocks
function StockIdea({ x }: { x: Any }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={`rc-sidea ${x.side === "BUY" ? "b" : "s"}`}>
      <div className="hd">
        <SideTag side={x.side} />
        <b className="sym" onClick={() => chartSym(x.sym)} title="Open chart">{x.sym}</b>
        <small className="muted ell">{x.name} · {x.industry}</small>
        <span style={{ flex: 1 }} />
        <span className="num">{pxf(x.last)} <span className={sg(x.chg)}>{sf(x.chg)}%</span></span>
      </div>
      <div className="lv">
        <div><small>Entry</small><b>{pxf(x.entry)}</b></div>
        <div><small>Stop</small><b className="dn">{pxf(x.stop)}</b></div>
        <div><small>Target</small><b className="up">{pxf(x.target)}</b></div>
        <div><small>Qty</small><b>{x.qty.toLocaleString("en-IN")}</b></div>
        <div><small>Risk</small><b>{inr(x.risk_inr)}</b></div>
        <div><small>Value</small><b>{lakh(x.notional)}</b></div>
      </div>
      <div className="pr">
        <span className="muted">P(success)</span><Prob p={x.p_success} lo={x.p_lo} hi={x.p_hi} base={x.p_base} />
        <span className="muted">exp.</span><b className={sg(x.exp_r)}>{sf(x.exp_r, 3)} R</b>
        <span className="muted">≈</span><b className={sg(x.exp_inr)}>{sinr(x.exp_inr)}</b>
      </div>
      <button className="chip rc-more" onClick={() => setOpen(!open)}>{open ? "less" : "why & odds"}</button>
      {open && <>
        <Why items={x.why} n={8} />
        <div className="kvs">
          <span>Target before stop</span><b>{pc(x.p_target)} (all stocks {pc(x.p_target_base)})</b>
          <span>Stop hit first</span><b>{pc(x.p_stop)}</b>
          <span>Random walk, no time limit</span><b>{pc(x.p_randomwalk)}</b>
          <span>Score decile</span><b>{x.decile ?? "—"} / 10 · {x.n_hist?.toLocaleString("en-IN")} past cases</b>
          <span>Horizon</span><b>{x.horizon} sessions · R:R {f(x.rr, 1)}</b>
          <span>ATR</span><b>{f(x.atr_pct, 2)}% · beta {f(x.beta, 2)}</b>
        </div>
      </>}
    </div>
  );
}

function StocksTab({ st }: { st: Any }) {
  const e = st.stocks;
  const [q, setQ] = useState("");
  const [fno, setFno] = useState(false);
  const [sort, setSort] = useState<[string, number]>(["score", -1]);
  const rows = useMemo(() => {
    const n = q.trim().toUpperCase();
    const r = (e.table ?? []).filter((x: Any) => (!fno || x.fno) && (!n || x.sym.includes(n) || (x.name ?? "").toUpperCase().includes(n) || (x.industry ?? "").toUpperCase().includes(n)));
    const [k, d] = sort;
    return [...r].sort((a: Any, b: Any) => d * ((a[k] ?? -1e9) > (b[k] ?? -1e9) ? 1 : (a[k] ?? -1e9) < (b[k] ?? -1e9) ? -1 : 0));
  }, [e.table, q, fno, sort]);
  const H = ({ k, children }: { k: string; children: React.ReactNode }) => (
    <th className="r sortable" onClick={() => setSort([k, sort[0] === k ? -sort[1] : -1])}>{children}{sort[0] === k ? (sort[1] < 0 ? " ▼" : " ▲") : ""}</th>);
  return (
    <>
      <p className="note">{e.note} Risk per idea {f(e.risk_pct_used, 2)}% of capital. Universe after liquidity filters: {e.universe} stocks.</p>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)" }}>
        <div className="card">
          <h3>🟢 Buy ideas <small>{e.buy.length} · strongest composite score in an uptrend</small></h3>
          {e.buy.length ? e.buy.slice(0, 14).map((x: Any) => <StockIdea key={x.sym} x={x} />) : <div className="empty">No stock passes the uptrend + score filter.</div>}
        </div>
        <div className="card">
          <h3>🔴 Sell / avoid <small>{e.sell.length} · weakest score in a downtrend: exit longs, short via futures</small></h3>
          {e.sell.length ? e.sell.slice(0, 14).map((x: Any) => <StockIdea key={x.sym} x={x} />) : <div className="empty">No stock passes the downtrend + score filter.</div>}
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Full ranking <small>{rows.length} stocks · composite = daily factors + news + model signals + today's tape</small>
          <span className="chips">
            <input className="finput" style={{ width: 220 }} placeholder="Filter symbol, name, sector" value={q} onChange={(ev) => setQ(ev.target.value)} />
            <button className={`chip ${fno ? "on" : ""}`} onClick={() => setFno(!fno)}>F&O only</button>
          </span>
        </h3>
        <div style={{ maxHeight: 560, overflow: "auto" }}>
          <table className="mt rc-table">
            <thead><tr><th>#</th><th>Stock</th><th>Sector</th><H k="last">Last</H><H k="chg">Chg %</H><H k="score">Score</H><H k="decile">Decile</H>
              <H k="mom_12_1">12-1m %</H><H k="mom_3m">3m %</H><H k="trend">vs 200d %</H><H k="hi52">from 52w hi %</H><H k="rvol">RVol</H><H k="news">News</H><H k="model">Model</H></tr></thead>
            <tbody>{rows.slice(0, 400).map((x: Any, i: number) => (
              <tr key={x.sym} onClick={() => chartSym(x.sym)}>
                <td className="muted">{i + 1}</td><td><b>{x.sym}</b>{x.fno && <span className="tag" style={{ marginLeft: 4 }}>F&O</span>}</td>
                <td className="muted ell" style={{ maxWidth: 160 }}>{x.industry}</td>
                <td className="r num">{pxf(x.last)}</td><td className={`r num ${sg(x.chg)}`}>{sf(x.chg)}</td>
                <td className={`r num ${sg(x.score)}`}><b>{sf(x.score, 2)}</b></td><td className="r"><DecileDot d={x.decile} /></td>
                <td className={`r num ${sg(x.mom_12_1)}`}>{sf(x.mom_12_1, 1)}</td><td className={`r num ${sg(x.mom_3m)}`}>{sf(x.mom_3m, 1)}</td>
                <td className={`r num ${sg(x.trend)}`}>{sf(x.trend, 1)}</td><td className="r num">{sf(x.hi52, 1)}</td>
                <td className="r num">{f(x.rvol, 1)}</td><td className={`r num ${sg(x.news)}`}>{x.news ? sf(x.news, 2) : "·"}</td><td className={`r num ${sg(x.model)}`}>{x.model ? sf(x.model, 2) : "·"}</td>
              </tr>))}</tbody>
          </table>
        </div>
      </div>
    </>
  );
}

function DecileDot({ d }: { d: number | null }) {
  if (d == null) return <span className="muted">—</span>;
  const hue = Math.round(((d - 1) / 9) * 130);
  return <span className="rc-dec" style={{ background: `hsla(${hue}, 70%, 45%, 0.25)`, color: `hsl(${hue}, 75%, 62%)` }}>{d}</span>;
}

// ====================================================================== futures
function FuturesTab({ st }: { st: Any }) {
  const fu = st.futures;
  return (
    <>
      <p className="note">{fu.note}</p>
      <div className="card">
        <h3>Stock futures setups <small>score + trend, confirmed by open-interest buildup · sized to your risk per idea</small></h3>
        {!fu.stocks.length ? <div className="empty">No stock-futures setup right now.</div> : (
          <div style={{ overflowX: "auto" }}>
            <table className="mt rc-table">
              <thead><tr><th>Side</th><th>Future</th><th>Expiry</th><th className="r">Last</th><th className="r">Stop</th><th className="r">Target</th>
                <th className="r">Lots</th><th className="r">Margin</th><th className="r">Risk / lot</th><th>OI</th><th className="r">Basis %</th><th style={{ minWidth: 150 }}>P(success)</th><th className="r">Exp. R</th><th>Why</th></tr></thead>
              <tbody>{fu.stocks.map((x: Any) => (
                <tr key={x.und}>
                  <td><SideTag side={x.side} /></td><td><b className="sym" onClick={() => go(`#/future/${x.und}`)}>{x.und}</b> <small className="muted">lot {x.lot}</small></td>
                  <td className="muted">{x.exp}</td><td className="r num">{pxf(x.last)}</td><td className="r num dn">{pxf(x.stop)}</td><td className="r num up">{pxf(x.target)}</td>
                  <td className="r num">{x.lots ? <b>{x.lots}</b> : <span className="warnc" title={`needs ${inr(x.min_capital)} of capital at your risk setting`}>0 ⚠</span>}</td>
                  <td className="r num">{x.lots ? inr(x.margin) : inr(x.margin_per_lot) + "/lot"}</td><td className="r num">{inr(x.risk_per_lot)}</td>
                  <td>{x.buildup ?? "—"}</td><td className="r num">{sf(x.basis_pct)}</td>
                  <td><Prob p={x.p_success} lo={x.p_lo} hi={x.p_hi} base={x.p_base} /></td><td className={`r num ${sg(x.exp_r)}`}>{sf(x.exp_r, 3)}</td>
                  <td className="rc-whycell" title={x.why.join("\n")}>{x.why.slice(0, 2).join("; ")}</td>
                </tr>))}</tbody>
            </table>
          </div>
        )}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Index futures <small>direction only when the market stance and the index trend agree</small></h3>
        <div className="rc-ix">
          {fu.indices.map((x: Any) => (
            <div key={x.und} className="rc-ixf">
              <div className="hd"><b>{x.und}</b><SideTag side={x.side} /><small className="muted">{x.exp}</small></div>
              <div className="num">{pxf(x.last)} <span className={sg(x.chg)}>{sf(x.chg)}%</span> · basis {sf(x.basis_pct)}% · {x.buildup ?? "—"}</div>
              {x.lots != null && <div className="kvs"><span>Stop / target</span><b>{pxf(x.stop)} / {pxf(x.target)}</b><span>Lots · margin</span><b>{x.lots} · {inr(x.margin)}</b>
                <span>P(target first), random walk</span><b>{pc(x.p_randomwalk)}</b></div>}
              <Why items={x.why} n={3} />
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

// ====================================================================== options
function OptionsTab({ st }: { st: Any }) {
  const o = st.options;
  const [only, setOnly] = useState(true);
  const ideas = (o.ideas ?? []).filter((x: Any) => !only || x.positive_ev);
  return (
    <>
      <p className="note">{o.note}</p>
      <div className="card">
        <h3>Volatility regime by underlying <small>ATM implied vol vs GARCH forecast (indices) or 20-day realised · IV rich → sell premium, cheap → buy it</small></h3>
        <div style={{ overflowX: "auto" }}>
          <table className="mt rc-table">
            <thead><tr><th>Underlying</th><th>Expiry</th><th className="r">DTE</th><th className="r">Spot</th><th className="r">ATM IV</th><th className="r">RV 20d</th><th className="r">GARCH</th>
              <th className="r">IV / RV</th><th>Regime</th><th>View</th><th className="r">PCR</th><th className="r">Max pain</th><th className="r">Exp. move ±</th><th className="r">Support / resist.</th><th className="r">Age</th></tr></thead>
            <tbody>{o.iv.map((x: Any) => (
              <tr key={x.und} onClick={() => go(`#/options/${x.und}`)}>
                <td><b>{x.und}</b></td><td className="muted">{x.exp}</td><td className="r num">{f(x.dte, 1)}</td><td className="r num">{pxf(x.spot)}</td>
                <td className="r num"><b>{f(x.atm_iv, 1)}</b></td><td className="r num">{f(x.rv20, 1)}</td><td className="r num">{f(x.garch, 1)}</td>
                <td className="r num">{f(x.iv_rv, 2)}</td><td><span className={`tag ${x.regime === "rich" ? "dn" : x.regime === "cheap" ? "up" : ""}`}>{x.regime}</span></td>
                <td><SideTag side={x.view} /></td><td className="r num">{f(x.pcr, 2)}</td><td className="r num">{pxf(x.max_pain)}</td><td className="r num">{pxf(x.em)}</td>
                <td className="r num">{pxf(x.sup)} / {pxf(x.res)}</td><td className="r num muted">{x.age != null ? `${Math.round(x.age / 60)}m` : "—"}</td>
              </tr>))}</tbody>
          </table>
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Strategy ideas <small>structures picked on the live chain for each IV regime × view · POP risk-neutral vs historical</small>
          <button className={`chip ${only ? "on" : ""}`} onClick={() => setOnly(!only)}>{only ? "positive expected value only" : "showing all"}</button></h3>
        {!ideas.length ? <div className="empty">No structure has a positive expected value on the underlying's own history right now.</div> : (
          <div className="rc-opts">
            {ideas.map((x: Any, i: number) => (
              <div key={i} className="rc-opt">
                <div className="hd"><b>{x.und}</b><span className="strong">{x.label}</span><span className="tag">{x.exp} · {f(x.dte, 1)}d</span>
                  {x.expiry_day && <span className="tag dn">expiry day</span>}{x.unbounded && <span className="tag dn">unlimited risk</span>}</div>
                <Payoff pts={x.payoff} spot={x.spot} be={x.breakevens} />
                <div className="legs">{x.legs.map((l: Any, j: number) => (
                  <span key={j} className={l.side < 0 ? "s" : "b"}>{l.side < 0 ? "SELL" : "BUY"} {l.strike} {l.right} @ {f(l.price, 2)}</span>))}</div>
                <div className="kvs">
                  <span>{x.credit ? "Credit" : "Debit"} / lot</span><b className={x.credit ? "up" : "dn"}>{inr(Math.abs(x.net_premium) * (x.lot ?? 1))} <small className="muted">({f(Math.abs(x.net_premium), 2)} × {x.lot})</small></b>
                  <span>Max profit / loss</span><b><span className="up">{x.max_profit != null ? inr(x.max_profit) : "unlimited"}</span> / <span className="dn">{x.max_loss != null ? inr(x.max_loss) : "unlimited"}</span></b>
                  <span>Breakevens</span><b>{x.breakevens.map((b: number) => pxf(b)).join(" · ") || "—"}</b>
                  <span>Margin (est.) · fees</span><b>{inr(x.margin)} · {inr(x.fees_round_trip)}</b>
                  <span>Lots for your risk</span><b>{x.lots}</b>
                  <span>EV hist. / RN (net of fees)</span><b><span className={sg(x.ev_hist)}>{sinr(x.ev_hist)}</span> / {sinr(x.ev_rn)}</b>
                </div>
                <div className="pp"><span className="muted">POP history</span><Prob p={x.pop_hist} base={x.pop_rn} /><span className="muted">market-implied</span><b>{pc(x.pop_rn)}</b></div>
                <Why items={x.why} n={5} />
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Options to sell <small>single OTM legs (delta 0.08–0.30), ranked by historical expected value per rupee of margin · at most 3 per underlying</small></h3>
        <div style={{ overflowX: "auto" }}>
          <table className="mt rc-table">
            <thead><tr><th>Underlying</th><th>Option</th><th>Expiry</th><th className="r">Bid</th><th className="r">Premium / lot</th><th className="r">Delta</th><th className="r">IV</th>
              <th style={{ minWidth: 140 }}>POP (hist.)</th><th className="r">POP (implied)</th><th className="r">EV hist.</th><th className="r">Margin</th><th className="r">Yield</th><th className="r">Dist. / exp. move</th></tr></thead>
            <tbody>{o.sell.map((x: Any, i: number) => (
              <tr key={i} onClick={() => go(`#/options/${x.und}`)}>
                <td><b>{x.und}</b></td><td><span className={`tag ${x.right === "CE" ? "dn" : "up"}`}>SELL {x.strike} {x.right}</span></td><td className="muted">{x.exp}</td>
                <td className="r num">{f(x.bid, 2)}</td><td className="r num">{inr(x.premium)}</td><td className="r num">{f(x.delta, 2)}</td><td className="r num">{f(x.iv, 1)}</td>
                <td><Prob p={x.pop_hist} base={x.pop_rn} /></td><td className="r num">{pc(x.pop_rn)}</td><td className={`r num ${sg(x.ev_hist)}`}>{sinr(x.ev_hist)}</td>
                <td className="r num">{inr(x.margin)}</td><td className="r num" title={`${f(x.ann_pct, 0)}% annualised (misleading: tail risk)`}>{f(x.yield_pct, 2)}%</td><td className="r num">{f(x.dist_em, 2)}×</td>
              </tr>))}</tbody>
          </table>
        </div>
        <p className="note">Selling options wins often and loses big: a 85% POP leg can lose several months of premium in one gap. Prefer the spreads above, size by margin,
          and close at 50% of the credit or on a breach of the short strike.</p>
      </div>
    </>
  );
}

// ====================================================================== indices
function IndicesTab({ st }: { st: Any }) {
  const ix = st.indices ?? [];
  const board = st.index_board ?? [];
  const mx = Math.max(0.5, ...board.map((x: Any) => Math.abs(x.chg ?? 0)));
  return (
    <>
      <div className="rc-ixcards">
        {ix.map((x: Any) => (
          <div key={x.und} className={`rc-ixc ${x.view}`}>
            <div className="hd"><b>{x.und}</b><span className={`tag ${x.view === "bullish" ? "up" : x.view === "bearish" ? "dn" : ""}`}>{x.view}</span>
              <span style={{ flex: 1 }} /><span className="num strong">{pxf(x.spot)}</span><span className={`num ${sg(x.chg)}`}>{sf(x.chg)}%</span></div>
            <p className="act">{x.action}</p>
            <div className="kvs">
              <span>20 / 50 / 200-day</span><b>{pxf(x.sma20)} / {pxf(x.sma50)} / {pxf(x.sma200)}</b>
              <span>1w · 1m · 3m</span><b><span className={sg(x.r5)}>{sf(x.r5, 1)}%</span> · <span className={sg(x.r20)}>{sf(x.r20, 1)}%</span> · <span className={sg(x.r60)}>{sf(x.r60, 1)}%</span></b>
              <span>RSI · realised vol</span><b>{x.rsi ?? "—"} · {f(x.rv20, 1)}%</b>
              <span>ATM IV</span><b>{x.atm_iv != null ? `${f(x.atm_iv, 1)}% (${x.iv_regime})` : "—"}</b>
              <span>1-week 1σ range</span><b>{x.week_range?.[0]?.toLocaleString("en-IN")} – {x.week_range?.[1]?.toLocaleString("en-IN")}</b>
              <span>Option walls</span><b>{pxf(x.sup)} / {pxf(x.res)} · PCR {f(x.pcr, 2)}</b>
              <span>52-week</span><b>{pxf(x.lo52)} – {pxf(x.hi52)} ({sf(x.from_hi52, 1)}% from high)</b>
            </div>
            {x.option_idea && <div className="oi">Options: <b>{x.option_idea.label}</b> · POP {pc(x.option_idea.pop)} · max loss {inr(x.option_idea.max_loss)}</div>}
            <Why items={x.why} n={5} />
          </div>
        ))}
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>All NSE indices today <small>{board.length} indices · sorted by change</small></h3>
        <div className="rc-heat">
          {board.map((x: Any) => {
            const a = Math.min(1, Math.abs(x.chg) / mx);
            return <button key={x.id} onClick={() => go(`#/index/${x.id}`)} style={{ background: x.chg >= 0 ? `rgba(34,197,94,${0.1 + 0.5 * a})` : `rgba(244,63,94,${0.1 + 0.5 * a})` }}>
              <span>{x.name}</span><b>{sf(x.chg)}%</b></button>;
          })}
        </div>
      </div>
    </>
  );
}

// ====================================================================== news
function Tone({ v }: { v: number }) {
  return <span className="rc-tone"><i style={{ width: `${50 * Math.min(1, Math.abs(v))}%`, [v >= 0 ? "left" : "right"]: "50%", background: v >= 0 ? "var(--up)" : "var(--dn)" } as React.CSSProperties} /></span>;
}

function NewsTab({ st }: { st: Any }) {
  const n = st.news;
  return (
    <>
      <p className="note">{n.note} Headlines are untrusted text: read the source before acting.</p>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
        <div className="card">
          <h3>Stocks in the news <small>{n.stocks.length} names · tone vs today's price reaction</small></h3>
          <div className="rc-news">
            {n.stocks.slice(0, 60).map((x: Any) => (
              <div key={x.sym} className="it">
                <div className="hd"><b className="sym" onClick={() => chartSym(x.sym)}>{x.sym}</b><Tone v={x.tone} /><b className={sg(x.tone)}>{sf(x.tone, 2)}</b>
                  <span className={`num ${sg(x.chg)}`}>{x.chg != null ? `${sf(x.chg)}%` : ""}</span><span className="tag">{x.n} item{x.n > 1 ? "s" : ""}</span>
                  <span className={`rd ${/confirming|shrugged/.test(x.read) ? (x.tone > 0 ? "up" : "dn") : /falling|distribution/.test(x.read) ? "warnc" : "muted"}`}>{x.read}</span></div>
                {x.items.slice(0, 2).map((h: Any, i: number) => <div key={i} className="hl"><small className="muted">{when(h.ts)}</small> {h.title}</div>)}
              </div>
            ))}
          </div>
        </div>
        <div className="card">
          <h3>Market headlines <small>not tied to one stock</small></h3>
          <div className="rc-news">
            {n.market.map((h: Any, i: number) => (
              <div key={i} className="it"><div className="hd"><Tone v={h.tone} /><small className="muted">{when(h.ts)} · {h.category}</small></div><div className="hl">{h.title}</div></div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}

// ====================================================================== risk
function RiskTab({ st }: { st: Any }) {
  const r = st.risk, b = r.basket ?? {}, bk = r.book ?? {};
  return (
    <>
      <div className="stats">
        <Stat label="Capital" value={lakh(r.capital)} sub={`${st.settings.profile} profile`} />
        <Stat label="Risk per idea" value={`${f(r.risk_pct, 2)}%`} sub={inr(r.risk_inr)} />
        <Stat label="Gross equity cap" value={`${r.gross_cap_pct}%`} sub={`stance ${st.market.stance}`} />
        <Stat label="Basket (top ideas)" value={lakh(b.value)} sub={`${b.n} names · scaled ×${f(b.scale, 2)}`} />
        <Stat label="Basket VaR 99% 1d" value={inr(b.var_99)} sub={`ES ${inr(b.es_99)} · historical`} cls="dn" />
        <Stat label="Beta exposure" value={lakh(b.beta_value)} sub="₹ moving with NIFTY" />
        <Stat label="VIX multiplier" value={`×${f(r.vix_mult, 2)}`} sub={r.vix_mult < 1 ? "risk cut: VIX high" : "normal"} />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
        <div className="card">
          <h3>🛡 Risk manager's rules <small>apply them before any idea</small></h3>
          <ol className="rc-rules">{r.rules.map((x: string, i: number) => <li key={i}>{x}</li>)}</ol>
          {r.hedge && <div className="rc-hedge"><b>Hedge:</b> short <b>{r.hedge.lots_int}</b> lot(s) of {r.hedge.instrument} ({f(r.hedge.lots, 2)} exact) · {r.hedge.why}</div>}
        </div>
        <div className="card">
          <h3>Position sizing <small>rupees at risk to the stop, by risk %</small></h3>
          <table className="mt"><thead><tr><th>Risk %</th><th className="r">₹ at risk</th><th className="r">Qty at ₹1,000 entry, 2% stop</th></tr></thead>
            <tbody>{r.sizing_table.map((x: Any) => <tr key={x.risk_pct}><td>{x.risk_pct}%</td><td className="r num">{inr(x.risk_inr)}</td><td className="r num">{Math.floor(x.risk_inr / 20).toLocaleString("en-IN")}</td></tr>)}</tbody></table>
          <h3 style={{ marginTop: 12 }}>Basket by sector</h3>
          {(b.sectors ?? []).map((s: Any) => (
            <div key={s[0]} className="rc-secrow"><span className="ell">{s[0]}</span><div className="b"><i style={{ width: `${Math.min(100, s[2] * 3)}%`, background: s[2] > 25 ? "var(--dn)" : "var(--accent)" }} /></div><b>{s[2]}%</b></div>
          ))}
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Master AI paper book <small>the 20-agent fund in this terminal</small></h3>
        {bk.nav ? <>
          <div className="stats">
            <Stat label="NAV" value={inr(bk.nav)} />
            <Stat label="VaR 99% 1d" value={inr(bk.var?.var99)} sub={`ES ${inr(bk.var?.es99)}`} />
            <Stat label="Delta" value={sinr(bk.greeks?.delta_inr)} sub="₹ per 1% move" />
            <Stat label="Vega / Theta" value={`${sinr(bk.greeks?.vega_inr)} / ${sinr(bk.greeks?.theta_inr)}`} />
          </div>
          {bk.notes?.length ? <ul className="rc-why">{bk.notes.map((x: string, i: number) => <li key={i} className="warnc">{x}</li>)}</ul> : <p className="note">No book alerts.</p>}
          {bk.stress?.length > 0 && <table className="mt"><thead><tr><th>Scenario</th><th className="r">P&L</th></tr></thead>
            <tbody>{bk.stress.slice(0, 8).map((s: Any, i: number) => <tr key={i}><td>{s.name ?? s.scenario ?? `#${i + 1}`}</td><td className={`r num ${sg(s.pnl)}`}>{sinr(s.pnl)}</td></tr>)}</tbody></table>}
        </> : <div className="empty">Master AI book not available.</div>}
      </div>
    </>
  );
}

// ====================================================================== track record
function TrackTab() {
  const { data: tr } = useR(`track`, 30000);
  if (!tr) return <div className="empty">Loading the track record…</div>;
  const s = tr.stats ?? {};
  const pts: [number, number][] = (tr.curve ?? []).map((x: Any) => [x[0], x[1]]);
  return (
    <>
      <div className="stats">
        {(["all", "stock", "future", "option"] as const).map((k) => {
          const x = s[k] ?? {};
          return <Stat key={k} label={k === "all" ? "All ideas" : `${k}s`} value={x.n ? `${pc(x.hit, 0)} hit` : "—"}
            sub={x.n ? `${x.wins}/${x.n} · CI ${pc(x.lo, 0)}–${pc(x.hi, 0)} · avg ${sf(x.avg_r, 2)} R · predicted ${pc(x.pred, 0)}` : "no closed ideas yet"} cls={x.avg_r > 0 ? "up" : x.avg_r < 0 ? "dn" : ""} />;
        })}
        <Stat label="Open ideas" value={tr.open} />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
        <div className="card">
          <h3>Cumulative result <small>sum of R over closed ideas (after costs)</small></h3>
          {pts.length > 1 ? <LineChart h={220} xfmt={(x) => dm(x)} series={[{ pts, color: "#60a5fa", label: "Σ R", area: true, fmt: (v) => v.toFixed(2) }]} />
            : <div className="empty">The curve starts when the first ideas close.</div>}
        </div>
        <div className="card">
          <h3>Calibration <small>predicted P(success) vs what happened</small></h3>
          <table className="mt"><thead><tr><th>Predicted</th><th className="r">n</th><th className="r">Mean pred.</th><th className="r">Realised</th><th className="r">95% CI</th></tr></thead>
            <tbody>{tr.calibration.map((b: Any) => <tr key={b.bin}><td>{b.bin}</td><td className="r">{b.n}</td><td className="r">{pc(b.pred, 0)}</td><td className="r"><b>{pc(b.hit, 0)}</b></td><td className="r muted">{b.n ? `${pc(b.lo, 0)}–${pc(b.hi, 0)}` : "—"}</td></tr>)}</tbody></table>
          <p className="note">{tr.note}</p>
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Every recorded idea <small>{tr.rows.length} most recent</small></h3>
        <div style={{ maxHeight: 520, overflow: "auto" }}>
          <table className="mt rc-table">
            <thead><tr><th>When</th><th>Kind</th><th>Idea</th><th className="r">Entry</th><th className="r">Stop</th><th className="r">Target</th><th className="r">P</th><th>Status</th><th className="r">Last / exit</th><th className="r">R</th><th className="r">MFE / MAE</th></tr></thead>
            <tbody>{tr.rows.map((x: Any) => (
              <tr key={x.id}><td className="muted">{when(x.ts)}</td><td>{x.kind}</td><td><b>{x.label ?? `${x.side} ${x.sym}`}</b></td>
                <td className="r num">{pxf(x.entry)}</td><td className="r num">{pxf(x.stop)}</td><td className="r num">{pxf(x.target)}</td><td className="r num">{pc(x.p, 0)}</td>
                <td><span className={`tag ${x.status === "target" || x.status === "win" ? "up" : x.status === "stop" || x.status === "loss" ? "dn" : ""}`}>{x.status}</span></td>
                <td className="r num">{pxf(x.exit ?? x.last)}</td><td className={`r num ${sg(x.r)}`}>{x.r != null ? sf(x.r, 2) : "—"}</td>
                <td className="r num muted">{x.kind !== "option" ? `${f(x.mfe, 1)} / ${f(x.mae, 1)}` : "—"}</td></tr>))}</tbody>
          </table>
        </div>
      </div>
    </>
  );
}

// ====================================================================== method & settings
function DecileChart({ cal }: { cal: Any }) {
  const d = cal.long.deciles as Any[];
  const base = cal.long.base.profit as number;
  const W = 520, H = 180, L = 34, B = 20, T = 8;
  const lo = Math.min(...d.map((x) => x.profit_lo), base) - 0.01, hi = Math.max(...d.map((x) => x.profit_hi), base) + 0.01;
  const Y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const bw = (W - L - 6) / 10;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="rc-dchart">
      {[lo, (lo + hi) / 2, hi].map((v) => <g key={v}><line x1={L} x2={W} y1={Y(v)} y2={Y(v)} stroke="var(--line)" /><text x={L - 4} y={Y(v) + 3} textAnchor="end" className="ax">{(100 * v).toFixed(0)}%</text></g>)}
      {d.map((x, i) => {
        const cx = L + 6 + i * bw + bw / 2;
        return <g key={i}>
          <rect x={cx - bw * 0.32} y={Y(x.profit)} width={bw * 0.64} height={Math.max(1, Y(lo) - Y(x.profit))} rx="3" fill={x.profit > base ? "rgba(34,197,94,0.55)" : "rgba(244,63,94,0.45)"} />
          <line x1={cx} x2={cx} y1={Y(x.profit_hi)} y2={Y(x.profit_lo)} stroke="#e2e8f0" strokeWidth="1.5" />
          <text x={cx} y={H - 6} textAnchor="middle" className="ax">D{x.decile}</text>
        </g>;
      })}
      <line x1={L} x2={W} y1={Y(base)} y2={Y(base)} stroke="#f59e0b" strokeDasharray="4 3" />
      <text x={W - 2} y={Y(base) - 3} textAnchor="end" className="ax" fill="#f59e0b">all stocks {(100 * base).toFixed(1)}%</text>
    </svg>
  );
}

function MethodTab({ st }: { st: Any }) {
  const cal = st.calibration;
  return (
    <>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
        <div className="card">
          <h3>How often the BUY rule worked, by score decile <small>{cal?.ok ? `${cal.from} → ${cal.to} · ${cal.n_stocks} stocks · ${cal.n_dates} dates · ${cal.h}-session horizon` : ""}</small></h3>
          {cal?.ok ? <>
            <DecileChart cal={cal} />
            <table className="mt rc-table">
              <thead><tr><th>Decile</th><th className="r">Cases</th><th className="r">P(profit)</th><th className="r">95% CI</th><th className="r">Target first</th><th className="r">Stop first</th><th className="r">Avg R</th></tr></thead>
              <tbody>{cal.long.deciles.map((x: Any) => (
                <tr key={x.decile}><td>D{x.decile}</td><td className="r">{x.n.toLocaleString("en-IN")}</td><td className="r"><b>{pc(x.profit)}</b></td><td className="r muted">{pc(x.profit_lo)}–{pc(x.profit_hi)}</td>
                  <td className="r">{pc(x.win)}</td><td className="r">{pc(x.loss)}</td><td className={`r ${sg(x.avg_r)}`}>{sf(x.avg_r, 3)}</td></tr>))}</tbody>
            </table>
            <p className="note">{cal.note} Top-decile target-first rate by year: {(cal.top_by_year ?? []).map((y: Any) => `${y[0]} ${pc(y[1], 0)}`).join(" · ")}.</p>
          </> : <div className="empty">{cal?.why ?? "Calibration not available."}</div>}
        </div>
        <Settings st={st} />
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>The agents <small>what each one reads and decides</small></h3>
        <div className="rc-method">
          <div><b>🧭 Market strategist</b><p>NIFTY vs its 50/200-day averages, 20-session return, breadth (advancers, % above 200-day), India VIX level and percentile, NIFTY put/call ratio. Produces the stance, the exposure cap and the hedge ratio.</p></div>
          <div><b>📈 Equity analyst</b><p>Six daily factors (12-1 month momentum, 3-month momentum, trend vs 200-day, distance from the 52-week high, low volatility, 5-day reversal), z-scored across stocks, plus news tone, published model signals and today's relative volume. BUY needs a high score and an uptrend; SELL a low score and a downtrend. Stops and targets are ATR multiples; quantity risks a fixed % of capital.</p></div>
          <div><b>📊 Futures desk</b><p>The same score for F&O stocks, confirmed by open-interest buildup (long buildup / short covering for longs; short buildup / long unwinding for shorts); index futures only when stance and trend agree. Lots are sized to the risk budget with estimated margin.</p></div>
          <div><b>🧮 Options strategist</b><p>Compares ATM implied vol with a GARCH forecast (indices) or realised vol, picks a structure for the IV regime × view (credit spreads and condors when IV is rich, debit spreads and straddles when cheap), chooses strikes by delta on the live chain, prices at bid/ask, and reports max profit/loss, breakevens, margin, fees and two POPs: market-implied and the underlying's own history.</p></div>
          <div><b>📰 News analyst</b><p>Dhan news of the last 72 hours mapped to stocks by instrument and company name; tone = Dhan's label + a finance word list, decayed by age; read against today's price reaction.</p></div>
          <div><b>🛡 Risk manager</b><p>Risk per idea (cut when VIX is high), gross exposure cap by stance, sector concentration, basket historical VaR/ES, beta hedge in NIFTY futures, and alerts on the Master AI paper book.</p></div>
          <div><b>👔 CIO</b><p>Ranks ideas by expected result per unit of risk within each asset class (up to 6 stocks, 3 futures, 3 options; stock and futures R comes from the calibrated replay, option R from replaying the underlying's past moves, so they are not compared head to head), keeps only positive-expectancy ideas that fit the sizing, and suggests an allocation split. Every CIO idea is written to the track record during market hours and marked to later prices.</p></div>
        </div>
        <p className="note">Limits: the calibration uses today's stock list (survivorship bias flatters momentum), overlapping dates, no gaps through stops, and a flat cost; returns partly reflect market beta.
          Option POPs ignore early management and volatility changes. Treat every probability as optimistic and the track record as the real test.</p>
      </div>
    </>
  );
}

const FIELDS: [string, string, number, number, number, string][] = [
  ["capital", "Capital (₹)", 10000, 1e10, 10000, "what the sizing assumes you trade with"],
  ["risk_pct", "Risk per idea (%)", 0.05, 5, 0.05, "loss at the stop as % of capital"],
  ["max_pos_pct", "Max in one name (%)", 1, 100, 1, "cap on a single position's capital"],
  ["max_positions", "Max open ideas", 1, 50, 1, "basket size the risk manager plans for"],
  ["stop_atr", "Stop (× ATR)", 0.5, 6, 0.25, "distance to the stop in daily ranges"],
  ["target_atr", "Target (× ATR)", 0.5, 12, 0.25, "distance to the target"],
  ["horizon", "Horizon (sessions)", 2, 60, 1, "time stop for the idea"],
  ["min_value_cr", "Min daily value (₹ cr)", 0, 1000, 1, "liquidity floor, 20-day average traded value"],
  ["cost_pct", "Round-trip cost (%)", 0, 2, 0.05, "brokerage, taxes and slippage"],
];

function Settings({ st }: { st: Any }) {
  const [v, setV] = useState<Any>(st.settings);
  const [msg, setMsg] = useState("");
  useEffect(() => { setV(st.settings); }, [JSON.stringify(st.settings)]);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    const body: Any = { profile: v.profile };
    for (const [k] of FIELDS) body[k] = Number(v[k]);
    const r = await post("settings", body);
    setMsg(r.error ? `Not saved: ${r.error}` : "Saved. The agents re-run with the new settings (calibration takes a few seconds).");
  };
  return (
    <div className="card">
      <h3>Your settings <small>sizing and rules · stored locally</small></h3>
      <div className="rc-form">
        <label>Risk profile
          <div className="seg sm">{["conservative", "balanced", "aggressive"].map((p) => <button key={p} className={v.profile === p ? "on" : ""} onClick={() => setV({ ...v, profile: p })}>{p}</button>)}</div>
          <small className="muted">conservative halves the risk and skips naked shorts; aggressive allows micro caps and naked short options</small>
        </label>
        {FIELDS.map(([k, l, mn, mx, step, hint]) => (
          <label key={k}>{l}<input className="finput" type="number" min={mn} max={mx} step={step} value={v[k] ?? ""} onChange={(e) => setV({ ...v, [k]: e.target.value })} /><small className="muted">{hint}</small></label>
        ))}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 10 }}>
        <button className="fed-run" onClick={save}>Save & re-run</button>
        <button className="chip" onClick={() => setV(st.settings)}>Reset</button>
        <span className="note">{msg}</span>
      </div>
      {st.models?.length > 0 && <>
        <h3 style={{ marginTop: 14 }}>Model signals feeding the equity analyst</h3>
        <table className="mt"><thead><tr><th>Source</th><th className="r">Names</th><th className="r">Age</th><th>Used</th></tr></thead>
          <tbody>{st.models.map((m: Any, i: number) => <tr key={i}><td>{m.name}</td><td className="r">{m.n}</td><td className="r">{m.age_days != null ? `${f(m.age_days, 1)} d` : "—"}</td><td className={m.used ? "up" : "muted"}>{m.used ? "yes" : `no: ${m.why ?? "stale"}`}{m.oos_auc != null ? ` · OOS AUC ${f(m.oos_auc, 3)}` : ""}</td></tr>)}</tbody></table>
        <p className="note">Publish a workflow's scores from the AI Workflow Studio ("Publish to recommendations" node) to add your own model here.</p>
      </>}
    </div>
  );
}
