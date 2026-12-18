import { useState } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { api, qs } from "../api/http";
import type { MacroItem, Mover, NewsItem, SectorPerf } from "../api/types";
import { Delta, Empty, PanelHeader, Segmented, StatusTag } from "../components";
import { openChart } from "../dock";
import { usePoll } from "../hooks";
import { fmtAge, fmtClock, fmtPct, fmtPrice, fmtSigned, fmtVolume, venueOf } from "../lib/format";
import { useTerminal, type LinkGroup } from "../store";

const SENTI: Record<string, { icon: string; cls: string }> = {
  positive: { icon: "▲", cls: "up" }, negative: { icon: "▼", cls: "down" }, neutral: { icon: "■", cls: "flat" },
};

function Updated({ at, error }: { at?: number; error?: string }) {
  if (error) return <span className="warn" title={error}>{"⚠"} refresh failed - showing last data</span>;
  return <span className="muted">{at ? `updated ${fmtAge(Date.now() - at)}` : "loading…"}</span>;
}

// ------------------------------------------------------------------- News
export function NewsPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const key = useTerminal((s) => s.selected[group]);
  const mode = useTerminal((s) => s.mode);
  const [scope, setScope] = useState<"all" | "watchlist" | "instrument">("all");
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, updatedAt } = usePoll(
    () => api<NewsItem[]>(`/api/v1/news?${qs({ scope, key: scope === "instrument" ? key : undefined, limit: 60 })}`),
    30_000, [scope, key]);
  return (
    <div className="panel" data-testid="news-panel">
      <PanelHeader right={<Updated at={updatedAt} error={error} />}>
        <Segmented label="News scope" value={scope} onChange={setScope}
          options={[{ value: "all", label: "All" }, { value: "watchlist", label: "Watchlist" }, { value: "instrument", label: "Selected" }]} />
      </PanelHeader>
      <div className="notice">
        {mode === "DEMO" ? "DEMO FEED: headlines are generated from the simulated price path. Not real news."
          : "Dhan headlines: latest 50 per poll, no archive. Sentiment label is the provider's."}
      </div>
      <div className="scroll">
        {data && data.length === 0 && <Empty title="No headlines in this scope" detail={scope === "instrument" ? "Nothing for the selected instrument yet." : "If this persists, check Data admin for provider status."} />}
        {!data && error && <Empty title="News unavailable" detail={error} />}
        {data?.map((n) => {
          const s = SENTI[n.sentiment ?? ""] ?? null;
          return (
            <article key={n.id} className={`news ${open === n.id ? "open" : ""}`} onClick={() => setOpen(open === n.id ? null : n.id)}>
              <div className="news-meta">
                <span className="num">{fmtClock(n.published_at ?? n.received_at, "Asia/Kolkata")}</span>
                {s && <span className={`senti ${s.cls}`} title={`Sentiment from ${n.sentiment_source ?? "provider"}`}>{s.icon} {n.sentiment}</span>}
                {n.simulated && <StatusTag status="SIMULATED" compact />}
                {n.symbols.map((sym, i) => (
                  <button key={sym} type="button" className="chip" onClick={(e) => { e.stopPropagation(); if (n.instrument_keys[i]) openChart(n.instrument_keys[i], group); }}>
                    {sym}
                  </button>
                ))}
              </div>
              <div className="news-title">{n.title}</div>
              {open === n.id && n.summary && <div className="news-summary">{n.summary}<div className="muted">Source: {n.source}</div></div>}
            </article>
          );
        })}
      </div>
    </div>
  );
}

