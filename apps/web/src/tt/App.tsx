import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { board, connect, usePrefs, useTT } from "./data";
import { ChartDrawer } from "./Chart";
import { Chg, go, openChart } from "./ui";
import { Home } from "./pages/Home";
import { Stocks } from "./pages/Stocks";
import { Indices, IndexDetail } from "./pages/Indices";
import { NotifyControls, Scanner, Watchlists } from "./pages/Scan";
import { Heatmap } from "./pages/Heatmap";
import { Futures, FutureDetail, INDEX_FUTS } from "./pages/Futures";
import { OptionChain, Options } from "./pages/Options";
import { Master, popOutMaster } from "./pages/Master";
import { BUCKET_LABEL, breadth, bucketRows, LISTS, pct, px, stocks } from "./util";

const Flow = lazy(() => import("./pages/Flow"));   // AI Workflow Studio (React Flow) loads on first visit
const Recs = lazy(() => import("./pages/Recs"));   // Agentic recommendations (research / paper only)
const Cio = lazy(() => import("./pages/Cio"));     // CIO desk: attribution, thesis book, allocator, hedge lab (research only)

function useHash(): string {
  const [h, setH] = useState(location.hash || "#/");
  useEffect(() => {
    const f = () => { setH(location.hash || "#/"); document.querySelector(".main")?.scrollTo(0, 0); };
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return h;
}

export function TTApp() {
  const ready = useTT((s) => s.ready);
  const pinned = usePrefs((s) => s.pinned);
  const [open, setOpen] = useState(false);
  const hash = useHash();
  useEffect(() => { connect(); }, []);
  useEffect(() => { setOpen(false); }, [hash]);
  const parts = hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  let page: React.ReactNode;
  if (parts[0] === "master") page = <Master tab={parts[1] || "fund"} />;   // independent of the board stream
  else if (parts[0] === "flow") page = <Suspense fallback={<div className="empty">Loading AI Workflow…</div>}><Flow sub={parts[1] || ""} arg={parts[2]} /></Suspense>;
  else if (parts[0] === "recs") page = <Suspense fallback={<div className="empty">Loading recommendations…</div>}><Recs tab={parts[1] || "overview"} /></Suspense>;
  else if (parts[0] === "cio") page = <Suspense fallback={<div className="empty">Loading the CIO desk…</div>}><Cio tab={parts[1] || "thesis"} /></Suspense>;
  else if (!ready) page = <Loading />;
  else if (parts[0] === "stocks") page = <Stocks bucket={parts[1] || "ALL"} />;
  else if (parts[0] === "indices") page = <Indices group={parts[1] || "all"} family={parts[2]} />;
  else if (parts[0] === "index") page = <IndexDetail id={parts[1]} />;
  else if (parts[0] === "scanner") page = <Scanner />;
  else if (parts[0] === "watchlists") page = <Watchlists id={parts[1]} />;
  else if (parts[0] === "heatmap") page = <Heatmap />;
  else if (parts[0] === "futures") page = <Futures tab={parts[1] || "all"} />;
  else if (parts[0] === "future" && parts[1]) page = <FutureDetail und={parts[1]} />;
  else if (parts[0] === "options" && parts[1]) page = <OptionChain key={parts[1]} sym={parts[1]} exp={parts[2] || undefined} />;
  else if (parts[0] === "options") page = <Options />;
  else page = <Home />;
  const showMenu = pinned || open;
  return (
    <div className="app">
      <TopBar onMenu={() => (pinned ? usePrefs.getState().set({ pinned: false }) : setOpen(!open))} menuOpen={showMenu} />
      <div className="body" style={{ gridTemplateColumns: pinned ? "auto 1fr" : "1fr" }}>
        {showMenu && <Menu hash={hash} overlay={!pinned} close={() => setOpen(false)} />}
        <main className="main">{page}</main>
      </div>
      <StatusBar />
      <Toasts />
      <ChartDrawer />
    </div>
  );
}

function Loading() {
  const st = useTT((s) => s.status);
  const conn = useTT((s) => s.conn);
  return (
    <div className="loading">
      <div>
        <div className="logo" style={{ width: 46, height: 46, margin: "0 auto 14px", borderRadius: 13 }} />
        <h2 style={{ color: "var(--strong)", margin: 0 }}>Tangirala Terminal</h2>
        <p>{conn === "connecting" ? "Connecting to the local gateway…" : conn === "offline" ? "Gateway offline. Is the terminal running on 127.0.0.1:8730?" : st ? `Building the universe (${st.state})…` : "Reconnecting…"}</p>
      </div>
    </div>
  );
}

function TopBar({ onMenu, menuOpen }: { onMenu: () => void; menuOpen: boolean }) {
  useTT((s) => s.tick);
  const conn = useTT((s) => s.conn);
  const status = useTT((s) => s.status);
  const ready = useTT((s) => s.ready);
  const alertTick = useTT((s) => s.alertTick);
  const sound = usePrefs((s) => s.sound);
  const seen = useRef(0);
  const [, force] = useState(0);
  const unseen = board.alerts.filter((a) => a.id > seen.current && a.sev >= 2).length;
  const tape = ["nifty-50", "sensex", "nifty-bank", "nifty-fin-service", "nifty-it", "nifty-midcap-150", "nifty-smlcap-250", "nifty-microcap250", "india-vix", "nifty-alpha-50", "nifty200momentm30"];
  const marketOpen = status?.market_open;
  void alertTick;
  return (
    <header className="topbar">
      <button className="hamb" onClick={onMenu} aria-label="Menu" aria-expanded={menuOpen} title="Menu">☰</button>
      <a className="brand" href="#/">
        <span className="logo" />
        <span><b>Tangirala Terminal</b><small>NSE live · every index, every constituent</small></span>
      </a>
      {ready && <Search />}
      <button className="topfeat" title="AI Workflow Studio: drag-and-drop backtests, ML, neural networks, pretrained CV and NLP" onClick={() => go("#/flow")}>⚡ AI Workflow</button>
      <button className="topfeat alt" title="Agentic recommendations: what to buy or sell, how much, futures and option strategies with probabilities, news and risk (research / paper, not advice)" onClick={() => go("#/recs/overview")}>🎯 Recommendations</button>
      <button className="chip on" style={{ whiteSpace: "nowrap" }} title="Master AI: the paper multi-agent fund (Shift-click opens its own window)"
        onClick={(e) => (e.shiftKey ? popOutMaster() : go("#/master/fund"))}>🧠 Master AI</button>
      <button className="chip" style={{ whiteSpace: "nowrap" }} title="CIO desk: thesis book, decision attribution, overlap allocator, hedge lab, data recall, stop lab, vol surface (research / paper)"
        onClick={() => go("#/cio/thesis")}>🏛 CIO Desk</button>
      <div className="tape">
        {ready && tape.map((id) => {
          const ix = board.indexById.get(id);
          const r = board.indexRow.get(id);
          if (!ix || !r) return null;
          return (
            <button key={id} onClick={() => go(`#/index/${id}`)} title={ix.long}>
              <span className="n">{ix.name.replace("NIFTY ", "").replace("NIFTY", "")}</span>
              <span className="num strong">{px(r.last)}</span>
              <Chg v={r.chg} />
            </button>
          );
        })}
      </div>
      <span className={`pill ${marketOpen ? "ok" : marketOpen == null ? "" : "warn"}`} title="NSE regular session 09:15–15:30 IST"><span className="dot" />{marketOpen == null ? "Market …" : marketOpen ? "Market open" : "Market closed"}</span>
      <span className={`pill ${conn === "live" ? "ok" : conn === "offline" ? "bad" : "warn"}`} title="Browser ↔ gateway stream"><span className="dot" />{conn === "live" ? "Live" : conn}</span>
      <button className={`iconbtn ${unseen ? "on" : ""}`} title="Alerts" onClick={() => { seen.current = board.alerts.at(-1)?.id ?? 0; force((x) => x + 1); go("#/scanner"); }}>
        🔔 {unseen > 0 && <span className="badge">{unseen > 99 ? "99+" : unseen}</span>}
      </button>
      <button className="iconbtn" title={sound ? "Alert sound on" : "Alert sound off"} onClick={() => usePrefs.getState().set({ sound: !sound })}>{sound ? "🔊" : "🔇"}</button>
      <Clock />
    </header>
  );
}

function Clock() {
  const [t, setT] = useState(() => new Date());
  useEffect(() => { const id = window.setInterval(() => setT(new Date()), 1000); return () => window.clearInterval(id); }, []);
  return <span className="num muted" title="India Standard Time">{t.toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false })} IST</span>;
}

