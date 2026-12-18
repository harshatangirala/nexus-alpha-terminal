import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api/http";
import type { TickerItem, Watchlist } from "../api/types";
import { Delta, Segmented, StatusTag } from "../components";
import { Embedded, PANELS, TILE_TYPES, openChart, resetLayout, type PanelId } from "../dock";
import { useInstrument, useInstrumentSearch, usePoll, useQuote } from "../hooks";
import { fmtPrice } from "../lib/format";
import { MAX_TILES, useTerminal, type PageId } from "../store";

const NAV: { id: PageId; label: string; hint: string }[] = [
  { id: "home", label: "Home", hint: "Your desk: up to 6 tiles" },
  { id: "equities", label: "Equities", hint: "Stock chart, depth, company, market overview" },
  { id: "options", label: "Options", hint: "Option chain, payoff builder, volatility cockpit" },
  { id: "futures", label: "Futures", hint: "Index futures, basis, commodities" },
  { id: "strategies", label: "Strategies", hint: "Strategy buckets, live paper P&L, screener" },
  { id: "alerts", label: "Alerts", hint: "Live alerts with analyst notes, price alerts, rules" },
  { id: "lab", label: "Research Lab", hint: "Live evaluation and learning, backtest, quant lab, AI analyst, models" },
  { id: "economy", label: "Economy", hint: "Indicators with market-impact notes, calendar, rates" },
  { id: "portfolio", label: "Portfolio", hint: "Holdings, risk, manual paper trading" },
  { id: "data", label: "Data", hint: "Connections, token, archive, data store" },
];

export function NavBar() {
  const page = useTerminal((s) => s.page);
  const setPage = useTerminal((s) => s.setPage);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey) return;
      const n = Number(e.key);
      if (n >= 1 && n <= NAV.length) { e.preventDefault(); setPage(NAV[n - 1].id); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setPage]);
  return (
    <nav className="navbar" aria-label="Pages" data-testid="navbar">
      {NAV.map((p, i) => (
        <button key={p.id} type="button" className={`nav-item ${page === p.id ? "on" : ""}`} aria-current={page === p.id ? "page" : undefined}
          title={`${p.hint} (Alt+${i + 1})`} onClick={() => setPage(p.id)} data-testid={`nav-${p.id}`}>
          {p.label}
        </button>
      ))}
    </nav>
  );
}

function SubTabs({ page, tabs }: { page: PageId; tabs: { id: string; label: string }[] }) {
  const cur = useTerminal((s) => s.tabs[page]) ?? tabs[0].id;
  const setPage = useTerminal((s) => s.setPage);
  return (
    <div className="subtabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.id} type="button" role="tab" aria-selected={cur === t.id} className={cur === t.id ? "on" : ""} onClick={() => setPage(page, t.id)}>{t.label}</button>
      ))}
    </div>
  );
}

function useTab(page: PageId, first: string): string {
  return useTerminal((s) => s.tabs[page]) ?? first;
}

function Box({ id, area, params }: { id: PanelId; area?: string; params?: Record<string, unknown> }) {
  return (
    <section className="pbox" style={area ? { gridArea: area } : undefined}>
      <header className="pbox-head">{PANELS[id].title}</header>
      <div className="pbox-body"><Embedded id={id} params={params} /></div>
    </section>
  );
}

// ------------------------------------------------------------------ home
const TIMEFRAMES = [{ value: "1", label: "1m" }, { value: "5", label: "5m" }, { value: "15", label: "15m" }, { value: "60", label: "1h" }, { value: "D", label: "1D" }];
const QUICK_INDICES = [["NIFTY 50", "dhan:IDX_I:13"], ["BANK NIFTY", "dhan:IDX_I:25"], ["SENSEX", "dhan:IDX_I:51"]] as const;

