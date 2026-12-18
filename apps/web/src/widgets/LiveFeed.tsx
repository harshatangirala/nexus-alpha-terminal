import { useEffect, useMemo, useRef, useState } from "react";
import { api, qs } from "../api/http";
import type { LiveAlert } from "../api/types";
import { Empty, PanelHeader, Segmented } from "../components";
import { openChart } from "../dock";
import { fmtClock } from "../lib/format";

const CATS: { value: string; label: string; match: (c: string) => boolean }[] = [
  { value: "all", label: "All", match: () => true },
  { value: "volume", label: "Volume", match: (c) => c === "volume_spike" },
  { value: "price", label: "Price", match: (c) => c === "price_shock" || c === "breakout" || c === "high_52w" || c === "low_52w" },
  { value: "indicator", label: "Indicators", match: (c) => c === "indicator" || c === "trend" },
  { value: "news", label: "News", match: (c) => c === "news" },
  { value: "strategy", label: "Strategies", match: (c) => c === "strategy" },
];
const LABEL: Record<string, string> = {
  volume_spike: "VOLUME", price_shock: "SHOCK", indicator: "INDICATOR", breakout: "BREAKOUT", high_52w: "52W HIGH", low_52w: "52W LOW",
  trend: "TREND", news: "NEWS", strategy: "STRATEGY",
};

/** Polls new alerts incrementally (ids only grow) and keeps the newest 500. */
export function useLiveAlerts(ms = 3000): { alerts: LiveAlert[]; error: string | null } {
  const [alerts, setAlerts] = useState<LiveAlert[]>([]);
  const [error, setError] = useState<string | null>(null);
  const last = useRef(0);
  useEffect(() => {
    let alive = true;
    const pull = async () => {
      try {
        const r = await api<{ alerts: LiveAlert[]; last_id: number }>(`/api/v1/live-alerts?${qs({ after: last.current, limit: 300 })}`);
        if (!alive) return;
        if (r.alerts.length) {
          last.current = Math.max(last.current, r.last_id);
          setAlerts((cur) => [...r.alerts, ...cur].slice(0, 500));
          window.dispatchEvent(new CustomEvent("nexus-live-alerts", { detail: r.alerts }));
        }
        setError(null);
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : String(e));
      }
    };
    pull();
    const id = window.setInterval(pull, ms);
    return () => { alive = false; window.clearInterval(id); };
  }, [ms]);
  return { alerts, error };
}

function AlertCard({ a, compact }: { a: LiveAlert; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const dir = a.direction === 1 ? "up" : a.direction === -1 ? "down" : "";
  return (
    <article className={`lalert sev${a.severity} ${dir}`} data-category={a.category}>
      <div className="lalert-head" onClick={() => setOpen(!open)} role="button" aria-expanded={open}>
        <span className="lalert-time num">{fmtClock(a.ts, "Asia/Kolkata")}</span>
        <span className={`lalert-cat c-${a.category}`}>{LABEL[a.category] ?? a.category.toUpperCase()}</span>
        {a.bucket && <span className={`bucket b-${a.bucket}`}>{a.bucket}</span>}
        <span className="lalert-title">{dir === "up" ? "▲ " : dir === "down" ? "▼ " : ""}{a.title}</span>
        {a.key && <button type="button" className="btn tiny" onClick={(e) => { e.stopPropagation(); openChart(a.key!); }}>Chart</button>}
      </div>
      {(open || (!compact && a.severity >= 3)) && <div className="lalert-note">{a.note.split("\n").map((l, i) => <div key={i}>{l}</div>)}</div>}
    </article>
  );
}

export function LiveAlertsPanel(props: { params?: { compact?: boolean } }) {
  const compact = !!props.params?.compact;
  const { alerts, error } = useLiveAlerts();
  const [cat, setCat] = useState("all");
  const [minSev, setMinSev] = useState<"1" | "2" | "3">(compact ? "2" : "1");
  const [sym, setSym] = useState("");
  const [desk, setDesk] = useState(() => localStorage.getItem("nexus.alerts.desktop") === "1");
  const shown = useMemo(() => {
    const m = CATS.find((c) => c.value === cat) ?? CATS[0];
    const s = sym.trim().toUpperCase();
    return alerts.filter((a) => m.match(a.category) && a.severity >= Number(minSev) && (!s || (a.symbol ?? "").toUpperCase().includes(s)));
  }, [alerts, cat, minSev, sym]);
  useEffect(() => {
    if (!desk || compact) return;
    const on = (e: Event) => {
      for (const a of (e as CustomEvent<LiveAlert[]>).detail.filter((x) => x.severity >= 2).slice(0, 3)) {
        try { new Notification(`NEXUS: ${a.title}`, { body: a.note.split("\n")[0] }); } catch { /* blocked */ }
      }
    };
    window.addEventListener("nexus-live-alerts", on);
    return () => window.removeEventListener("nexus-live-alerts", on);
  }, [desk, compact]);
  const toggleDesk = async () => {
    if (!desk && "Notification" in window && Notification.permission !== "granted") await Notification.requestPermission();
    const v = !desk;
    setDesk(v);
    localStorage.setItem("nexus.alerts.desktop", v ? "1" : "0");
  };
  return (
    <div className="panel" data-testid={compact ? "live-alerts-mini" : "live-alerts-panel"}>
      <PanelHeader title={compact ? undefined : "Live alerts"} right={<span className="muted small">{error ? `error: ${error}` : `${alerts.length} recent`}</span>}>
        {!compact && <Segmented label="Category" value={cat} onChange={setCat} options={CATS.map((c) => ({ value: c.value, label: c.label }))} />}
        <Segmented label="Minimum severity" value={minSev} onChange={setMinSev} options={[{ value: "1", label: "All" }, { value: "2", label: "Notable" }, { value: "3", label: "Major" }]} />
        {!compact && <input className="filter" placeholder="Symbol" value={sym} onChange={(e) => setSym(e.target.value)} aria-label="Filter by symbol" />}
        {!compact && <button type="button" className={`btn ${desk ? "primary" : ""}`} onClick={toggleDesk} title="Browser notifications for notable alerts">{desk ? "Desktop alerts on" : "Desktop alerts off"}</button>}
      </PanelHeader>
      <div className="lfeed">
        {shown.slice(0, compact ? 40 : 300).map((a) => <AlertCard key={a.id} a={a} compact={compact} />)}
        {!shown.length && <Empty title="No alerts yet" detail="Volume bursts, price shocks, indicator events, 52-week highs, news and strategy activity appear here as they happen (intraday scans run on every completed 5-minute bar)." />}
      </div>
      <div className="panel-foot"><span>Analyst notes are computed from data (trend, regime, base rates after costs). They describe; they do not recommend.</span></div>
    </div>
  );
}

export function LiveAlertsMini() {
  return <LiveAlertsPanel params={{ compact: true }} />;
}