function Search() {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const [focus, setFocus] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (e.key === "/" && (e.target as HTMLElement)?.tagName !== "INPUT") { e.preventDefault(); ref.current?.focus(); }
    };
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  }, []);
  const res = useMemo(() => {
    const n = q.trim().toUpperCase();
    if (!n) return [];
    const out: { label: string; sub: string; act: () => void; score: number }[] = [];
    for (const r of stocks()) {
      const s = r.sym === n ? 0 : r.sym.startsWith(n) ? 1 : r.name.toUpperCase().startsWith(n) ? 2 : r.sym.includes(n) ? 3 : r.name.toUpperCase().includes(n) ? 4 : -1;
      if (s >= 0) out.push({ label: r.sym, sub: `${r.name} · ${BUCKET_LABEL[r.bucket] ?? ""}`, act: () => openChart(r.key), score: s });
    }
    for (const i of board.indices) {
      const nm = `${i.name} ${i.long}`.toUpperCase();
      const s = i.name === n ? 0 : nm.includes(n) ? 2.5 : -1;
      if (s >= 0) out.push({ label: i.long, sub: `Index · ${board.groups.find((g) => g.id === i.group)?.label ?? ""}`, act: () => go(`#/index/${i.id}`), score: s });
    }
    for (const [und, l] of board.futByUnd) {
      const nm = `${und} ${board.byKey.get(l[0]?.spot ?? "")?.name ?? ""}`.toUpperCase();
      const s = und === n ? 0.5 : und.startsWith(n) ? 1.5 : nm.includes(n) ? 3.5 : -1;
      if (s < 0) continue;
      out.push({ label: `${und} options`, sub: "Option chain & volatility smile", act: () => go(`#/options/${und}`), score: s + 0.1 });
      out.push({ label: `${und} futures`, sub: `Futures · ${l.length} months`, act: () => go(`#/future/${und}`), score: s + 0.2 });
    }
    return out.sort((a, b) => a.score - b.score).slice(0, 14);
  }, [q]);
  const run = (k: number) => { res[k]?.act(); setQ(""); ref.current?.blur(); };
  return (
    <div className="search">
      <input ref={ref} value={q} placeholder="Search stock, index, futures or options  ( / )" onChange={(e) => { setQ(e.target.value); setSel(0); }}
        onFocus={() => setFocus(true)} onBlur={() => window.setTimeout(() => setFocus(false), 150)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { setSel((s) => Math.min(res.length - 1, s + 1)); e.preventDefault(); }
          else if (e.key === "ArrowUp") { setSel((s) => Math.max(0, s - 1)); e.preventDefault(); }
          else if (e.key === "Enter") run(sel);
          else if (e.key === "Escape") { setQ(""); ref.current?.blur(); }
        }} />
      {focus && res.length > 0 && (
        <div className="res">
          {res.map((x, k) => (
            <button key={k} className={k === sel ? "sel" : ""} onMouseDown={() => run(k)}>
              <b className="strong">{x.label}</b><span className="muted" style={{ fontSize: 11.5 }}>{x.sub}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function Menu({ hash, overlay, close }: { hash: string; overlay: boolean; close: () => void }) {
  useTT((s) => s.tick);
  const pinned = usePrefs((s) => s.pinned);
  const all = stocks();
  const A = ({ to, children, sub, right }: { to: string; children: React.ReactNode; sub?: boolean; right?: React.ReactNode }) => (
    <a href={to} className={`${hash === to ? "act" : ""} ${sub ? "sub" : ""}`}>{children}{right != null && <span className="c">{right}</span>}</a>
  );
  const chgOf = (b: string) => { const br = breadth(bucketRows(b)); return br.avg != null ? <span className={br.avg >= 0 ? "up" : "dn"}>{pct(br.avg, 1)}</span> : null; };
  const fams = [...new Set(board.indices.filter((i) => i.group === "strategy").map((i) => i.family ?? "Other"))];
  return (
    <>
      {overlay && <div className="scrim" style={{ zIndex: 45 }} onClick={close} />}
      <nav className={`menu ${overlay ? "overlay" : ""}`} aria-label="Main menu">
        <h5>Terminal <button className="chip" style={{ padding: "0 7px" }} onClick={() => usePrefs.getState().set({ pinned: !pinned })}>{pinned ? "unpin" : "pin"}</button></h5>
        <A to="#/">🏠 Home</A>
        <A to="#/flow">⚡ AI Workflow Studio</A>
        <A to="#/flow/data" sub>Data explorer</A>
        <A to="#/flow/new" sub>New workflow</A>
        <A to="#/recs/overview">🎯 Agentic recommendations</A>
        <A to="#/recs/stocks" sub>Stocks · buy / sell</A>
        <A to="#/recs/options" sub>Futures & options strategies</A>
        <A to="#/recs/risk" sub>Risk management</A>
        <A to="#/recs/track" sub>Track record</A>
        <A to="#/master/fund">🧠 Master AI · paper fund</A>
        <A to="#/cio/thesis">🏛 CIO desk</A>
        <A to="#/cio/attribution" sub>Decision attribution</A>
        <A to="#/cio/allocation" sub>Overlap allocator</A>
        <A to="#/cio/hedge" sub>Hedge lab</A>
        <A to="#/cio/surface" sub>Vol surface & pricer</A>
        <A to="#/cio/roadmap" sub>48-idea triage</A>
        <A to="#/scanner" right={board.alerts.length || undefined}>⚡ Live scanner</A>
        <A to="#/watchlists">👁 Auto watchlists</A>
        <A to="#/heatmap">▦ Heatmap</A>
        <h5>Derivatives</h5>
        <A to="#/futures/all" right={board.futs.length || undefined}>📈 Futures</A>
        <A to="#/futures/index" sub>Index futures</A>
        <A to="#/futures/stock" sub>Stock futures</A>
        <A to="#/options">🧮 Options · chains & smiles</A>
        {INDEX_FUTS.slice(0, 3).concat(["SENSEX"]).map((u) => <A key={u} to={`#/options/${u}`} sub>{u} option chain</A>)}
        <h5>Stocks by size</h5>
        <A to="#/stocks/ALL" right={chgOf("ALL")}>All 750 (Total Market)</A>
        <A to="#/stocks/LARGE" sub right={chgOf("LARGE")}>Large cap · Nifty 100</A>
        <A to="#/stocks/MID" sub right={chgOf("MID")}>Mid cap · Midcap 150</A>
        <A to="#/stocks/SMALL" sub right={chgOf("SMALL")}>Small cap · Smallcap 250</A>
        <A to="#/stocks/MICRO" sub right={chgOf("MICRO")}>Micro cap · Microcap 250</A>
        <A to="#/stocks/OTHER" sub>Other index members</A>
        <h5>NSE indices <span>{board.indices.length}</span></h5>
        <A to="#/indices/all">All indices</A>
        {board.groups.map((g) => (
          <div key={g.id}>
            <A to={`#/indices/${g.id}`} sub right={board.indices.filter((i) => i.group === g.id).length}>{g.label}</A>
            {g.id === "strategy" && fams.map((f) => (
              <A key={f} to={`#/indices/strategy/${encodeURIComponent(f)}`} sub right={board.indices.filter((i) => i.group === "strategy" && (i.family ?? "Other") === f).length}>
                <span style={{ paddingLeft: 12 }}>{f}</span></A>
            ))}
          </div>
        ))}
        <h5>Watchlists</h5>
        <A to="#/watchlists/mine" right={usePrefs.getState().watch.length}>★ My watchlist</A>
        {LISTS.slice(0, 8).map((l) => <A key={l.id} to={`#/watchlists/${l.id}`} sub right={l.pick(all).length}>{l.label}</A>)}
        <h5>Alerts</h5>
        <div className="set"><NotifyControls /></div>
      </nav>
    </>
  );
}

function StatusBar() {
  const st = useTT((s) => s.status);
  const conn = useTT((s) => s.conn);
  useTT((s) => s.tick);
  const all = stocks();
  const priced = all.filter((r) => r.last != null).length;
  const b = breadth(all);
  const seed = st?.seed;
  return (
    <footer className="statusbar">
      <span>Source <b>Dhan Pro · NSE live feed</b></span>
      <span>Stream <b>{conn}</b></span>
      <span>Priced <b>{priced}/{all.length}</b> stocks · <b>{board.indexRow.size}</b> indices</span>
      <span>Breadth <b className="up">{b.adv}↑</b> <b className="dn">{b.dec}↓</b></span>
      {seed && <span>History <b>{seed.ctx_done}/{seed.ctx_total}</b> daily · <b>{seed.bars_done}/{seed.bars_total}</b> intraday{seed.finished ? " ✓" : "…"}</span>}
      {st && <span>Scan <b>{st.scan_ms} ms</b></span>}
      <span>Alerts today <b>{board.alerts.length}</b></span>
      <span style={{ marginLeft: "auto" }}>Read-only · no orders · alerts are not advice</span>
    </footer>
  );
}

function Toasts() {
  const toasts = useTT((s) => s.toasts);
  useEffect(() => {
    if (!toasts.length) return;
    const id = window.setTimeout(() => useTT.setState((s) => ({ toasts: s.toasts.slice(0, -1) })), 7000);
    return () => window.clearTimeout(id);
  }, [toasts]);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((a) => (
        <div key={a.id} className={`toast ${a.dir > 0 ? "up" : a.dir < 0 ? "dn" : ""} s${a.sev}`} onClick={() => { openChart(a.key); useTT.getState().dismiss(a.id); }}>
          <button className="x" onClick={(e) => { e.stopPropagation(); useTT.getState().dismiss(a.id); }}>✕</button>
          <b>{a.dir > 0 ? "▲" : a.dir < 0 ? "▼" : "●"} {a.title}</b>
          <span>{a.detail}</span>
        </div>
      ))}
    </div>
  );
}
