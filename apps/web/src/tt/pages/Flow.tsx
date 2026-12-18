// AI Workflow Studio: home (templates, saved workflows, recent runs, published signals), data dashboard, and the editor.
import { useEffect, useState } from "react";
import { LineChart, dm, usePoll } from "../deriv";
import { go } from "../ui";
import { Editor } from "../flow/Editor";
import { ago, api, fmtVal, useFlow, type Template, type WorkerStatus, type WorkflowMeta } from "../flow/api";
import "../flow/flow.css";

export default function Flow({ sub, arg }: { sub: string; arg?: string }) {
  const catalog = useFlow((s) => s.catalog);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { useFlow.getState().loadCatalog().catch((e) => setErr((e as Error).message)); }, []);
  if (err) return <div className="empty">Could not load the AI Workflow catalog ({err}). Is the gateway running the latest code?</div>;
  if (!catalog) return <div className="empty">Loading AI Workflow…</div>;
  if (sub === "w" && arg) return <Editor key={`w${arg}`} wid={arg} template={null} />;
  if (sub === "t" && arg) return <Editor key={`t${arg}`} wid={null} template={arg} />;
  if (sub === "new") return <Editor key="new" wid={null} template={null} />;
  if (sub === "data") return <DataDashboard />;
  return <Home />;
}

const TAG_COLORS: Record<string, string> = { backtest: "#f43f5e", factor: "#60a5fa", ml: "#22c55e", nn: "#fb923c", cv: "#facc15", nlp: "#fbbf24", options: "#a78bfa", live: "#2dd4bf", rules: "#22d3ee" };