function SymbolSearch() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const { results } = useInstrumentSearch(q, 8);
  const pick = (key: string) => { openChart(key); setQ(""); setOpen(false); };
  return (
    <div className="sym-search">
      <input value={q} placeholder="Search a stock or index…" aria-label="Search a stock or index" data-testid="home-search"
        onChange={(e) => { setQ(e.target.value); setOpen(true); setHi(0); }} onFocus={() => setOpen(true)} onBlur={() => window.setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") setHi((h) => Math.min(h + 1, results.length - 1));
          else if (e.key === "ArrowUp") setHi((h) => Math.max(h - 1, 0));
          else if (e.key === "Enter" && results[hi]) pick(results[hi].key);
          else if (e.key === "Escape") setOpen(false);
        }} />
      {open && q.trim() && results.length > 0 && (
        <ul className="sym-results" role="listbox">
          {results.map((r, i) => (
            <li key={r.key} role="option" aria-selected={i === hi} className={i === hi ? "on" : ""} onMouseDown={() => pick(r.key)}>
              <b>{r.symbol}</b> <span className="muted">{r.name}</span> <span className="venue">{r.exchange}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function HomeBar() {
  const sel = useTerminal((s) => s.selected.A);
  const inst = useInstrument(sel);
  const q = useQuote(sel);
  const interval = useTerminal((s) => s.interval);
  const setInterval = useTerminal((s) => s.setInterval);
  const tiles = useTerminal((s) => s.tiles);
  const addTile = useTerminal((s) => s.addTile);
  const wl = usePoll(() => api<Watchlist[]>("/api/v1/watchlists"), 60_000, []);
  const [adding, setAdding] = useState("");
  const favs = (wl.data?.[0]?.keys ?? []).slice(0, 6);
  return (
    <div className="homebar">
      <SymbolSearch />
      <div className="sel-chip" title={inst?.name}>
        <b>{inst?.symbol ?? sel}</b>
        <span className="num">{q?.last !== undefined && q?.last !== null ? fmtPrice(q.last) : "-"}</span>
        {q && <Delta pct={q.change_pct} showAbs={false} />}
        {q && q.prov.status !== "LIVE" && <StatusTag status={q.prov.status} compact />}
      </div>
      <div className="quick">
        {QUICK_INDICES.map(([label, key]) => <button key={key} type="button" className={`chip ${sel === key ? "on" : ""}`} onClick={() => openChart(key)}>{label}</button>)}
        {favs.map((k) => <FavChip key={k} k={k} on={sel === k} />)}
      </div>
      <Segmented label="Timeframe" value={interval} onChange={setInterval} options={TIMEFRAMES} />
      <div className="home-tools">
        <select value={adding} aria-label="Add a tile" disabled={tiles.length >= MAX_TILES} data-testid="add-tile"
          onChange={(e) => { if (e.target.value) addTile(e.target.value); setAdding(""); }}>
          <option value="">{tiles.length >= MAX_TILES ? `Desk full (${MAX_TILES})` : `+ Add tile (${tiles.length}/${MAX_TILES})`}</option>
          {TILE_TYPES.map((t) => <option key={t} value={t}>{PANELS[t].title}</option>)}
        </select>
        <button type="button" className="btn" onClick={resetLayout}>Reset layout</button>
      </div>
    </div>
  );
}

function FavChip({ k, on }: { k: string; on: boolean }) {
  const inst = useInstrument(k);
  return <button type="button" className={`chip ${on ? "on" : ""}`} onClick={() => openChart(k)}>{inst?.symbol ?? "…"}</button>;
}

function TileDesk() {
  const tiles = useTerminal((s) => s.tiles);
  const maximized = useTerminal((s) => s.maximized);
  const interval = useTerminal((s) => s.interval);
  const { toggleTile, removeTile, swapTiles, setMaximized } = useTerminal.getState();
  const drag = useRef<string | null>(null);
  const visible = tiles.filter((t) => !t.collapsed && (!maximized || t.id === maximized));
  const folded = tiles.filter((t) => t.collapsed);
  return (
    <div className="desk-wrap">
      {folded.length > 0 && (
        <div className="tray" aria-label="Collapsed tiles">
          <span className="muted small">Collapsed:</span>
          {folded.map((t) => <button key={t.id} type="button" className="chip" onClick={() => toggleTile(t.id)} title="Expand">▸ {PANELS[t.type as PanelId]?.title ?? t.type}</button>)}
        </div>
      )}
      <div className={`desk-grid n${maximized ? 1 : visible.length}`} data-testid="tile-desk">
        {visible.map((t) => {
          const spec = PANELS[t.type as PanelId];
          if (!spec) return null;
          return (
            <section key={t.id} className={`tile-box ${drag.current === t.id ? "dragging" : ""}`} data-tile={t.type}
              onDragOver={(e) => e.preventDefault()} onDrop={() => { if (drag.current) swapTiles(drag.current, t.id); drag.current = null; }}>
              <header className="tile-head" draggable onDragStart={() => { drag.current = t.id; }} title="Drag onto another tile to swap places">
                <span className="tile-grip" aria-hidden="true">⠿</span>
                <span className="tile-title">{spec.title}</span>
                <span className="tile-btns">
                  <button type="button" className="tbtn" title="Collapse" aria-label={`Collapse ${spec.title}`} onClick={() => toggleTile(t.id)}>–</button>
                  <button type="button" className="tbtn" title={maximized ? "Restore" : "Maximise"} aria-label={`${maximized ? "Restore" : "Maximise"} ${spec.title}`}
                    onClick={() => setMaximized(maximized ? null : t.id)}>{maximized ? "❐" : "□"}</button>
                  <button type="button" className="tbtn" title="Remove" aria-label={`Remove ${spec.title}`} onClick={() => removeTile(t.id)}>×</button>
                </span>
              </header>
              <div className="tile-body"><Embedded id={t.type as PanelId} params={t.type === "chart" ? { interval } : undefined} /></div>
            </section>
          );
        })}
        {!visible.length && (
          <div className="desk-empty">
            <div className="empty-title">Your desk is empty</div>
            <div className="muted">Add up to {MAX_TILES} tiles with “+ Add tile”, or press Reset layout.</div>
          </div>
        )}
      </div>
    </div>
  );
}

function Home() {
  return <div className="page page-home"><HomeBar /><TileDesk /></div>;
}

// ------------------------------------------------------------ other pages
function Equities() {
  const tab = useTab("equities", "stock");
  return (
    <div className="page">
      <SubTabs page="equities" tabs={[{ id: "stock", label: "Stock" }, { id: "market", label: "India market" }]} />
      {tab === "stock" ? (
        <div className="grid g-equities">
          <Box id="chart" area="chart" />
          <Box id="technicals" area="tech" />
          <Box id="company" area="co" />
          <Box id="depth" area="depth" />
          <Box id="news" area="news" params={{ group: "A" }} />
          <Box id="auction" area="auct" />
        </div>
      ) : (
        <div className="grid g-market">
          <Box id="marketIN" area="ov" />
          <Box id="heatmap" area="heat" />
          <Box id="movers" area="mov" />
          <Box id="flows" area="flow" />
        </div>
      )}
    </div>
  );
}

function Options() {
  return (
    <div className="page">
      <div className="grid g-options">
        <Box id="options" area="chain" />
        <Box id="optionsAnalytics" area="pay" />
        <Box id="vol" area="vol" />
      </div>
    </div>
  );
}

function Commodities() {
  const { data } = usePoll(() => api<TickerItem[]>("/api/v1/ticker"), 5000, []);
  const rows = (data ?? []).filter((x) => x.group === "MCX" || ["BRENT", "WTI", "USD/INR", "DOLLAR IDX", "US 10Y"].includes(x.label));
  return (
    <div className="panel" data-testid="commodities-panel">
      <div className="table">
        <div className="tr thead"><span className="th">Instrument</span><span className="th r">Last</span><span className="th r">Change</span><span className="th">Source</span></div>
        {rows.map((x) => (
          <div key={x.label} className="tr" role="row" onClick={() => x.key && openChart(x.key)}>
            <span className="td"><b>{x.label}</b></span>
            <span className="td r num">{x.value.toLocaleString("en-IN", { maximumFractionDigits: 2 })}{x.unit === "%" ? "%" : ""}</span>
            <span className="td r num"><Delta pct={x.change_pct} showAbs={false} /></span>
            <span className="td small muted">{x.source} {x.status !== "LIVE" ? `· ${x.status.toLowerCase()} · ${x.asof.slice(0, 10)}` : ""}</span>
          </div>
        ))}
        {!rows.length && <div className="empty"><div className="empty-title">No commodity quotes</div><div className="empty-detail">MCX futures appear once the instrument master is loaded and the data plan covers MCX.</div></div>}
      </div>
      <div className="panel-foot"><span>MCX front-month futures (Dhan) and global end-of-day series (FRED)</span></div>
    </div>
  );
}

function Futures() {
  return (
    <div className="page">
      <div className="grid g-futures">
        <Box id="futures" area="board" />
        <section className="pbox" style={{ gridArea: "chart" }}><header className="pbox-head">Chart (link group B)</header><div className="pbox-body"><Embedded id="chart" params={{ group: "B", interval: "15" }} /></div></section>
        <section className="pbox" style={{ gridArea: "cmd" }}><header className="pbox-head">Commodities and macro futures</header><div className="pbox-body"><Commodities /></div></section>
      </div>
    </div>
  );
}

function Strategies() {
  const tab = useTab("strategies", "desk");
  return (
    <div className="page">
      <SubTabs page="strategies" tabs={[{ id: "desk", label: "Strategy desk" }, { id: "screener", label: "Screener" }, { id: "setups", label: "Set-ups near trigger" }]} />
      <div className="grid g-one">
        {tab === "desk" && <Box id="strategies" />}
        {tab === "screener" && <Box id="screener" />}
        {tab === "setups" && <Box id="opportunities" />}
      </div>
    </div>
  );
}

function Alerts() {
  return (
    <div className="page">
      <div className="grid g-alerts">
        <Box id="liveAlerts" area="feed" />
        <Box id="alerts" area="price" />
        <Box id="signals" area="rules" />
      </div>
    </div>
  );
}

function Lab() {
  const tab = useTab("lab", "live");
  const tabs = [{ id: "live", label: "Live evaluation" }, { id: "backtest", label: "Backtest" }, { id: "quant", label: "Quant lab" },
    { id: "analyst", label: "AI analyst" }, { id: "models", label: "Models (Colab)" }, { id: "tools", label: "Tick replay" }];
  const id: PanelId = ({ live: "lab", backtest: "backtest", quant: "quant", analyst: "analyst", models: "models", tools: "replay" } as Record<string, PanelId>)[tab] ?? "lab";
  return (
    <div className="page">
      <SubTabs page="lab" tabs={tabs} />
      <div className="grid g-one"><Box id={id} /></div>
    </div>
  );
}

function Economy() {
  const tab = useTab("economy", "insights");
  return (
    <div className="page">
      <SubTabs page="economy" tabs={[{ id: "insights", label: "Indicators and impact" }, { id: "macro", label: "Macro lab" }, { id: "calendar", label: "Calendar" },
        { id: "rates", label: "Rates" }, { id: "markets", label: "Global markets" }]} />
      {tab === "insights" && <div className="grid g-one"><Box id="economy" /></div>}
      {tab === "macro" && <div className="grid g-two"><Box id="macroLab" /><Box id="macro" /></div>}
      {tab === "calendar" && <div className="grid g-one"><Box id="calendar" /></div>}
      {tab === "rates" && <div className="grid g-one"><Box id="curve" /></div>}
      {tab === "markets" && <div className="grid g-two"><Box id="marketGL" /><Box id="marketUS" /></div>}
    </div>
  );
}

function Portfolio() {
  return <div className="page"><div className="grid g-three"><Box id="portfolio" /><Box id="risk" /><Box id="paper" /></div></div>;
}

function Data() {
  return <div className="page"><div className="grid g-one"><Box id="health" /></div></div>;
}

const PAGE_VIEW: Record<PageId, () => ReactNode> = {
  home: Home, equities: Equities, options: Options, futures: Futures, strategies: Strategies, alerts: Alerts, lab: Lab,
  economy: Economy, portfolio: Portfolio, data: Data,
};

export function PageView() {
  const page = useTerminal((s) => s.page);
  const View = PAGE_VIEW[page] ?? Home;
  return <main className="pages" data-page={page}><View /></main>;
}