// ----------------------------------------------------------------- Movers
export function MoversPanel(props: IDockviewPanelProps) {
  const params = (props.params ?? {}) as { group?: LinkGroup };
  const group: LinkGroup = params.group ?? "A";
  const [cat, setCat] = useState<"gainers" | "losers" | "volume">("gainers");
  const { data, error, updatedAt } = usePoll(() => api<Mover[]>(`/api/v1/movers?${qs({ category: cat, limit: 10 })}`), 5000, [cat]);
  const status = data?.[0]?.prov.status;
  return (
    <div className="panel" data-testid="movers-panel">
      <PanelHeader right={<>{status && <StatusTag status={status} compact />}<Updated at={updatedAt} error={error} /></>}>
        <Segmented label="Mover category" value={cat} onChange={setCat}
          options={[{ value: "gainers", label: "Gainers" }, { value: "losers", label: "Losers" }, { value: "volume", label: "Volume" }]} />
      </PanelHeader>
      <div className="table">
        <div className="tr thead"><span className="th">Symbol</span><span className="th r">Last</span><span className="th r">Chg %</span><span className="th r">Volume</span></div>
        {data?.map((m) => (
          <div key={m.key} className="tr" role="row" onClick={() => openChart(m.key, group)}>
            <span className="td sym-cell" title={m.name}><b>{m.symbol}</b><span className="venue">{venueOf(m.key)}</span></span>
            <span className="td r num">{fmtPrice(m.last)}</span>
            <span className="td r num"><Delta pct={m.change_pct} showAbs={false} /></span>
            <span className="td r num">{fmtVolume(m.volume)}</span>
          </div>
        ))}
        {data && data.length === 0 && <Empty title="No movers" detail="The provider returned no rows. Data admin shows credentials, entitlement and errors." />}
      </div>
      <div className="panel-foot"><span className="muted">{data?.[0]?.prov.note ?? "Universe: NIFTY 50 (live) / curated large caps (demo)"}</span></div>
    </div>
  );
}

// ---------------------------------------------------------------- Heatmap
function heat(pct: number | null): string {
  if (pct === null) return "var(--panel-2)";
  const a = Math.min(1, Math.abs(pct) / 2.5) * 0.7 + 0.12;
  return pct >= 0 ? `rgb(from var(--green) r g b / ${a.toFixed(2)})` : `rgb(from var(--rose) r g b / ${a.toFixed(2)})`;
}

export function HeatmapPanel() {
  const { data, error, updatedAt } = usePoll(() => api<SectorPerf[]>("/api/v1/sectors"), 5000, []);
  const status = data?.[0]?.prov.status;
  return (
    <div className="panel" data-testid="heatmap-panel">
      <PanelHeader right={<>{status && <StatusTag status={status} compact />}<Updated at={updatedAt} error={error} /></>} />
      <div className="heatmap">
        {data?.map((s) => (
          <div key={s.sector} className="tile" style={{ flexGrow: Math.max(1, s.weight), background: heat(s.change_pct) }}
            title={`${s.sector}: ${fmtPct(s.change_pct)} (size-weighted), coverage ${s.covered}/${s.members}. Leaders: ${s.leaders.join(", ")}`}>
            <div className="tile-name">{s.sector}</div>
            <div className="tile-pct num"><Delta pct={s.change_pct} showAbs={false} /></div>
            <div className="tile-meta">{s.covered}/{s.members} · {s.leaders.slice(0, 2).join(" ")}</div>
          </div>
        ))}
        {!data && error && <Empty title="Sector data unavailable" detail={error} />}
      </div>
      <div className="panel-foot"><span className="muted">{data?.[0]?.prov.note ?? ""}</span></div>
    </div>
  );
}

// ------------------------------------------------------------------ Macro
export function MacroPanel() {
  const { data, error, updatedAt } = usePoll(() => api<MacroItem[]>("/api/v1/macro"), 15_000, []);
  return (
    <div className="panel" data-testid="macro-panel">
      <PanelHeader right={<Updated at={updatedAt} error={error} />} />
      <div className="table macro">
        {data?.filter((m) => m.value !== null || m.prov.status !== "UNAVAILABLE").map((m) => (
          <div key={m.id} className="tr" title={m.source_note ?? undefined}>
            <span className="td">{m.label}</span>
            <span className="td r num">{m.value === null ? "N/A" : `${fmtPrice(m.value, "USD")}${m.unit === "%" ? "%" : ""}`}</span>
            <span className="td r num muted">{m.value === null || m.unit === "%" ? "" : m.unit}</span>
            <span className="td r num">{m.change === null || m.change === undefined ? "" : fmtSigned(m.change, m.unit === "%" ? 2 : 2)}</span>
            <span className="td r"><StatusTag status={m.prov.status} note={m.prov.note} compact /></span>
          </div>
        ))}
      </div>
      <div className="panel-foot"><span className="muted">{data?.[0]?.source_note ?? ""}</span></div>
    </div>
  );
}