function Home() {
  const [tpls, setTpls] = useState<Template[]>([]);
  const [mine, setMine] = useState<WorkflowMeta[] | null>(null);
  const runs = usePoll<{ id: string; wid: string | null; status: string; started: number; ms: number | null; error: string | null }[]>("/api/v1/flow/runs", 5000).data;
  const pub = usePoll<{ name: string; created: number; horizon: number; n: number; metrics: Record<string, number | null> | null; model?: string }[]>("/api/v1/flow/published", 15000).data;
  const worker = usePoll<WorkerStatus>("/api/v1/flow/worker", 4000).data;
  const catalog = useFlow((s) => s.catalog)!;
  const reload = () => api<WorkflowMeta[]>("/workflows").then(setMine).catch(() => setMine([]));
  useEffect(() => { api<Template[]>("/templates").then(setTpls).catch(() => setTpls([])); reload(); }, []);
  const del = async (w: WorkflowMeta) => { if (confirm(`Delete “${w.name}”?`)) { await api(`/workflows/${encodeURIComponent(w.id)}`, "DELETE"); reload(); } };
  const nameOf = (wid: string | null) => mine?.find((m) => m.id === wid)?.name ?? (wid ? wid : "unsaved workflow");
  return (
    <div className="fhome">
      <div className="fhero">
        <div>
          <h1>AI Workflow Studio</h1>
          <p>Build quant research the way you would sketch it: drag data, features, targets, models, neural networks, pretrained vision and language models, signals and backtests onto a canvas, wire them together and run. Every node shows its own results. Unchanged steps come back from cache, so you can iterate quickly.</p>
          <div className="fhero-cta">
            <button className="fed-run" onClick={() => go("#/flow/new")}>＋ New blank workflow</button>
            <button className="iconbtn" onClick={() => go("#/flow/data")}>🗄 Explore the data</button>
            <span className={`pill ${worker?.state === "ready" || worker?.state === "busy" ? "ok" : worker?.state === "failed" ? "bad" : ""}`}>
              <span className="dot" />Engine {worker?.state ?? "…"}{worker?.libs?.torch ? " · PyTorch ✓" : ""}{worker?.libs?.transformers ? " · transformers ✓" : ""}
            </span>
            {worker?.state === "stopped" && <button className="chip" onClick={() => api("/worker/start", "POST")} title="Pre-load the ML engine so the first run starts immediately">Warm up engine</button>}
          </div>
        </div>
        <div className="fhero-stats">
          <div><b>{catalog.nodes.length}</b><span>node types</span></div>
          <div><b>{catalog.categories.length}</b><span>categories</span></div>
          <div><b>13</b><span>ML algorithms</span></div>
          <div><b>{catalog.nodes.filter((n) => n.cat === "cv" || n.cat === "nlp").length}</b><span>pretrained CV / NLP nodes</span></div>
        </div>
      </div>

      <div className="banner" style={{ marginTop: 10 }}>Research on stored historical data and the live board, paper only. Nothing here can place an order. Backtests use today's stock list (survivorship bias) and long-only books mostly earn market beta: judge alpha, not raw return.</div>

      <h2 className="fh2">Start from a template</h2>
      <div className="ftpls">
        {tpls.map((t) => (
          <button key={t.id} className="ftpl" onClick={() => go(`#/flow/t/${t.id}`)}>
            <div className="ftpl-graph">{t.graph.nodes.slice(0, 9).map((n) => {
              const sp = useFlow.getState().spec[n.type];
              const c = sp ? useFlow.getState().cat[sp.cat] : undefined;
              return <span key={n.id} style={{ background: c?.color ?? "#64748b" }} title={sp?.label}>{sp?.icon || c?.icon}</span>;
            })}{t.graph.nodes.length > 9 && <small>+{t.graph.nodes.length - 9}</small>}</div>
            <b>{t.name}</b>
            <p>{t.desc}</p>
            <div className="ftpl-foot">
              {t.tags.map((g) => <span key={g} className="tag" style={{ color: TAG_COLORS[g], background: `${TAG_COLORS[g] ?? "#94a3b8"}22` }}>{g}</span>)}
              <span className="note" style={{ marginLeft: "auto" }}>{t.graph.nodes.length} nodes · ~{t.minutes < 1 ? `${Math.max(1, Math.round(t.minutes * 60))} s` : `${t.minutes} min`}</span>
            </div>
          </button>
        ))}
      </div>

      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card">
          <h3>My workflows <small>{mine?.length ?? "…"}</small></h3>
          {mine && !mine.length && <div className="empty">No saved workflows yet. Open a template, change it and press Save.</div>}
          <table className="dt sm"><tbody>{(mine ?? []).map((w) => (
            <tr key={w.id} onClick={() => go(`#/flow/w/${encodeURIComponent(w.id)}`)}>
              <td><b className="strong">{w.name}</b>{w.desc && <div className="note">{w.desc.slice(0, 90)}</div>}</td>
              <td className="r muted">{w.nodes} nodes</td><td className="r muted">{ago(w.updated)}</td>
              <td className="r"><button className="chip" onClick={(e) => { e.stopPropagation(); del(w); }}>delete</button></td>
            </tr>))}</tbody></table>
        </div>
        <div className="card">
          <h3>Recent runs <small>this session</small></h3>
          {runs && !runs.length && <div className="empty">No runs yet.</div>}
          <table className="dt sm"><tbody>{(runs ?? []).slice(0, 12).map((r) => (
            <tr key={r.id} onClick={() => r.wid && go(`#/flow/w/${encodeURIComponent(r.wid)}`)}>
              <td><span className={`tag ${r.status === "done" ? "up" : r.status === "error" ? "dn" : ""}`}>{r.status}</span></td>
              <td>{nameOf(r.wid)}{r.error && <div className="note dn">{r.error.slice(0, 80)}</div>}</td>
              <td className="r muted">{r.ms != null ? `${(r.ms / 1000).toFixed(1)} s` : "…"}</td><td className="r muted">{ago(r.started)}</td>
            </tr>))}</tbody></table>
        </div>
      </div>

      <div className="card" style={{ marginTop: 10 }}>
        <h3>Published model signals <small>workflows → Agentic Recommendations</small></h3>
        {pub && !pub.length && <div className="empty">Nothing published yet. Add an “Publish to recommendations” node after a model to send its latest scores to the recommendation desk.</div>}
        <table className="dt sm"><thead>{pub && pub.length > 0 && <tr><th>Name</th><th>Model</th><th className="r">Horizon</th><th className="r">Stocks</th><th className="r">OOS AUC</th><th className="r">OOS IC</th><th className="r">Published</th></tr>}</thead>
          <tbody>{(pub ?? []).map((p) => (
            <tr key={p.name}><td><b className="strong">{p.name}</b></td><td className="muted">{p.model ?? "—"}</td><td className="r">{p.horizon} d</td><td className="r">{p.n}</td>
              <td className="r num">{fmtVal(p.metrics?.auc ?? null, "f3")}</td><td className="r num">{fmtVal(p.metrics?.ic ?? null, "f3")}</td><td className="r muted">{ago(p.created)}</td></tr>))}</tbody></table>
      </div>

      <h2 className="fh2">What you can build</h2>
      <div className="fcats">
        {catalog.categories.map((c) => {
          const items = catalog.nodes.filter((n) => n.cat === c.id);
          return (
            <div key={c.id} className="fcat" style={{ ["--c" as string]: c.color }}>
              <b><span>{c.icon}</span>{c.label}<small>{items.length}</small></b>
              <p>{items.map((n) => n.label).join(" · ")}</p>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ data dashboard
type DS = {
  id: string; name: string; kind?: string; freq?: string; available: boolean; instruments?: number; stocks?: number; indices?: number; fno?: number;
  first?: string; last?: string; rows?: number; bytes?: number; file?: string; updated?: number | null; source?: string; notes?: string;
  fields?: string[]; categories?: [string, number][]; sentiments?: [string, number][]; items?: { name: string; n: number; horizon: number; created: number }[];
};
type Preview = { sym?: string; symbols?: string[]; bars?: number; first?: string; last?: string; pts?: [number, number][]; vol?: [number, number][]; jumps_40pct?: number; columns: string[]; rows: unknown[][] };

function DataDashboard() {
  const [ds, setDs] = useState<DS[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pick, setPick] = useState<string>("hist3y");
  const [sym, setSym] = useState<string>("");
  const [pv, setPv] = useState<Preview | null>(null);
  const [pvErr, setPvErr] = useState<string | null>(null);
  useEffect(() => { api<DS[]>("/datasets").then(setDs).catch((e) => setErr((e as Error).message)); }, []);
  useEffect(() => {
    if (!["hist3y", "long", "intra", "news"].includes(pick)) { setPv(null); return; }
    setPvErr(null);
    api<Preview>(`/dataset?id=${pick}${sym ? `&sym=${encodeURIComponent(sym)}` : ""}`).then(setPv).catch((e) => { setPv(null); setPvErr((e as Error).message); });
  }, [pick, sym]);
  const total = (ds ?? []).filter((d) => d.available).reduce((a, d) => a + (d.rows ?? 0), 0);
  return (
    <div className="fhome">
      <div className="h1">
        <button className="iconbtn" onClick={() => go("#/flow")}>←</button>
        <h1>Data available to play with</h1>
        <span className="sub">{ds ? `${ds.filter((d) => d.available).length} datasets · ${total.toLocaleString("en-IN")} rows` : "loading…"}</span>
        <button className="fed-run" style={{ marginLeft: "auto" }} onClick={() => go("#/flow/new")}>＋ Build a workflow on it</button>
      </div>
      {err && <div className="banner">Could not read the datasets: {err}</div>}
      <div className="fds">
        {(ds ?? []).map((d) => (
          <button key={d.id} className={`fdsc card ${pick === d.id ? "on" : ""} ${d.available ? "" : "off"}`} onClick={() => { setPick(d.id); setSym(""); }}>
            <h3>{d.name}<span className={`tag ${d.available ? "up" : "dn"}`}>{d.available ? (d.freq ?? "ready") : "missing"}</span></h3>
            {d.available ? (
              <div className="fdsc-grid">
                {d.instruments != null && <div><span>Instruments</span><b>{d.instruments.toLocaleString("en-IN")}</b></div>}
                {d.stocks != null && <div><span>Stocks</span><b>{d.stocks}</b></div>}
                {d.rows != null && <div><span>Rows</span><b>{d.rows.toLocaleString("en-IN")}</b></div>}
                {d.first && <div><span>From</span><b>{d.first}</b></div>}
                {d.last && <div><span>To</span><b>{d.last}</b></div>}
                {d.bytes != null && <div><span>Size</span><b>{(d.bytes / 1e6).toFixed(1)} MB</b></div>}
                {d.updated ? <div><span>Updated</span><b>{ago(d.updated)}</b></div> : null}
              </div>
            ) : null}
            <p className="note">{d.notes}</p>
            {d.source && <p className="note" style={{ opacity: 0.8 }}>Source: {d.source}</p>}
            {d.fields && d.fields.length > 0 && <div className="chips">{d.fields.slice(0, 14).map((f) => <span key={f} className="chip">{f}</span>)}</div>}
            {d.categories && <div className="fdsc-bars">{d.categories.slice(0, 6).map(([c, n]) => <div key={c}><span>{c}</span><i style={{ width: `${(100 * n) / Math.max(...d.categories!.map((x) => x[1]))}%` }} /><b>{n}</b></div>)}</div>}
            {d.sentiments && <div className="chips" style={{ marginTop: 4 }}>{d.sentiments.map(([s, n]) => <span key={s} className={`tag ${/pos/i.test(s) ? "up" : /neg/i.test(s) ? "dn" : ""}`}>{s} {n}</span>)}</div>}
            {d.items && d.items.length > 0 && <div className="note">{d.items.map((i) => `${i.name} (${i.n})`).join(" · ")}</div>}
          </button>
        ))}
      </div>
      {pv && pick !== "news" && (
        <div className="card" style={{ marginTop: 10 }}>
          <h3>
            <span>{pv.sym} · {pv.bars?.toLocaleString("en-IN")} bars · {pv.first} → {pv.last}</span>
            <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
              {pv.jumps_40pct ? <span className="tag dn" title="Overnight moves above 40% in the last 400 bars: usually splits or bonuses (use adjust = auto)">{pv.jumps_40pct} jump{pv.jumps_40pct > 1 ? "s" : ""} &gt; 40%</span> : null}
              <input className="finput" list="pv_syms" placeholder="symbol…" style={{ width: 160 }} onKeyDown={(e) => { if (e.key === "Enter") setSym((e.target as HTMLInputElement).value.toUpperCase()); }}
                onChange={(e) => { const v = e.target.value.toUpperCase(); if (pv.symbols?.includes(v)) setSym(v); }} />
              <datalist id="pv_syms">{(pv.symbols ?? []).slice(0, 2000).map((s) => <option key={s} value={s} />)}</datalist>
            </span>
          </h3>
          {pv.pts && <LineChart series={[{ pts: pv.pts, color: "#60a5fa", label: "close (raw)", area: true, fmt: (v) => v.toFixed(2) }]} h={220} xfmt={(x) => dm(x)} />}
          <div className="ftable" style={{ maxHeight: 260, marginTop: 6 }}>
            <table className="dt sm sticky"><thead><tr>{pv.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{pv.rows.map((r, i) => <tr key={i}>{r.map((x, j) => <td key={j} className={j ? "r num" : ""}>{typeof x === "number" ? fmtVal(x) : String(x)}</td>)}</tr>)}</tbody></table>
          </div>
        </div>
      )}
      {pv && pick === "news" && (
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Latest headlines <small>{pv.rows.length}</small></h3>
          <div className="ftable" style={{ maxHeight: 420 }}>
            <table className="dt sm sticky"><thead><tr>{pv.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{pv.rows.map((r, i) => <tr key={i}>{r.map((x, j) => <td key={j} className={j === 3 ? (/pos/i.test(String(x)) ? "up" : /neg/i.test(String(x)) ? "dn" : "") : ""} style={j === 4 ? { whiteSpace: "normal" } : undefined}>{String(x)}</td>)}</tr>)}</tbody></table>
          </div>
        </div>
      )}
      {pvErr && <div className="banner">Preview unavailable: {pvErr}</div>}
      <div className="card" style={{ marginTop: 10 }}>
        <h3>How the data reaches a workflow</h3>
        <ul className="note fhelp">
          <li><b>Daily prices</b> node → a panel of dates × stocks (open, high, low, close, volume) from either the 3-year cache or the since-2010 export, with NIFTY and India VIX attached as the market benchmark.</li>
          <li><b>Corporate actions</b>: raw Dhan prices are not split-adjusted. “Auto” scales them with Yahoo total-return factors when cached and repairs split/bonus jumps otherwise.</li>
          <li><b>News headlines</b> node → a table; FinBERT / zero-shot / embedding nodes score it, “News → panel” aligns it to sessions (after 15:30 IST counts for the next day).</li>
          <li><b>Live board snapshot</b> node → today's cross-section from the Dhan Pro feed (RVOL, RSI, VWAP distance, gap, 52-week position) for screeners.</li>
          <li>Everything is read from local files by a separate engine process with no broker credentials.</li>
        </ul>
      </div>
    </div>
  );
}
