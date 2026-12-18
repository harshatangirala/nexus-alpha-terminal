import { useEffect, useRef, useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { ColorType, LineSeries, createChart, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, del, post, qs } from "../api/http";
import type { DataStatus, Instrument, Watchlist } from "../api/types";
import { Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { openChart } from "../dock";
import { useInstrument, useInstrumentSearch, usePoll } from "../hooks";
import { fmtPrice } from "../lib/format";
import { useTerminal } from "../store";

const inr = (v: number | null | undefined) => (v == null ? "—" : `₹${v.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`);
const pc = (v: number | null | undefined, d = 2) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(d)}%`);
const wt = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);
const sign = (v: number | null | undefined) => (v == null ? "" : v >= 0 ? "up" : "down");
function cssVar(name: string, fallback = "#888"): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}
interface Pf { id: number; name: string; txns: number }

function usePortfolios() {
  const [tick, setTick] = useState(0);
  const { data } = usePoll(() => api<Pf[]>("/api/v1/portfolios"), 60_000, [tick]);
  return { list: data ?? [], refresh: () => setTick((t) => t + 1) };
}

// ------------------------------------------------------------------ portfolio
interface Summary {
  positions: { key: string; symbol: string; currency: string; qty: string; avg_cost: string | null; last: number | null; value_base: number | null;
    unrealised_base: number | null; realised: string; dividends: string; weight: number | null; day_change_pct: number | null; status: DataStatus }[];
  value_base: number; cost_base: number; unrealised_base: number; realised_base: number; xirr: number | null; twr: number | null;
  fx: { USDINR: number | null; note: string }; unpriced: string[]; notes: string[];
  transactions: { id: number; date: string; key: string; kind: string; qty: string; price: string; fees: string; currency: string }[];
}
interface Broker {
  available: boolean; status: DataStatus; note: string; funds: Record<string, number | null>;
  holdings: { symbol: string; qty: number | null; avg_cost: number | null; last: number | null; value: number | null; pnl: number | null }[];
  positions: { symbol: string; net_qty: number | null; realised: number | null; unrealised: number | null }[];
}

function TxnForm({ pid, onDone }: { pid: number; onDone: () => void }) {
  const toast = useTerminal((s) => s.toast);
  const [q, setQ] = useState("");
  const [inst, setInst] = useState<Instrument | null>(null);
  const [f, setF] = useState({ date: new Date().toISOString().slice(0, 10), kind: "BUY", qty: "", price: "", fees: "0" });
  const { results } = useInstrumentSearch(inst ? "" : q, 6);
  const submit = () => {
    if (!inst) return;
    post(`/api/v1/portfolios/${pid}/transactions`, { ...f, key: inst.key }).then(() => { setF({ ...f, qty: "", price: "" }); onDone(); },
      (e: Error) => toast({ kind: "error", title: "Transaction rejected", body: e.message }));
  };
  return (
    <div className="filters txn-form">
      <span className="add-row inline">
        <input aria-label="Transaction instrument" placeholder="symbol" value={inst ? inst.symbol : q} onChange={(e) => { setInst(null); setQ(e.target.value); }} />
        {!inst && q && results.length > 0 && <ul className="dropdown" role="listbox">{results.map((r) => (
          <li key={r.key} role="option" aria-selected={false} onMouseDown={() => setInst(r)}><b>{r.symbol}</b> <span className="muted">{r.name}</span></li>))}</ul>}
      </span>
      <input aria-label="Transaction date" type="date" className="date-in" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} />
      <Segmented label="Kind" value={f.kind} onChange={(kind) => setF({ ...f, kind })} options={[{ value: "BUY", label: "Buy" }, { value: "SELL", label: "Sell" }, { value: "DIVIDEND", label: "Dividend" }]} />
      <input aria-label="Quantity" className="name-in" placeholder="qty" value={f.qty} onChange={(e) => setF({ ...f, qty: e.target.value })} />
      <input aria-label="Price" className="name-in" placeholder={f.kind === "DIVIDEND" ? "amount" : "price"} value={f.price} onChange={(e) => setF({ ...f, price: e.target.value })} />
      <input aria-label="Fees" className="name-in" placeholder="fees" value={f.fees} onChange={(e) => setF({ ...f, fees: e.target.value })} />
      <button type="button" className="btn" disabled={!inst || !f.price} onClick={submit}>Add</button>
    </div>
  );
}

export function PortfolioPanel(_props: IDockviewPanelProps) {
  const toast = useTerminal((s) => s.toast);
  const { list, refresh } = usePortfolios();
  const [pid, setPid] = useState<number | null>(null);
  const [tab, setTab] = useState<"manual" | "broker">("manual");
  const [name, setName] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => { if (pid === null && list.length) setPid(list[0].id); }, [list, pid]);
  const sum = usePoll(() => (pid ? api<Summary>(`/api/v1/portfolios/${pid}`) : Promise.resolve(null)), 15_000, [pid, tick]);
  const br = usePoll(() => (tab === "broker" ? api<Broker>("/api/v1/broker") : Promise.resolve(null)), 30_000, [tab]);
  const s = sum.data;
  const create = () => post<{ id: number }>("/api/v1/portfolios", { name }).then((r) => { setName(""); setPid(r.id); refresh(); },
    (e: Error) => toast({ kind: "error", title: "Could not create", body: e.message }));
  const delTxn = (id: number) => del(`/api/v1/portfolios/${pid}/transactions/${id}`).then(() => setTick((t) => t + 1),
    (e: Error) => toast({ kind: "error", title: "Could not delete", body: e.message }));
  return (
    <div className="panel" data-testid="portfolio-panel">
      <PanelHeader title={<span className="sym">Portfolio</span>}>
        <Segmented label="Portfolio source" value={tab} onChange={setTab} options={[{ value: "manual", label: "Manual" }, { value: "broker", label: "Broker (read-only)" }]} />
      </PanelHeader>
      {tab === "manual" && (
        <>
          <div className="filters">
            <select aria-label="Portfolio" value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))}>
              {list.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.txns})</option>)}
            </select>
            <input className="name-in" aria-label="New portfolio name" placeholder="new portfolio" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="button" className="btn" disabled={!name.trim()} onClick={create}>Create</button>
          </div>
          {!list.length && <Empty title="No portfolios yet" detail="Create one, then add transactions. Values are exact decimals; lots match FIFO." />}
          {pid && <TxnForm pid={pid} onDone={() => { setTick((t) => t + 1); refresh(); }} />}
          {s && (
            <div className="scroll">
              <div className="opt-summary">
                <span>Value <b className="num" data-testid="pf-value">{inr(s.value_base)}</b></span>
                <span>Unrealised <b className={`num ${sign(s.unrealised_base)}`}>{inr(s.unrealised_base)}</b></span>
                <span>Realised + dividends <b className="num">{inr(s.realised_base)}</b></span>
                <span title="Money-weighted, annualised">XIRR <b className="num">{pc(s.xirr)}</b></span>
                <span title="Time-weighted, between transaction dates">TWR <b className="num">{pc(s.twr)}</b></span>
                <span className="muted">USD/INR {s.fx.USDINR?.toFixed(2) ?? "N/A"} ({s.fx.note})</span>
              </div>
              {s.unpriced.length > 0 && <div className="notice">No price for {s.unpriced.join(", ")}: totals exclude them and XIRR/TWR are withheld.</div>}
              <div className="table pf-table">
                <div className="tr thead"><span className="th">Symbol</span><span className="th r">Qty</span><span className="th r">Avg cost</span><span className="th r">Last</span>
                  <span className="th r">Value ₹</span><span className="th r">Unreal. ₹</span><span className="th r">Weight</span><span className="th r">Day</span></div>
                {s.positions.filter((p) => p.qty !== "0").map((p) => (
                  <div key={p.key} className="tr" role="row" onClick={() => openChart(p.key)}><span className="td"><b>{p.symbol}</b> <span className="muted">{p.currency}</span></span>
                    <span className="td r num">{p.qty}</span><span className="td r num">{p.avg_cost ? Number(p.avg_cost).toFixed(2) : "—"}</span>
                    <span className="td r num">{fmtPrice(p.last, p.currency)}</span><span className="td r num">{inr(p.value_base)}</span>
                    <span className={`td r num ${sign(p.unrealised_base)}`}>{inr(p.unrealised_base)}</span><span className="td r num">{wt(p.weight)}</span>
                    <span className={`td r num ${sign(p.day_change_pct)}`}>{p.day_change_pct == null ? "—" : `${p.day_change_pct.toFixed(2)}%`}</span></div>
                ))}
              </div>
              <div className="section-label">Transactions</div>
              <div className="table txn-table">{s.transactions.map((t) => (
                <div key={t.id} className="tr"><span className="td num">{t.date}</span><span className="td">{t.kind}</span><span className="td">{t.key.split(":").pop()}</span>
                  <span className="td r num">{t.qty} × {t.price}</span><span className="td r num muted">fees {t.fees} {t.currency}</span>
                  <button type="button" className="x" aria-label={`Delete transaction ${t.id}`} onClick={() => delTxn(t.id)}>×</button></div>))}</div>
              <ul className="notes">{s.notes.map((n) => <li key={n}>{n}</li>)}</ul>
            </div>
          )}
        </>
      )}
      {tab === "broker" && br.data && (
        <div className="scroll" data-testid="broker-view">
          <div className="opt-summary"><StatusTag status={br.data.status} note={br.data.note} compact /><span className="muted">{br.data.note}</span>
            <span>Available funds <b className="num">{inr(br.data.funds.available)}</b></span></div>
          {!br.data.available && <Empty title="Broker data unavailable" detail={br.data.note} />}
          <div className="table pf-table">
            <div className="tr thead"><span className="th">Holding</span><span className="th r">Qty</span><span className="th r">Avg</span><span className="th r">Last</span><span className="th r">Value</span><span className="th r">P&L</span><span /><span /></div>
            {br.data.holdings.map((h) => (
              <div key={h.symbol} className="tr"><span className="td"><b>{h.symbol}</b></span><span className="td r num">{h.qty}</span><span className="td r num">{h.avg_cost?.toFixed(2)}</span>
                <span className="td r num">{h.last?.toFixed(2) ?? "—"}</span><span className="td r num">{inr(h.value)}</span><span className={`td r num ${sign(h.pnl)}`}>{inr(h.pnl)}</span><span /><span /></div>
            ))}
          </div>
          <ul className="notes"><li>Read-only: NEXUS calls only GET /holdings, /positions and /fundlimit. It cannot place, modify or exit anything.</li></ul>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------------ risk
interface Risk {
  available: boolean; note?: string; value?: number; days?: number; from?: string; to?: string; beta?: number; max_drawdown_pct?: number;
  hist_var_95?: number; hist_es_95?: number; hist_var_99?: number; hist_es_99?: number; param_var_95?: number; param_var_99?: number; sigma_1d?: number;
  contributions?: { key: string; symbol?: string; weight: number | null; vol_ann: number; risk_share: number | null }[];
  scenarios?: { name: string; pnl: number }[]; worst_day?: { date: string; pnl: number }; assumptions?: string; data?: { status: DataStatus; note: string };
}

export function RiskPanel(_props: IDockviewPanelProps) {
  const { list } = usePortfolios();
  const [pid, setPid] = useState<number | null>(null);
  useEffect(() => { if (pid === null && list.length) setPid(list[0].id); }, [list, pid]);
  const { data: r, error } = usePoll(() => (pid ? api<Risk>(`/api/v1/portfolios/${pid}/risk`) : Promise.resolve(null)), 300_000, [pid]);
  return (
    <div className="panel" data-testid="risk-panel">
      <PanelHeader title={<span className="sym">Risk</span>} right={r?.data && <StatusTag status={r.data.status} note={r.data.note} compact />}>
        <select aria-label="Risk portfolio" value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))}>{list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
      </PanelHeader>
      {!list.length && <Empty title="No portfolio" detail="Create a portfolio with transactions first." />}
      {error && <Empty title="Risk unavailable" detail={error} />}
      {r && !r.available && <Empty title="Not enough data" detail={r.note} />}
      {r?.available && (
        <div className="scroll">
          <div className="table risk-table">
            <div className="tr thead"><span className="th">1-day measure</span><span className="th r">95%</span><span className="th r">99%</span></div>
            <div className="tr"><span className="td">Historical VaR</span><span className="td r num">{inr(r.hist_var_95)}</span><span className="td r num">{inr(r.hist_var_99)}</span></div>
            <div className="tr"><span className="td">Expected shortfall</span><span className="td r num">{inr(r.hist_es_95)}</span><span className="td r num">{inr(r.hist_es_99)}</span></div>
            <div className="tr"><span className="td">Parametric VaR (normal)</span><span className="td r num">{inr(r.param_var_95)}</span><span className="td r num">{inr(r.param_var_99)}</span></div>
          </div>
          <div className="opt-summary"><span>Value <b className="num">{inr(r.value)}</b></span><span>Beta vs NIFTY <b className="num">{r.beta?.toFixed(2) ?? "—"}</b></span>
            <span>Max drawdown <b className="num down">{r.max_drawdown_pct?.toFixed(1)}%</b></span><span>Worst day <b className="num">{inr(r.worst_day?.pnl)}</b> {r.worst_day?.date}</span>
            <span className="muted">{r.days} days {r.from} → {r.to}</span></div>
          <div className="section-label">Risk contribution</div>
          <div className="table risk-contrib">{r.contributions?.map((c) => (
            <div key={c.key} className="tr"><span className="td">{c.symbol ?? c.key}</span><span className="td r num">{wt(c.weight)} weight</span>
              <span className="td r num">{wt(c.vol_ann)} vol</span><span className="td r num"><b>{wt(c.risk_share)}</b> of risk</span></div>))}</div>
          <div className="section-label">Stress scenarios <span className="muted">(hypothetical)</span></div>
          <div className="table risk-contrib">{r.scenarios?.map((x) => (
            <div key={x.name} className="tr"><span className="td">{x.name}</span><span className={`td r num ${sign(x.pnl)}`}>{inr(x.pnl)}</span><span /><span /></div>))}</div>
          <ul className="notes"><li>{r.assumptions}</li><li>{r.data?.note}</li></ul>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------- quant lab
interface Quant {
  available: boolean; note?: string; symbols?: string[]; corr?: number[][]; days?: number; from?: string; to?: string;
  pca?: { pc: number; explained: number; loadings: Record<string, number> }[]; betas?: Record<string, number>; benchmark?: string;
  pairs?: { a: string; b: string; p: number; p_adj: number; significant: boolean; hedge_ratio: number; half_life_days: number | null; corr: number }[];
  method?: string; data?: { status: DataStatus; note: string };
}

export function QuantPanel(_props: IDockviewPanelProps) {
  const wl = usePoll(() => api<Watchlist[]>("/api/v1/watchlists"), 300_000, []);
  const [sel, setSel] = useState<string[]>([]);
  const [res, setRes] = useState<Quant | null>(null);
  const [busy, setBusy] = useState(false);
  const insts = useTerminal((s) => s.instruments);
  const india = (wl.data?.[0]?.keys ?? []).filter((k) => k.includes("NSE_EQ"));
  useEffect(() => { if (!sel.length && india.length) setSel(india.slice(0, 6)); }, [india.join(",")]);   // eslint-disable-line react-hooks/exhaustive-deps
  const runIt = () => { setBusy(true); api<Quant>(`/api/v1/quant?${qs({ keys: sel.join(","), bench: "dhan:IDX_I:13" })}`).then(setRes).finally(() => setBusy(false)); };
  const heat = (v: number) => `color-mix(in srgb, ${v >= 0 ? "var(--cyan)" : "var(--rose)"} ${Math.round(Math.abs(v) * 70)}%, transparent)`;
  return (
    <div className="panel" data-testid="quant-panel">
      <PanelHeader title={<span className="sym">Quant lab</span>} right={res?.data && <StatusTag status={res.data.status} note={res.data.note} compact />} />
      <div className="chips">{india.map((k) => (
        <button key={k} type="button" className={`chip ${sel.includes(k) ? "on" : ""}`} aria-pressed={sel.includes(k)}
          onClick={() => setSel((s) => (s.includes(k) ? s.filter((x) => x !== k) : [...s, k]))}>{insts[k]?.symbol ?? k.split(":").pop()}</button>))}
        <button type="button" className="btn" disabled={sel.length < 2 || busy} onClick={runIt}>{busy ? "Running…" : "Run analysis"}</button></div>
      {res && !res.available && <Empty title="Not enough data" detail={res.note} />}
      {res?.available && (
        <div className="scroll">
          <div className="section-label">Correlation of daily log returns <span className="muted">({res.days} days, {res.from} → {res.to})</span></div>
          <div className="corr" style={{ gridTemplateColumns: `90px repeat(${res.symbols!.length}, 1fr)` }} role="table" aria-label="Correlation matrix">
            <span />{res.symbols!.map((s) => <span key={s} className="ch">{s}</span>)}
            {res.corr!.map((row, i) => [<span key={`h${i}`} className="ch">{res.symbols![i]}</span>,
              ...row.map((v, j) => <span key={`${i}-${j}`} className="cell num" style={{ background: heat(v) }}>{v.toFixed(2)}</span>)])}
          </div>
          <div className="section-label">Principal components</div>
          <div className="chips">{res.pca!.map((p) => <span key={p.pc} className="chip">PC{p.pc} {(p.explained * 100).toFixed(1)}%</span>)}
            {res.betas && Object.entries(res.betas).map(([k, b]) => <span key={k} className="chip">β {k} {b.toFixed(2)}</span>)}</div>
          <div className="section-label">Cointegration (Engle-Granger, BH-adjusted)</div>
          <div className="table pairs-table">
            <div className="tr thead"><span className="th">Pair</span><span className="th r">p</span><span className="th r">p adj.</span><span className="th r">Hedge</span><span className="th r">Half-life</span></div>
            {res.pairs!.map((p) => (
              <div key={`${p.a}-${p.b}`} className={`tr ${p.significant ? "sel" : ""}`}><span className="td">{p.a} / {p.b}</span><span className="td r num">{p.p.toFixed(3)}</span>
                <span className="td r num">{p.p_adj.toFixed(3)}{p.significant ? " ✓" : ""}</span><span className="td r num">{p.hedge_ratio.toFixed(2)}</span>
                <span className="td r num">{p.half_life_days ? `${p.half_life_days.toFixed(0)} d` : "—"}</span></div>))}
          </div>
          <ul className="notes"><li>{res.method}</li><li>{res.data?.note}</li></ul>
        </div>
      )}
    </div>
  );
}

// ----------------------------------------------------------------- backtesting
interface Metrics { total_return: number; cagr: number | null; vol: number; sharpe: number | null; sortino: number | null; max_drawdown: number; calmar: number | null; exposure: number; turnover_per_year: number }
interface Bt {
  available: boolean; note?: string; symbol?: string; params?: Record<string, number>; metrics?: Metrics; benchmark_metrics?: Metrics;
  equity?: { date: string; value: number }[]; benchmark?: { date: string; value: number }[]; trades?: { entry: string; exit: string | null; return: number; days: number }[];
  walk_forward?: { metrics: Metrics; equity: { date: string; value: number }[]; folds: { test_from: string; params: Record<string, number> }[]; note: string };
  caveats?: string[]; data?: { status: DataStatus; note: string }; from?: string; to?: string;
}
const DEFAULTS: Record<string, Record<string, number>> = { sma_cross: { fast: 20, slow: 100 }, rsi_reversion: { n: 14, low: 30, high: 55 }, breakout: { n: 55, exit_n: 20 }, buy_hold: {} };

function EquityChart({ lines }: { lines: { pts: { date: string; value: number }[]; color: string }[] }) {
  const host = useRef<HTMLDivElement>(null);
  const h = useRef<{ chart: IChartApi; series: ISeriesApi<"Line">[] } | null>(null);
  useEffect(() => {
    if (!host.current) return;
    const chart = createChart(host.current, { autoSize: true, layout: { background: { type: ColorType.Solid, color: cssVar("--panel") }, textColor: cssVar("--text-2"), attributionLogo: true },
      grid: { vertLines: { color: "rgba(110,130,165,0.16)" }, horzLines: { color: "rgba(110,130,165,0.16)" } } });
    h.current = { chart, series: [] };
    return () => { chart.remove(); h.current = null; };
  }, []);
  useEffect(() => {
    const c = h.current;
    if (!c) return;
    c.series.forEach((s) => c.chart.removeSeries(s));
    c.series = lines.map((l) => { const s = c.chart.addSeries(LineSeries, { color: l.color, lineWidth: 2, priceLineVisible: false });
      s.setData(l.pts.map((p) => ({ time: p.date as Time, value: p.value }))); return s; });
    c.chart.timeScale().fitContent();
  }, [lines]);
  return <div ref={host} className="macro-chart" data-testid="equity-chart" />;
}

export function BacktestPanel(_props: IDockviewPanelProps) {
  const key = useTerminal((s) => s.selected.A);
  const inst = useInstrument(key);
  const [strategy, setStrategy] = useState("sma_cross");
  const [params, setParams] = useState<Record<string, string>>({ fast: "20", slow: "100" });
  const [cost, setCost] = useState("10");
  const [wf, setWf] = useState(false);
  const [res, setRes] = useState<Bt | null>(null);
  const [busy, setBusy] = useState(false);
  const pick = (s: string) => { setStrategy(s); setParams(Object.fromEntries(Object.entries(DEFAULTS[s]).map(([k, v]) => [k, String(v)]))); };
  const go = () => {
    setBusy(true);
    post<Bt>("/api/v1/backtest", { key, strategy, params: Object.fromEntries(Object.entries(params).map(([k, v]) => [k, Number(v)])), cost_bps: Number(cost), walk_forward: wf })
      .then(setRes).finally(() => setBusy(false));
  };
  const m = res?.metrics, b = res?.benchmark_metrics, w = res?.walk_forward?.metrics;
  const rows: [string, (x?: Metrics) => string][] = [["Total return", (x) => pc(x?.total_return, 1)], ["CAGR", (x) => pc(x?.cagr, 1)], ["Volatility", (x) => pc(x?.vol, 1)],
    ["Sharpe (rf 0)", (x) => x?.sharpe?.toFixed(2) ?? "—"], ["Sortino", (x) => x?.sortino?.toFixed(2) ?? "—"], ["Max drawdown", (x) => pc(x?.max_drawdown, 1)],
    ["Exposure", (x) => pc(x?.exposure, 0)], ["Turnover / yr", (x) => x?.turnover_per_year.toFixed(1) ?? "—"]];
  return (
    <div className="panel" data-testid="backtest-panel">
      <PanelHeader title={<><span className="sym">{inst?.symbol ?? key.split(":").pop()}</span><span className="muted">backtest · daily · long/flat</span></>}
        right={res?.data && <StatusTag status={res.data.status} note={res.data.note} compact />} />
      <div className="filters">
        <Segmented label="Strategy" value={strategy} onChange={pick} options={[{ value: "sma_cross", label: "SMA cross" }, { value: "rsi_reversion", label: "RSI reversion" },
          { value: "breakout", label: "Breakout" }, { value: "buy_hold", label: "Buy & hold" }]} />
        {Object.keys(params).map((k) => <span key={k} className="frange"><span className="muted">{k}</span>
          <input aria-label={`Parameter ${k}`} value={params[k]} onChange={(e) => setParams({ ...params, [k]: e.target.value })} /></span>)}
        <span className="frange"><span className="muted">cost bp</span><input aria-label="Cost bps" value={cost} onChange={(e) => setCost(e.target.value)} /></span>
        <label className="frange"><input type="checkbox" checked={wf} onChange={(e) => setWf(e.target.checked)} aria-label="Walk-forward" /> walk-forward</label>
        <button type="button" className="btn" onClick={go} disabled={busy}>{busy ? "Running…" : "Run backtest"}</button>
      </div>
      {res && !res.available && <Empty title="Backtest unavailable" detail={res.note} />}
      {res?.available && (
        <div className="bt-body">
          <EquityChart lines={[{ pts: res.equity!, color: cssVar("--cyan") }, { pts: res.benchmark!, color: cssVar("--text-3") },
            ...(res.walk_forward ? [{ pts: res.walk_forward.equity, color: cssVar("--amber") }] : [])]} />
          <div className="scroll">
            <div className="table bt-metrics">
              <div className="tr thead"><span className="th">Metric</span><span className="th r">Strategy</span><span className="th r">Buy & hold</span>{w && <span className="th r">Walk-fwd OOS</span>}</div>
              {rows.map(([label, f]) => <div key={label} className="tr"><span className="td">{label}</span><span className="td r num">{f(m)}</span><span className="td r num muted">{f(b)}</span>{w && <span className="td r num">{f(w)}</span>}</div>)}
            </div>
            <div className="opt-summary"><span>{res.trades!.length} trades</span><span className="muted">{res.from} → {res.to}</span>
              <span className="muted">cyan strategy · grey buy & hold{res.walk_forward ? " · amber walk-forward out-of-sample" : ""}</span></div>
            <ul className="notes">{res.caveats!.map((c) => <li key={c}>{c}</li>)}<li>{res.data?.note}</li>{res.walk_forward && <li>{res.walk_forward.note}</li>}</ul>
          </div>
        </div>
      )}
    </div>
  );
}
