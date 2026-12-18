import { useEffect, useMemo, useState } from "react";
import { api, post } from "../api/http";
import { market } from "../api/sockets";
import type { Instrument, ProviderHealth, Sessions, TokenStatus } from "../api/types";
import { Segmented } from "../components";
import { focusPanel, openChart, resetLayout, type PanelId } from "../dock";
import { useInstrumentSearch, useNow, usePoll } from "../hooks";
import { fmtAge, fmtClock, venueOf } from "../lib/format";
import { useTerminal, type PageId } from "../store";

// ------------------------------------------------------------- preferences
function Prefs() {
  const [open, setOpen] = useState(false);
  const root = document.documentElement;
  const [density, setDensity] = useState(root.dataset.density ?? "normal");
  const [palette, setPaletteMode] = useState(root.dataset.palette ?? "standard");
  const apply = (d: string, p: string) => {
    root.dataset.density = d;
    root.dataset.palette = p;
    localStorage.setItem("nexus.prefs", JSON.stringify({ density: d, palette: p, theme: root.dataset.theme ?? "light" }));
    setDensity(d);
    setPaletteMode(p);
  };
  const theme = root.dataset.theme ?? "light";
  const setTheme = (t: string) => {
    localStorage.setItem("nexus.prefs", JSON.stringify({ density, palette, theme: t }));
    location.reload();                                  // charts read their colours when created
  };
  return (
    <div className="prefs">
      <button type="button" className="icon-btn" aria-expanded={open} aria-label="Display preferences" title="Display preferences" onClick={() => setOpen(!open)}>{"⚙"}</button>
      {open && (
        <div className="prefs-pop" role="dialog" aria-label="Display preferences">
          <div className="muted small">Theme</div>
          <Segmented label="Theme" value={theme} onChange={setTheme} options={[{ value: "light", label: "Bright" }, { value: "dark", label: "Dark" }]} />
          <div className="muted small">Density</div>
          <Segmented label="Density" value={density} onChange={(d) => apply(d, palette)}
            options={[{ value: "compact", label: "Compact" }, { value: "normal", label: "Normal" }, { value: "comfortable", label: "Comfortable" }]} />
          <div className="muted small">Up/down colours</div>
          <Segmented label="Palette" value={palette} onChange={(p) => apply(density, p)}
            options={[{ value: "standard", label: "Green / rose" }, { value: "cvd", label: "Blue / orange (CVD)" }]} />
          <div className="muted small">Charts pick up colours when reopened.</div>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------- India / USA
const MARKETS = [
  { id: "IN", label: "India", panel: "marketIN" as PanelId, chart: "dhan:IDX_I:13" },
  { id: "US", label: "USA", panel: "marketUS" as PanelId, chart: "dhan:INX_EQ:10000025" },
  { id: "GL", label: "Global", panel: "marketGL" as PanelId, chart: null },
];
function MarketSwitch() {
  const selected = useTerminal((s) => s.selected.A);
  const current = selected.includes(":INX_EQ:") ? "US" : selected.startsWith("dhan:") ? "IN" : "GL";
  return (
    <div className="market-switch" role="group" aria-label="Market">
      {MARKETS.map((m) => (
        <button key={m.id} type="button" className={`${current === m.id ? "on" : ""} ${m.id === "IN" ? "in" : ""}`} aria-pressed={current === m.id}
          title={`${m.label}: overview and chart`}
          onClick={() => { if (m.chart) useTerminal.getState().select("A", m.chart); focusPanel(m.panel); }}>
          {m.label}
        </button>
      ))}
    </div>
  );
}

// ------------------------------------------------------------ Dhan login
/** Connection pill + a dialog to paste a new token. Normally nobody needs it: the backend renews the
 * token by itself. Values typed here go only to the local backend (127.0.0.1) and are never shown again. */
function DhanLogin({ rejected, notConfigured, hours, token, onSaved }: {
  rejected: boolean; notConfigured: boolean; hours: number | null; token: TokenStatus | null; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [tok, setTok] = useState("");
  const [pin, setPin] = useState("");
  const [seed, setSeed] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const bad = rejected || notConfigured;
  const failing = !bad && !!token?.last_error && hours !== null && hours < 3;
  const label = notConfigured ? "Connect Dhan" : rejected ? "Dhan login needed - click to fix" : failing ? `Token ${hours!.toFixed(1)} h left - renew failing`
    : "Dhan connected";
  const title = token?.expires_at ? `Token valid until ${new Date(token.expires_at).toLocaleString()}. Renewed automatically before it expires`
    + (token.last_success ? ` (last: ${token.last_method}, ${new Date(token.last_success).toLocaleString()})` : "") + "." : "Dhan connection";
  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      await post("/api/v1/auth/credentials", { access_token: tok.trim() || null, pin: pin.trim() || null, totp_secret: seed.trim() || null });
      setTok(""); setPin(""); setSeed("");
      setMsg({ ok: true, text: "Saved and verified with Dhan. Live data resumes within a few seconds." });
      onSaved();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally { setBusy(false); }
  };
  return (
    <>
      <button type="button" className={`badge ${bad ? "bad pulse" : failing ? "warn" : "ok"}`} title={title} onClick={() => setOpen(true)} data-testid="dhan-login">
        {bad ? "⚠ " : "● "}{label}
      </button>
      {open && (
        <div className="palette-backdrop" onMouseDown={() => setOpen(false)}>
          <div className="login-dialog" role="dialog" aria-label="Dhan connection" onMouseDown={(e) => e.stopPropagation()}>
            <h3>Dhan connection</h3>
            {token?.expires_at && !bad && <p className="muted">Token valid until <b>{new Date(token.expires_at).toLocaleString()}</b>. The terminal renews it by itself
              when less than {token.renews_when_hours_left} h are left - you do not need to do anything.</p>}
            {bad && <p className="login-alert">Dhan is not accepting the current token, so live prices are paused. Paste a new one below - it takes effect immediately, no restart.</p>}
            {token?.last_error && <p className="muted small">Last renewal attempt: {token.last_error}</p>}
            <label className="login-field">New access token <span className="muted small">(web.dhan.co → My Profile → DhanHQ Trading APIs → Generate token)</span>
              <textarea rows={3} value={tok} onChange={(e) => setTok(e.target.value)} placeholder="eyJ…" spellCheck={false} autoComplete="off" /></label>
            <details className="login-more" open={!token?.can_generate_after_expiry && bad}>
              <summary>Never do this again: let the terminal log in by itself {token?.can_generate_after_expiry ? "(already set up)" : "(optional, one-time)"}</summary>
              <ol className="small">
                <li>On web.dhan.co → DhanHQ Trading APIs choose <b>Setup TOTP</b>. Under the QR code Dhan shows a text key - copy it (also scan the QR with your authenticator app and confirm one code, as Dhan asks).</li>
                <li>Paste that key and your 4-6 digit Dhan PIN here. They are saved only in the local <code>.env</code> on this PC.</li>
              </ol>
              <div className="login-row">
                <label className="login-field">Dhan PIN<input type="password" inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} autoComplete="off" /></label>
                <label className="login-field grow">TOTP key<input type="password" value={seed} onChange={(e) => setSeed(e.target.value)} autoComplete="off" spellCheck={false} /></label>
              </div>
            </details>
            {msg && <p className={msg.ok ? "login-ok" : "login-alert"}>{msg.text}</p>}
            <div className="login-actions">
              <button type="button" className="btn" onClick={() => setOpen(false)}>Close</button>
              <button type="button" className="btn primary" disabled={busy || (!tok.trim() && !(pin.trim() && seed.trim()))} onClick={save}>{busy ? "Checking with Dhan…" : "Save"}</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------ top bar
function Clock({ tz, label, state, now }: { tz: string; label: string; state?: string; now: number }) {
  const open = state === "OPEN";
  return (
    <div className="clock" title={`${label} session: ${state ?? "unknown"} (holiday calendar not loaded)`}>
      <span className="clock-label">{label}</span>
      <span className="num">{fmtClock(new Date(now).toISOString(), tz, true)}</span>
      {state && <span className={`session ${open ? "open" : ""}`}>{open ? "● " : ""}{state.replace("_", " ")}</span>}
    </div>
  );
}

export function TopBar() {
  const now = useNow(1000);
  const mode = useTerminal((s) => s.mode);
  const ws = useTerminal((s) => s.ws);
  const setPalette = useTerminal((s) => s.setPalette);
  const sessions = usePoll(() => api<Sessions>("/api/v1/sessions"), 15_000, []);
  const health = usePoll(() => api<ProviderHealth>("/api/v1/providers/health"), 10_000, []);
  const exp = health.data?.provider.token_expires_at;
  const hours = exp ? (Date.parse(exp) - now) / 3.6e6 : null;
  const sim = sessions.data?.simulated_clock;
  return (
    <header className="topbar">
      <div className="brand" aria-label="NEXUS TERMINAL"><span className="mark">N</span>NEXUS<span className="slash">/</span>TERMINAL</div>
      <MarketSwitch />
      <button type="button" className="search" onClick={() => setPalette(true)} data-testid="open-palette">
        <span aria-hidden="true">{"⌕"}</span> Search securities, commands, news… <kbd>Ctrl K</kbd>
      </button>
      <div className="clocks">
        <Clock tz="Asia/Kolkata" label="IST · NSE" state={sessions.data?.IN.state} now={now} />
        <Clock tz="America/New_York" label="ET · US" state={sessions.data?.US.state} now={now} />
        {sim && <div className="clock sim" title="Demo market replays the previous trading day on a simulated clock">
          <span className="clock-label">SIM</span><span className="num">{fmtClock(sim.IN, "Asia/Kolkata")} IST</span></div>}
      </div>
      <div className="mode-badges">
        <Prefs />
        {mode === "LIVE_READ_ONLY" && health.data && (
          <DhanLogin rejected={!!health.data.provider.auth_failed || (hours !== null && hours <= 0)}
            notConfigured={health.data.provider.configured === false} hours={hours} token={health.data.token ?? null} onSaved={health.refresh} />)}
        <span className={`badge ${mode === "DEMO" ? "sim" : "live"}`} data-testid="mode-badge">
          {mode === "DEMO" ? "DEMO · SIMULATED DATA" : mode === "LIVE_READ_ONLY" ? "LIVE · READ-ONLY" : "…"}
        </span>
        <span className={`dot ${ws}`} title={`Market stream: ${ws}`} />
      </div>
    </header>
  );
}

// --------------------------------------------------------------- status bar
export function StatusBar() {
  const now = useNow(1000);
  const ws = useTerminal((s) => s.ws);
  const last = useTerminal((s) => s.lastQuoteAt);
  const mode = useTerminal((s) => s.mode);
  const health = usePoll(() => api<ProviderHealth>("/api/v1/providers/health"), 5000, []);
  const daily = (health.data?.provider.rate_limits as { daily?: { data?: { used: number; budget: number } } } | null | undefined)?.daily?.data;
  return (
    <footer className="statusbar">
      <span className={`dot ${ws}`} /> <span>stream {ws}</span>
      <span>last tick {last ? fmtAge(now - last) : "-"}</span>
      <span>{market.activeCount()} subscriptions</span>
      <span>provider {health.data?.provider.provider ?? "…"}{health.data?.hub.last_error ? ` · ${health.data.hub.last_error}` : ""}</span>
      {daily && <span>data quota {daily.used.toLocaleString()}/{daily.budget.toLocaleString()}</span>}
      <span>catalog {health.data?.catalog.instruments.toLocaleString() ?? "…"}</span>
      <span>storage {health.data?.storage.bytes ? `${Math.round(health.data.storage.bytes / 1024)} KB` : "sqlite"}</span>
      <span className="grow" />
      <span className={mode === "DEMO" ? "sim-note" : ""}>{mode === "DEMO" ? "All prices, news and alerts are SIMULATED" : "Read-only: no order endpoints are reachable"}</span>
    </footer>
  );
}

// ---------------------------------------------------------- command palette
const go = (page: PageId, tab?: string) => () => useTerminal.getState().setPage(page, tab);
const COMMANDS: { cmd: string; hint: string; panel?: PanelId; action?: () => void }[] = [
  { cmd: "HOME", hint: "Home desk (up to 6 tiles)", action: go("home") },
  { cmd: "EQUITIES", hint: "Equities page: chart, technicals, company, depth, news", action: go("equities", "stock") },
  { cmd: "OPTIONS", hint: "Options page: chain, payoff builder, volatility cockpit", action: go("options") },
  { cmd: "FUTURES", hint: "Futures page: index futures, basis, commodities", panel: "futures" },
  { cmd: "STRATEGIES", hint: "Strategy desk: buckets, live paper P&L, allocator", action: go("strategies", "desk") },
  { cmd: "LIVE", hint: "Live alerts with analyst notes", panel: "liveAlerts" },
  { cmd: "LAB", hint: "Research lab: live evaluation and learning", panel: "lab" },
  { cmd: "ECONOMY", hint: "Economic indicators with market-impact notes", panel: "economy" },
  { cmd: "SETUPS", hint: "Set-ups close to a strategy trigger", panel: "opportunities" },
  { cmd: "VOL", hint: "Options volatility cockpit (IV vs forecast)", panel: "vol" },
  { cmd: "MODELS", hint: "Model registry from the Colab engine", panel: "models" },
  { cmd: "CHART", hint: "Focus the chart", panel: "chart" }, { cmd: "NEWS", hint: "News for the selected stock", panel: "news" },
  { cmd: "ALERTS", hint: "Alerts page: live feed, price alerts, rules", panel: "alerts" }, { cmd: "MOVERS", hint: "Top movers", panel: "movers" },
  { cmd: "HEATMAP", hint: "Sector heatmap", panel: "heatmap" }, { cmd: "MACRO", hint: "Global macro", panel: "macro" },
  { cmd: "WATCHLIST", hint: "Watchlist", panel: "watchlist" }, { cmd: "ADMIN", hint: "Data administration / provider health", panel: "health" },
  { cmd: "PAYOFF", hint: "Options analytics / strategy payoff", panel: "optionsAnalytics" },
  { cmd: "DEPTH", hint: "Market depth ladder, microstructure metrics, slippage", panel: "depth" },
  { cmd: "SCREENER", hint: "Filter the curated universes", panel: "screener" },
  { cmd: "COMPANY", hint: "Company snapshot for the selected instrument", panel: "company" },
  { cmd: "TECHNICALS", hint: "Local vs Dhan indicator values", panel: "technicals" },
  { cmd: "AUCTION", hint: "Closing auction monitor: IEP, imbalance, indicative index closes", panel: "auction" },
  { cmd: "MACROLAB", hint: "Macro Lab: FRED/ALFRED series, YoY, vintages", panel: "macroLab" },
  { cmd: "CALENDAR", hint: "Economic calendar", panel: "calendar" },
  { cmd: "CURVE", hint: "Fixed income: Treasury curve, India 10-year", panel: "curve" },
  { cmd: "INDIA", hint: "India market overview", panel: "marketIN" }, { cmd: "USA", hint: "US market overview (global input)", panel: "marketUS" },
  { cmd: "GLOBAL", hint: "Global assets overview", panel: "marketGL" },
  { cmd: "FLOWS", hint: "Institutional holding changes (FII/DII)", panel: "flows" },
  { cmd: "REPLAY", hint: "Record watchlist ticks locally and replay them", panel: "replay" },
  { cmd: "PORTFOLIO", hint: "Manual portfolios and the read-only broker view", panel: "portfolio" },
  { cmd: "RISK", hint: "Portfolio VaR / ES, contributions and stress scenarios", panel: "risk" },
  { cmd: "QUANT", hint: "Correlation, PCA and cointegration of watchlist stocks", panel: "quant" },
  { cmd: "BACKTEST", hint: "Backtest a rule strategy on the selected instrument", panel: "backtest" },
  { cmd: "PAPER", hint: "Manual paper trading (simulated fills, no broker) and journal", panel: "paper" },
  { cmd: "SIGNALS", hint: "Indicator, news and data-health signal rules", panel: "signals" },
  { cmd: "ANALYST", hint: "AI research analyst (opt-in, read-only tools)", panel: "analyst" },
  { cmd: "RESET LAYOUT", hint: "Restore the default home desk", action: resetLayout },
  { cmd: "HELP", hint: "Keyboard shortcuts and syntax" },
];
const RECENT_KEY = "nexus.palette.recent";
const ORDER_WORDS = /^(BUY|SELL|ORDER|SHORT|COVER|EXIT|SQUARE)\b/i;

/** Owns the Ctrl+K / Esc shortcuts. The dialog mounts only while open, so each opening starts empty. */
export function CommandPalette() {
  const open = useTerminal((s) => s.paletteOpen);
  const setOpen = useTerminal((s) => s.setPalette);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen(!useTerminal.getState().paletteOpen); }
      else if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setOpen]);
  return open ? <PaletteDialog /> : null;
}

function PaletteDialog() {
  const setOpen = useTerminal((s) => s.setPalette);
  const select = useTerminal((s) => s.select);
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const { results } = useInstrumentSearch(q.toUpperCase().startsWith("HELP") ? "" : q, 8);
  const recent: Instrument[] = useMemo(() => {
    try { return JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]"); } catch { return []; }
  }, []);
  const upper = q.trim().toUpperCase();
  const cmds = upper ? COMMANDS.filter((c) => c.cmd.startsWith(upper.split(" ")[0]) || c.cmd.includes(upper)) : COMMANDS.slice(0, 4);
  const insts = q.trim() ? results : recent;
  const orderAttempt = ORDER_WORDS.test(upper);
  type Item = { kind: "cmd"; c: (typeof COMMANDS)[number] } | { kind: "inst"; i: Instrument };
  // An exact command name ranks first, so instrument results arriving later cannot move the highlight off it.
  const exact = cmds.filter((c) => c.cmd === upper), others = cmds.filter((c) => c.cmd !== upper);
  const items: Item[] = orderAttempt ? [] : [...exact.map((c) => ({ kind: "cmd", c }) as Item),
    ...insts.map((i) => ({ kind: "inst", i }) as Item), ...others.map((c) => ({ kind: "cmd", c }) as Item)];
  const run = (it: Item | undefined) => {
    if (!it) return;
    if (it.kind === "inst") {
      select("A", it.i.key);
      useTerminal.getState().remember([it.i]);
      localStorage.setItem(RECENT_KEY, JSON.stringify([it.i, ...recent.filter((r) => r.key !== it.i.key)].slice(0, 8)));
      openChart(it.i.key);
      setOpen(false);
    } else if (it.c.cmd === "HELP") {
      setQ("HELP");
    } else {
      it.c.action?.();
      if (it.c.panel) focusPanel(it.c.panel);
      setOpen(false);
    }
  };
  return (
    <div className="palette-backdrop" onMouseDown={() => setOpen(false)}>
      <div className="palette" role="dialog" aria-label="Command palette" onMouseDown={(e) => e.stopPropagation()} data-testid="palette">
        <input autoFocus value={q} placeholder="RELIANCE NSE · AAPL US · CHART · NEWS · ALERTS · HELP" aria-label="Command or instrument"
          onChange={(e) => { setQ(e.target.value); setIdx(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(items.length - 1, i + 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
            else if (e.key === "Enter") run(items[idx]);
          }} />
        {orderAttempt && <div className="palette-warn">Order entry is not available: NEXUS TERMINAL is read-only in this build. Commands never place trades.</div>}
        {upper === "HELP" ? (
          <div className="palette-help">
            <p><kbd>Ctrl K</kbd> open/close palette · <kbd>{"↑↓"}</kbd> move · <kbd>Enter</kbd> run · <kbd>Esc</kbd> close</p>
            <p>Instruments: <code>RELIANCE</code>, <code>TCS NSE</code>, <code>AAPL US</code>, <code>NIFTY INDEX</code> - selects into link group A and focuses the chart.</p>
            <p>Commands: {COMMANDS.map((c) => c.cmd).join(" · ")}</p>
            <p>Watchlist: <kbd>{"↑↓"}</kbd> select, <kbd>Del</kbd> remove. Panels: drag tabs to dock, drag edges to resize; layout is saved automatically.</p>
          </div>
        ) : (
          <ul className="palette-list" role="listbox">
            {!q.trim() && recent.length > 0 && <li className="palette-sec">Recent</li>}
            {items.map((it, i) => (
              <li key={it.kind === "inst" ? it.i.key : it.c.cmd} role="option" aria-selected={i === idx} className={i === idx ? "on" : ""}
                onMouseEnter={() => setIdx(i)} onMouseDown={() => run(it)}>
                {it.kind === "inst" ? (
                  <><b>{it.i.symbol}</b><span className="venue">{venueOf(it.i.key)}</span><span className="muted">{it.i.name}</span></>
                ) : (
                  <><span className="cmd">{it.c.cmd}</span><span className="muted">{it.c.hint}</span></>
                )}
              </li>
            ))}
            {q.trim() && items.length === 0 && !orderAttempt && <li className="muted">No matches</li>}
          </ul>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------- toasts
export function Toasts() {
  const toasts = useTerminal((s) => s.toasts);
  const dismiss = useTerminal((s) => s.dismiss);
  useEffect(() => {
    if (!toasts.length) return;
    const t = window.setTimeout(() => dismiss(toasts[0].id), toasts[0].kind === "alert" ? 12_000 : 6000);
    return () => window.clearTimeout(t);
  }, [toasts, dismiss]);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`} role={t.kind === "error" ? "alert" : "status"} onClick={() => dismiss(t.id)}>
          <b>{t.title}</b>{t.body && <div>{t.body}</div>}
        </div>
      ))}
    </div>
  );
}
