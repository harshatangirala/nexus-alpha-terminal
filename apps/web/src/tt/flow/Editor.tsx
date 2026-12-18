// AI Workflow Studio editor: palette (drag nodes in), canvas (React Flow), inspector (settings / results / logs), run control.
// Guided building: a "+" after every loose end (none after result steps), a "+" on empty inputs, a next-step menu with
// recommendations, a coach line, numbered run order and a run-order strip (logic in guide.ts).
import { Fragment, createContext, memo, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  Background, Controls, Handle, MiniMap, Position, ReactFlow, ReactFlowProvider, addEdge, useEdgesState, useNodesState, useReactFlow,
  type Connection, type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { usePoll } from "../deriv";
import { go } from "../ui";
import {
  api, defaultsOf, fmtVal, useFlow, visible, type GEdge, type GNode, type Graph, type NodeRun, type NodeSpec, type Param, type RunView,
  type Port, type Template, type WorkerStatus,
} from "./api";
import { analyse, coach, insertionEdge, isResult, placeMenu, suggestFeed, suggestNext, type CoachAction, type LNode, type Rect } from "./guide";
import { Views } from "./views";

type FData = { type: string; params: Record<string, unknown>; label?: string };
type FNode = Node<FData, "f">;
type Snap = { nodes: FNode[]; edges: Edge[] };
type PlusSide = "in" | "out";
interface GuideCtxT {
  step: Record<string, number>; ends: Set<string>; missing: Record<string, Port[]>;
  onPlus: (id: string, side: PlusSide, port: string | null, el: HTMLElement) => void;
}
const GuideCtx = createContext<GuideCtxT | null>(null);
type MenuState = { id: string | null; side: PlusSide | "start"; port: string | null; x: number; y: number; h: number };
const toL = (n: FNode): LNode => ({ id: n.id, type: n.data.type, params: n.data.params, x: n.position.x, y: n.position.y, label: n.data.label });

const LIB_NAME: Record<string, string> = { torch: "PyTorch", torchvision: "torchvision", transformers: "transformers", lightgbm: "LightGBM", xgboost: "XGBoost", sklearn: "scikit-learn" };
const FALLBACK_FIELDS = ["close", "open", "high", "low", "volume", "ret_1", "ret_5", "ret_20", "ret_60", "vol_20", "rsi", "macd_hist", "adx", "score", "label"];

// ------------------------------------------------------------------ graph <-> React Flow
export function toFlow(g: Graph, spec: Record<string, NodeSpec>, portColor: (t: string) => string): Snap {
  const nodes: FNode[] = g.nodes.filter((n) => spec[n.type]).map((n) => ({
    id: n.id, type: "f", position: n.position ?? { x: 0, y: 0 },
    data: { type: n.type, params: { ...defaultsOf(spec[n.type]), ...(n.params ?? {}) }, label: n.label },
  }));
  const types = new Map(nodes.map((n) => [n.id, n.data.type]));
  const edges: Edge[] = g.edges.filter((e) => types.has(e.source) && types.has(e.target)).map((e) => {
    const t = spec[types.get(e.source)!].outputs.find((o) => o.id === (e.sourceHandle || "out"))?.type ?? "panel";
    return { id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle || "out", targetHandle: e.targetHandle || "in", style: { stroke: portColor(t), strokeWidth: 2 } };
  });
  return { nodes, edges };
}

export function toGraph(nodes: FNode[], edges: Edge[]): Graph {
  return {
    nodes: nodes.map((n): GNode => ({ id: n.id, type: n.data.type, position: { x: Math.round(n.position.x), y: Math.round(n.position.y) }, params: n.data.params, ...(n.data.label ? { label: n.data.label } : {}) })),
    edges: edges.map((e): GEdge => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? "out", targetHandle: e.targetHandle ?? "in" })),
  };
}

const uid = (type: string) => `${(type.split(".")[1] ?? "n").replace(/[^a-z0-9]/g, "").slice(0, 5)}_${Math.random().toString(36).slice(2, 6)}`;
const slug = (s: string) => (s.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 44) || "workflow");

function ancestors(id: string, edges: Edge[]): Set<string> {
  const up = new Map<string, string[]>();
  for (const e of edges) up.set(e.target, [...(up.get(e.target) ?? []), e.source]);
  const out = new Set<string>();
  const st = [id];
  while (st.length) { const u = st.pop()!; if (out.has(u)) continue; out.add(u); st.push(...(up.get(u) ?? [])); }
  return out;
}

function autoLayout(nodes: FNode[], edges: Edge[]): FNode[] {
  const ins = new Map<string, string[]>();
  for (const e of edges) ins.set(e.target, [...(ins.get(e.target) ?? []), e.source]);
  const depth = new Map<string, number>();
  const d = (u: string, seen = new Set<string>()): number => {
    if (depth.has(u)) return depth.get(u)!;
    if (seen.has(u)) return 0;
    seen.add(u);
    const v = Math.max(-1, ...(ins.get(u) ?? []).map((s) => d(s, seen))) + 1;
    depth.set(u, v);
    return v;
  };
  nodes.forEach((n) => d(n.id));
  const cols = new Map<number, FNode[]>();
  for (const n of nodes) cols.set(depth.get(n.id)!, [...(cols.get(depth.get(n.id)!) ?? []), n]);
  const pos = new Map<string, { x: number; y: number }>();
  for (const [c, list] of cols) {
    list.sort((a, b) => a.position.y - b.position.y);
    list.forEach((n, i) => pos.set(n.id, { x: c * 270, y: (i - (list.length - 1) / 2) * 150 }));
  }
  return nodes.map((n) => ({ ...n, position: pos.get(n.id) ?? n.position }));
}

// ------------------------------------------------------------------ node component
const StatusIcon = ({ r }: { r?: NodeRun }) => {
  if (!r) return null;
  const m: Record<string, [string, string]> = { running: ["◌", "running"], done: ["✓", "done"], cached: ["⚡", "from cache (inputs unchanged)"], error: ["✕", "error"], skipped: ["⏸", "skipped: an upstream node failed"] };
  const [ic, t] = m[r.status] ?? ["", ""];
  return <span className={`fn-st ${r.status}`} title={t}>{ic}</span>;
};

const FlowNode = memo(function FlowNode({ id, data, selected }: NodeProps<FNode>) {
  const spec = useFlow((s) => s.spec[data.type]);
  const cat = useFlow((s) => s.cat[spec?.cat ?? ""]);
  const ports = useFlow((s) => s.catalog?.ports);
  const r = useFlow((s) => s.nodes[id]);
  const g = useContext(GuideCtx);
  if (!spec) return <div className="fnode error">unknown node {data.type}</div>;
  const n = Math.max(spec.inputs.length, spec.outputs.length, 1);
  const top = (k: number, len: number) => (len === 1 ? 26 : 26 + k * 18);
  const preview = spec.params.filter((p) => visible(p, data.params) && !["rules", "text", "symbols"].includes(p.type)).slice(0, 2)
    .map((p) => `${p.label}: ${short(data.params[p.id], p)}`).join(" · ");
  const result = isResult(spec);
  const stepNo = g?.step[id];
  const miss = g?.missing[id] ?? [];
  const outMid = spec.outputs.length ? (top(0, spec.outputs.length) + top(spec.outputs.length - 1, spec.outputs.length)) / 2 : 26;
  const plus = (side: PlusSide, port: string | null) => (e: React.MouseEvent<HTMLButtonElement>) => { e.stopPropagation(); g?.onPlus(id, side, port, e.currentTarget); };
  return (
    <div className={`fnode ${r?.status ?? ""} ${selected ? "sel" : ""} ${result ? "result" : ""}`} style={{ ["--c" as string]: cat?.color ?? "#94a3b8", minHeight: 30 + n * 18 + 22 }}>
      {stepNo != null && <span className={`fn-step ${r?.status ?? ""}`} title={`Step ${stepNo}: the engine runs the steps one at a time in this order`}>{stepNo}</span>}
      <div className="fn-head">
        <span className="fn-ic">{spec.icon || cat?.icon}</span>
        <b title={spec.desc}>{data.label || spec.label}</b>
        {result && <span className="fn-flag" title="Output step: shows its results when you run (double-click it afterwards)">🏁</span>}
        <StatusIcon r={r} />
      </div>
      <div className="fn-body" style={{ paddingLeft: spec.inputs.length > 1 ? 54 : 10, paddingRight: spec.outputs.length > 1 ? 62 : 10 }}>
        {r?.status === "error" ? <span className="dn">{(r.error ?? "error").slice(0, 110)}</span>
          : r?.summary ? <span className="strong-ish">{r.summary}</span>
          : <span className="muted">{preview || spec.desc.slice(0, 80)}</span>}
        {r?.status === "running" && <div className="fn-prog"><i style={{ width: `${Math.round((r.p ?? 0.05) * 100)}%` }} /></div>}
        {r?.status === "running" && r.msg && <div className="fn-msg">{r.msg}</div>}
        {r?.ms != null && r.status !== "running" && <span className="fn-ms">{r.ms >= 1000 ? `${(r.ms / 1000).toFixed(1)} s` : `${r.ms} ms`}</span>}
      </div>
      {spec.inputs.map((p, k) => (
        <div key={`i${p.id}`}>
          <Handle type="target" position={Position.Left} id={p.id} style={{ top: top(k, spec.inputs.length), background: ports?.[p.type]?.color }} title={`${p.label} (${p.type})`} />
          {spec.inputs.length > 1 && <span className="fn-port in" style={{ top: top(k, spec.inputs.length) - 7 }}>{p.label}</span>}
        </div>
      ))}
      {spec.outputs.map((p, k) => (
        <div key={`o${p.id}`}>
          <Handle type="source" position={Position.Right} id={p.id} style={{ top: top(k, spec.outputs.length), background: ports?.[p.type]?.color }} title={`${p.label} (${p.type})`} />
          {spec.outputs.length > 1 && <span className="fn-port out" style={{ top: top(k, spec.outputs.length) - 7 }}>{p.label}</span>}
        </div>
      ))}
      {g?.ends.has(id) && (
        <button className="fn-plus out nodrag nopan" style={{ top: outMid }} data-plus={`${id}:out:`} onClick={plus("out", null)} title="Add the next step">+</button>
      )}
      {miss.map((p) => {
        const k = spec.inputs.findIndex((x) => x.id === p.id);
        return (
          <button key={`p${p.id}`} className="fn-plus in nodrag nopan" style={{ top: top(k, spec.inputs.length) }} data-plus={`${id}:in:${p.id}`}
            onClick={plus("in", p.id)} title={`Add a step that feeds “${p.label}”`}>+</button>
        );
      })}
    </div>
  );
});

function short(v: unknown, p: Param): string {
  if (Array.isArray(v)) return v.length ? `${v.slice(0, 3).join(", ")}${v.length > 3 ? ` +${v.length - 3}` : ""}` : "all";
  if (p.type === "select" && Array.isArray(p.options)) return p.options.find((o) => o[0] === v)?.[1] ?? String(v);
  if (typeof v === "boolean") return v ? "on" : "off";
  const s = String(v ?? "");
  return s.length > 28 ? `${s.slice(0, 27)}…` : s || "—";
}

const nodeTypes = { f: FlowNode };

// ------------------------------------------------------------------ editor
export function Editor(props: { wid: string | null; template: string | null }) {
  return <ReactFlowProvider><EditorInner {...props} /></ReactFlowProvider>;
}

function EditorInner({ wid: wid0, template }: { wid: string | null; template: string | null }) {
  const catalog = useFlow((s) => s.catalog);
  const spec = useFlow((s) => s.spec);
  const runNodes = useFlow((s) => s.nodes);
  const run = useFlow((s) => s.run);
  const rf = useReactFlow<FNode, Edge>();
  const [nodes, setNodes, onNodesChange] = useNodesState<FNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [wid, setWid] = useState<string | null>(wid0);
  const [name, setName] = useState("Untitled workflow");
  const [desc, setDesc] = useState("");
  const [dirty, setDirty] = useState(false);
  const [sel, setSel] = useState<string | null>(null);
  const [tab, setTab] = useState<"settings" | "results" | "logs">("settings");
  const [wide, setWide] = useState(false);
  const [toast, setToast] = useState<{ text: string; bad?: boolean } | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [edits, setEdits] = useState(0);              // structural / settings edits since the last run started
  const [tipIdx, setTipIdx] = useState(0);
  const [showPath, setShowPath] = useState(() => localStorage.getItem("flow.path") !== "0");
  const undo = useRef<Snap[]>([]);
  const redo = useRef<Snap[]>([]);
  const clip = useRef<Snap | null>(null);
  const live = useRef({ nodes, edges });
  live.current = { nodes, edges };
  const wrap = useRef<HTMLDivElement>(null);
  const worker = usePoll<WorkerStatus>("/api/v1/flow/worker", 3000).data;
  const portColor = useCallback((t: string) => catalog?.ports[t]?.color ?? "#94a3b8", [catalog]);

  const say = (text: string, bad = false) => { setToast({ text, bad }); window.setTimeout(() => setToast((t) => (t?.text === text ? null : t)), bad ? 9000 : 4500); };

  // load
  useEffect(() => {
    if (!catalog) return;
    let alive = true;
    useFlow.getState().resetRun();
    (async () => {
      try {
        let g: Graph | null = null;
        if (wid0) {
          const doc = await api<{ name: string; desc: string; graph: Graph }>(`/workflows/${encodeURIComponent(wid0)}`);
          g = doc.graph; setName(doc.name); setDesc(doc.desc || "");
        } else if (template) {
          const t = (await api<Template[]>("/templates")).find((x) => x.id === template);
          if (t) { g = t.graph; setName(t.name); setDesc(t.desc); }
        }
        if (!g) g = { nodes: [{ id: "data_1", type: "src.daily", position: { x: 0, y: 0 }, params: {} }], edges: [] };
        if (!alive) return;
        const f = toFlow(g, spec, portColor);
        setNodes(f.nodes); setEdges(f.edges); setLoaded(true);
        window.setTimeout(() => rf.fitView({ padding: 0.2, maxZoom: 1.1 }), 60);
        // show the last run of a saved workflow
        if (wid0) {
          const runs = await api<{ id: string; wid: string | null; status: string }[]>("/runs");
          const last = runs.find((r) => r.wid === wid0);
          if (last && alive) {
            const v = await api<RunView>(`/runs/${last.id}`);
            useFlow.setState({ run: v, nodes: v.nodes ?? {} });
          }
        }
      } catch (e) { say(`Could not open: ${(e as Error).message}`, true); setLoaded(true); }
    })();
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalog, wid0, template]);

  // unsaved-changes guard
  useEffect(() => {
    const f = (e: BeforeUnloadEvent) => { if (dirty) { e.preventDefault(); } };
    window.addEventListener("beforeunload", f);
    return () => window.removeEventListener("beforeunload", f);
  }, [dirty]);

  // history
  const snap = useCallback((edit = true) => {
    undo.current.push(structuredClone({ nodes: live.current.nodes.map((n) => ({ ...n, selected: false })), edges: live.current.edges }));
    if (undo.current.length > 80) undo.current.shift();
    redo.current = [];
    setDirty(true);
    if (edit) setEdits((x) => x + 1);
  }, []);
  const restore = (from: React.RefObject<Snap[]>, to: React.RefObject<Snap[]>) => {
    const s = from.current.pop();
    if (!s) return;
    to.current.push(structuredClone({ nodes: live.current.nodes, edges: live.current.edges }));
    setNodes(s.nodes); setEdges(s.edges); setDirty(true);
  };

  // run polling
  useEffect(() => {
    if (!run || run.status !== "running") return;
    let alive = true;
    let timer = 0;
    const tick = async () => {
      try {
        const v = await api<RunView>(`/runs/${run.id}?since=${useFlow.getState().run?.seq ?? 0}`);
        if (!alive) return;
        useFlow.setState((s) => ({ run: { ...v, nodes: {} }, nodes: { ...s.nodes, ...(v.nodes ?? {}) } }));
        if (v.status !== "running") {
          const errs = Object.values({ ...useFlow.getState().nodes }).filter((n) => n.status === "error").length;
          say(v.status === "done" ? `Run finished in ${((v.ms ?? 0) / 1000).toFixed(1)} s` : v.status === "cancelled" ? "Run stopped" : `Run finished with ${errs || "an"} error${errs === 1 ? "" : "s"}${v.error ? `: ${v.error}` : ""}`, v.status === "error");
          return;
        }
      } catch { /* gateway restart: keep polling */ }
      if (alive) timer = window.setTimeout(tick, 600);
    };
    timer = window.setTimeout(tick, 300);
    return () => { alive = false; window.clearTimeout(timer); };
  }, [run?.id, run?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const running = run?.status === "running";

  const start = useCallback(async (target: string | null) => {
    const { nodes: ns, edges: es } = live.current;
    if (!ns.length) return;
    const clear = target ? ancestors(target, es) : new Set(ns.map((n) => n.id));
    useFlow.setState((s) => ({ nodes: Object.fromEntries(Object.entries(s.nodes).filter(([k]) => !clear.has(k))) }));
    try {
      setEdits(0);
      const res = await api<{ ok: boolean; run: string; error?: string }>("/run", "POST", { graph: toGraph(ns, es), target, wid });
      if (!res.ok) { say(res.error ?? "could not start the run", true); return; }
      useFlow.setState({ run: { id: res.run, wid, target, status: "running", started: Date.now() / 1000, finished: null, ms: null, error: null, plan: null, errors: null, nodes: {}, seq: 0 } });
      if (worker?.state !== "ready" && worker?.state !== "busy") say("Starting the engine (first start can take a minute while PyTorch loads)…");
    } catch (e) { say(`Run failed to start: ${(e as Error).message}`, true); }
  }, [wid, worker?.state]);

  const stop = async () => { if (run) await api(`/runs/${run.id}/cancel`, "POST"); };

  const save = useCallback(async (asNew = false) => {
    let id = wid;
    if (!id || asNew) id = `${slug(name)}-${Math.random().toString(36).slice(2, 6)}`;
    try {
      await api(`/workflows/${encodeURIComponent(id)}`, "PUT", { name, desc, graph: toGraph(live.current.nodes, live.current.edges) });
      setWid(id); setDirty(false);
      history.replaceState(null, "", `#/flow/w/${encodeURIComponent(id)}`);
      say(`Saved “${name}”`);
    } catch (e) { say(`Save failed: ${(e as Error).message}`, true); }
  }, [wid, name, desc]);

  const exportColab = async () => {
    try {
      const r = await api<{ notebook: string; download: string | null; on_drive: boolean; drive_folder: string }>("/export-colab", "POST", { graph: toGraph(live.current.nodes, live.current.edges), name });
      say(`Colab notebook written${r.download ? ` to ${r.download}` : ""}${r.on_drive ? " and to Google Drive (nexus_flow/)" : ""}. Open it in Colab, pick a GPU runtime, Run all.`);
    } catch (e) { say(`Export failed: ${(e as Error).message}`, true); }
  };

  // add / connect / delete
  const addNode = useCallback((type: string, pos?: { x: number; y: number }) => {
    const sp = spec[type];
    if (!sp) return;
    snap();
    let p = pos;
    if (!p) {
      const box = wrap.current?.getBoundingClientRect();
      p = rf.screenToFlowPosition({ x: (box?.left ?? 0) + (box?.width ?? 800) / 2, y: (box?.top ?? 0) + (box?.height ?? 600) / 2 });
      p = { x: p.x + (Math.random() - 0.5) * 60, y: p.y + (Math.random() - 0.5) * 60 };
    }
    const id = uid(type);
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { id, type: "f", position: p!, data: { type, params: defaultsOf(sp) }, selected: true }]);
    // auto-connect from the selected node when the ports fit (fast chain building)
    const from = live.current.nodes.find((n) => n.id === sel);
    if (from) {
      const out = spec[from.data.type]?.outputs[0];
      const inp = sp.inputs.find((i) => i.type === out?.type);
      if (out && inp && !pos) setEdges((es) => addEdge({ id: `e_${from.id}_${id}`, source: from.id, target: id, sourceHandle: out.id, targetHandle: inp.id, style: { stroke: portColor(out.type), strokeWidth: 2 } }, es));
    }
    setSel(id); setTab("settings");
  }, [spec, snap, rf, sel, portColor, setNodes, setEdges]);

  const portType = (nid: string, handle: string | null | undefined, side: "in" | "out") => {
    const n = live.current.nodes.find((x) => x.id === nid);
    const sp = n && spec[n.data.type];
    return (side === "out" ? sp?.outputs : sp?.inputs)?.find((p) => p.id === (handle ?? (side === "out" ? "out" : "in")))?.type;
  };
  const createsCycle = (s: string, t: string) => {
    const down = new Map<string, string[]>();
    for (const e of live.current.edges) down.set(e.source, [...(down.get(e.source) ?? []), e.target]);
    const st = [t]; const seen = new Set<string>();
    while (st.length) { const u = st.pop()!; if (u === s) return true; if (seen.has(u)) continue; seen.add(u); st.push(...(down.get(u) ?? [])); }
    return false;
  };
  const isValidConnection = (c: Connection | Edge) => {
    if (c.source === c.target) return false;
    const a = portType(c.source, c.sourceHandle, "out"), b = portType(c.target, c.targetHandle, "in");
    return !!a && a === b && !createsCycle(c.source, c.target);
  };
  const onConnect = (c: Connection) => {
    snap();
    const t = portType(c.source, c.sourceHandle, "out") ?? "panel";
    setEdges((es) => addEdge({ ...c, id: `e_${c.source}_${c.sourceHandle}_${c.target}_${c.targetHandle}`, style: { stroke: portColor(t), strokeWidth: 2 } },
      es.filter((e) => !(e.target === c.target && e.targetHandle === c.targetHandle))));
  };

  const setParam = (id: string, key: string, v: unknown) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, params: { ...n.data.params, [key]: v } } } : n)));
    setDirty(true);
    setEdits((x) => x + 1);
  };

  // ---------------------------------------------------------------- guided building (+ buttons, menu, coach)
  const node = (id: string) => live.current.nodes.find((n) => n.id === id);
  const free = (p: { x: number; y: number }) => {          // first spot at/below p that does not overlap a node
    const q = { ...p };
    for (let i = 0; i < 12 && live.current.nodes.some((n) => Math.abs(n.position.x - q.x) < 200 && Math.abs(n.position.y - q.y) < 110); i++) q.y += 130;
    return q;
  };
  const ensureVisible = (p: { x: number; y: number }) => {
    const box = wrap.current?.getBoundingClientRect();
    if (!box) return;
    const vp = rf.getViewport();
    const sx = p.x * vp.zoom + vp.x, sy = p.y * vp.zoom + vp.y;
    if (sx < 30 || sx > box.width - 250 * vp.zoom || sy < 30 || sy > box.height - 110 * vp.zoom) rf.setCenter(p.x + 105, p.y + 40, { zoom: vp.zoom, duration: 250 });
  };
  const edgeOf = (source: string, sourceHandle: string, target: string, targetHandle: string, type: string): Edge =>
    ({ id: `e_${source}_${sourceHandle}_${target}_${targetHandle}`, source, target, sourceHandle, targetHandle, style: { stroke: portColor(type), strokeWidth: 2 } });

  /** Add `type` after an output (from) or before an input (to), wired up, placed beside it. */
  const addLinked = (type: string, from: { id: string; port: string } | null, to: { id: string; port: string } | null) => {
    const sp = spec[type];
    if (!sp) return;
    let base: { x: number; y: number };
    const f = from && node(from.id), t = to && node(to.id);
    if (f) base = { x: f.position.x + 270, y: f.position.y };
    else if (t) base = { x: t.position.x - 270, y: t.position.y + Math.max(0, (spec[t.data.type]?.inputs.findIndex((p) => p.id === to!.port) ?? 0)) * 130 };
    else {
      const box = wrap.current?.getBoundingClientRect();
      base = rf.screenToFlowPosition({ x: (box?.left ?? 0) + (box?.width ?? 800) / 2 - 105, y: (box?.top ?? 0) + (box?.height ?? 600) / 2 - 40 });
    }
    const pos = free(base);
    const id = uid(type);
    const add: Edge[] = [];
    if (f && from) {
      const ot = portType(from.id, from.port, "out");
      const inp = sp.inputs.find((i) => i.type === ot);
      if (ot && inp) add.push(edgeOf(from.id, from.port, id, inp.id, ot));
    }
    if (t && to) {
      const it = portType(to.id, to.port, "in");
      const out = sp.outputs.find((o) => o.type === it);
      if (it && out) add.push(edgeOf(id, out.id, to.id, to.port, it));
    }
    snap();
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { id, type: "f", position: pos, data: { type, params: defaultsOf(sp) }, selected: true }]);
    setEdges((es) => [...es.filter((e) => !(to && e.target === to.id && (e.targetHandle ?? "in") === to.port)), ...add]);
    setSel(id); setTab("settings"); setMenu(null);
    window.setTimeout(() => ensureVisible(pos), 30);
  };

  /** Wire two existing steps (from the menu's "use an existing step" list). */
  const linkExisting = (source: string, sourceHandle: string, target: string, targetHandle: string) => {
    const t = portType(source, sourceHandle, "out") ?? "panel";
    snap();
    setEdges((es) => [...es.filter((e) => !(e.target === target && (e.targetHandle ?? "in") === targetHandle)), edgeOf(source, sourceHandle, target, targetHandle, t)]);
    setMenu(null);
  };

  /** Insert `type` on the wire into (nodeId, port), above split/normalize steps; the downstream part shifts right. */
  const insertBefore = (nodeId: string, port: string, type: string) => {
    const { nodes: ns, edges: es } = live.current;
    const e = insertionEdge(nodeId, port, ns.map(toL), es, spec);
    const sp = spec[type];
    if (!e || !sp) { addLinked(type, null, { id: nodeId, port }); return; }
    const tgt = node(e.target)!;
    const down = new Set<string>([e.target]);
    const st = [e.target];
    while (st.length) { const u = st.pop()!; for (const x of es) if (x.source === u && !down.has(x.target)) { down.add(x.target); st.push(x.target); } }
    const id = uid(type);
    const ot = portType(e.source, e.sourceHandle, "out") ?? "panel";
    const it = portType(e.target, e.targetHandle, "in") ?? "panel";
    const inp = sp.inputs.find((i) => i.type === ot), out = sp.outputs.find((o) => o.type === it);
    if (!inp || !out) { say(`Cannot insert ${sp.label} there`, true); return; }
    snap();
    setNodes((x) => [...x.map((n) => (down.has(n.id) ? { ...n, selected: false, position: { x: n.position.x + 270, y: n.position.y } } : { ...n, selected: false })),
      { id, type: "f", position: { ...tgt.position }, data: { type, params: defaultsOf(sp) }, selected: true }]);
    setEdges((x) => [...x.filter((y) => y.id !== e.id && !(y.source === e.source && y.target === e.target && y.targetHandle === e.targetHandle)),
      edgeOf(e.source, e.sourceHandle ?? "out", id, inp.id, ot), edgeOf(id, out.id, e.target, e.targetHandle ?? "in", it)]);
    setSel(id); setTab("settings");
    say(`Inserted ${sp.label}: check its settings on the right`);
    window.setTimeout(() => ensureVisible(tgt.position), 30);
  };

  const openMenu = useCallback((id: string | null, side: PlusSide | "start", port: string | null, el: HTMLElement | null, panned = false) => {
    const box = wrap.current?.getBoundingClientRect();
    if (!box) return;
    const W = 340, H = 430, MIN_H = 260;
    if (!el) { setMenu({ id, side, port, x: Math.max(8, box.width / 2 - W / 2), y: Math.max(8, box.height / 2 - 200), h: Math.min(H, box.height - 16) }); return; }
    // never cover the step itself: beside the +, else below / above / on the far side of the step (guide.placeMenu)
    const rel = (r: DOMRect): Rect => ({ l: r.left - box.left, r: r.right - box.left, t: r.top - box.top, b: r.bottom - box.top });
    const a = rel(el.getBoundingClientRect());
    const host = el.closest(".react-flow__node");
    const { fits, shift, ...at } = placeMenu({ w: box.width, h: box.height }, a, host ? rel(host.getBoundingClientRect()) : a, side === "in" ? "left" : "right", { w: W, h: H, minH: MIN_H }, panned || !host);
    if (!fits && host && !panned) {                  // slide the canvas so the menu fits beside the step, then place it
      const vp = rf.getViewport();
      rf.setViewport({ ...vp, x: vp.x - shift });
      window.setTimeout(() => plusRef.current(id, side, port, el, true), 60);
      return;
    }
    setMenu({ id, side, port, ...at });
  }, []);
  const plusRef = useRef(openMenu);
  plusRef.current = openMenu;
  const onPlus = useCallback((id: string, side: PlusSide, port: string | null, el: HTMLElement) => plusRef.current(id, side, port, el), []);

  /** Open the + menu of a node from the coach line (centre it first when it is off screen). */
  const menuFor = (id: string, side: PlusSide, port: string | null) => {
    const n = node(id);
    if (!n) return;
    const find = () => wrap.current?.querySelector<HTMLElement>(`[data-plus="${CSS.escape(`${id}:${side}:${port ?? ""}`)}"]`) ?? null;
    const el = find();
    const box = wrap.current?.getBoundingClientRect();
    const r = el?.getBoundingClientRect();
    if (el && box && r && r.left > box.left && r.right < box.right && r.top > box.top && r.bottom < box.bottom) { openMenu(id, side, port, el); return; }
    rf.setCenter(n.position.x + 105, n.position.y + 40, { zoom: rf.getViewport().zoom, duration: 0 });
    window.setTimeout(() => openMenu(id, side, port, find()), 40);
  };
  const focusNode = (id: string, results = false) => {
    const n = node(id);
    if (!n) return;
    setSel(id);
    setNodes((ns) => ns.map((x) => ({ ...x, selected: x.id === id })));
    if (results) setTab("results");
    ensureVisible(n.position);
  };
  const setLabel = (id: string, label: string) => { setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, label: label || undefined } } : n))); setDirty(true); };

  const copySel = () => {
    const ns = live.current.nodes.filter((n) => n.selected);
    if (!ns.length) return;
    const ids = new Set(ns.map((n) => n.id));
    clip.current = structuredClone({ nodes: ns, edges: live.current.edges.filter((e) => ids.has(e.source) && ids.has(e.target)) });
    say(`Copied ${ns.length} node${ns.length > 1 ? "s" : ""}`);
  };
  const paste = () => {
    const c = clip.current;
    if (!c) return;
    snap();
    const map = new Map(c.nodes.map((n) => [n.id, uid(n.data.type)]));
    const ns = c.nodes.map((n) => ({ ...structuredClone(n), id: map.get(n.id)!, position: { x: n.position.x + 40, y: n.position.y + 60 }, selected: true }));
    const es = c.edges.map((e) => ({ ...e, id: `e_${map.get(e.source)}_${map.get(e.target)}_${e.targetHandle}`, source: map.get(e.source)!, target: map.get(e.target)! }));
    setNodes((x) => [...x.map((n) => ({ ...n, selected: false })), ...ns]);
    setEdges((x) => [...x, ...es]);
  };
  const removeSel = () => {
    const ids = new Set(live.current.nodes.filter((n) => n.selected || n.id === sel).map((n) => n.id));
    if (!ids.size) return;
    snap();
    setNodes((ns) => ns.filter((n) => !ids.has(n.id)));
    setEdges((es) => es.filter((e) => !ids.has(e.source) && !ids.has(e.target)));
    setSel(null);
  };

  // keyboard
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (e.target as HTMLElement)?.isContentEditable;
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); save(); return; }
      if (mod && e.key === "Enter") { e.preventDefault(); if (!running) start(e.shiftKey ? sel : null); return; }
      if (typing) return;
      if (mod && e.key.toLowerCase() === "z" && !e.shiftKey) { e.preventDefault(); restore(undo, redo); }
      else if (mod && (e.key.toLowerCase() === "y" || (e.key.toLowerCase() === "z" && e.shiftKey))) { e.preventDefault(); restore(redo, undo); }
      else if (mod && e.key.toLowerCase() === "c") copySel();
      else if (mod && e.key.toLowerCase() === "v") paste();
      else if (mod && e.key.toLowerCase() === "d") { e.preventDefault(); copySel(); paste(); }
    };
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  });

  // while a run is going, wires light up as data flows: into the running step animated, not yet reached dimmed
  const styledEdges = useMemo(() => edges.map((e) => {
    const s = runNodes[e.source]?.status, t = runNodes[e.target]?.status;
    if (t === "running") return { ...e, animated: true };
    if (running && s !== "done" && s !== "cached") return { ...e, style: { ...e.style, opacity: 0.3 } };
    return e;
  }), [edges, runNodes, running]);
  const selNode = nodes.find((n) => n.id === sel) ?? null;
  const counts = useMemo(() => {
    const v = Object.entries(runNodes).filter(([k]) => nodes.some((n) => n.id === k)).map(([, r]) => r.status);
    return { done: v.filter((s) => s === "done" || s === "cached").length, err: v.filter((s) => s === "error").length, total: run?.plan?.length ?? nodes.length };
  }, [runNodes, nodes, run?.plan]);

  // guide: analysis of the graph (+ buttons, coach, run order). Positions only matter for the step numbers.
  const lnodes = useMemo(() => nodes.map(toL), [nodes]);
  const analysis = useMemo(() => analyse(lnodes, edges, spec), [lnodes, edges, spec]);
  const guide = useMemo<GuideCtxT>(() => ({ step: analysis.step, ends: new Set(analysis.ends), missing: analysis.missing, onPlus }), [analysis, onPlus]);
  const tips = useMemo(() => {
    const fresh = !!run && run.status === "done" && edits === 0 && !run.target;
    const withViews = analysis.results.filter((id) => runNodes[id]?.views?.length);
    const errors = Object.fromEntries(lnodes.filter((n) => runNodes[n.id]?.status === "error").map((n) => [n.id, runNodes[n.id]!.error ?? "error"]));
    return coach(analysis, lnodes, spec, run ? { status: run.status, ms: run.ms, fresh, withViews, errors } : undefined);
  }, [analysis, lnodes, spec, run, edits, runNodes]);
  const tip = tips.length ? tips[tipIdx % tips.length] : null;
  const act = (a: CoachAction) => {
    if (a.kind === "start") openMenu(null, "start", null, null);
    else if (a.kind === "menu") menuFor(a.node, a.side, a.port ?? null);
    else if (a.kind === "insert") insertBefore(a.node, a.port, a.type);
    else if (a.kind === "select") focusNode(a.node);
    else if (a.kind === "run") { if (!running) start(null); }
    else if (a.kind === "results") focusNode(a.node, true);
  };

  if (!catalog) return <div className="empty">Loading the node catalog…</div>;
  return (
    <div className={`fed ${wide ? "wide" : ""}`}>
      <div className="fed-bar">
        <button className="iconbtn" onClick={() => { if (!dirty || confirm("Leave without saving?")) go("#/flow"); }} title="Back to the AI Workflow home">←</button>
        <input className="fed-name" value={name} onChange={(e) => { setName(e.target.value); setDirty(true); }} aria-label="Workflow name" />
        <span className={`tag ${dirty ? "" : "up"}`}>{dirty ? "unsaved" : wid ? "saved" : "new"}</span>
        <div className="fed-actions">
          <button className="iconbtn" onClick={() => save()} title="Save (Ctrl+S)">💾 Save</button>
          {wid && <button className="iconbtn" onClick={() => save(true)} title="Save a copy">⧉</button>}
          <button className="iconbtn" disabled={!undo.current.length} onClick={() => restore(undo, redo)} title="Undo (Ctrl+Z)">↶</button>
          <button className="iconbtn" disabled={!redo.current.length} onClick={() => restore(redo, undo)} title="Redo (Ctrl+Y)">↷</button>
          <button className="iconbtn" onClick={() => { snap(); setNodes(autoLayout(live.current.nodes, live.current.edges)); window.setTimeout(() => rf.fitView({ padding: 0.2, duration: 300 }), 50); }} title="Tidy the layout">⇶ Tidy</button>
          <button className="iconbtn" onClick={exportColab} title="Write a Colab notebook (Drive + Downloads) that runs this workflow on a cloud GPU">☁ Colab GPU</button>
          {running
            ? <button className="iconbtn fed-stop" onClick={stop} title="Stop the run (restarts the engine)">■ Stop</button>
            : <>
              <button className="iconbtn" disabled={!sel} onClick={() => start(sel)} title="Run the selected node and what it needs (Ctrl+Shift+Enter)">▷ Run to node</button>
              <button className="fed-run" onClick={() => start(null)} title="Run every node (Ctrl+Enter). Unchanged nodes come from cache.">▶ Run workflow</button>
            </>}
        </div>
      </div>
      <div className="fed-sub">
        <WorkerPill w={worker} />
        {run && <span className={`pill ${run.status === "done" ? "ok" : run.status === "error" ? "bad" : running ? "warn" : ""}`}>
          <span className="dot" />{running ? `Running ${counts.done}/${counts.total}` : run.status === "done" ? `Last run ✓ ${((run.ms ?? 0) / 1000).toFixed(1)} s` : run.status === "cancelled" ? "Stopped" : `Last run: ${counts.err} error${counts.err === 1 ? "" : "s"}`}
        </span>}
        {run?.errors?.length ? <span className="dn" style={{ fontSize: 11.5 }}>{run.errors.slice(0, 2).join(" · ")}</span> : null}
        <span className="note" style={{ marginLeft: "auto" }}>Follow the <b>+</b> buttons, or drag from the palette · Ctrl+Enter runs · research on stored data, no orders</span>
      </div>
      <div className={`fed-guide ${tip?.level ?? ""}`}>
        <span className="fg-ic">{{ start: "👋", todo: "👉", info: "💡", ready: "✅", done: "🏁" }[tip?.level ?? "info"]}</span>
        <span className="fg-text">{tip?.text ?? ""}</span>
        {tip?.action && <button className="fg-act" disabled={tip.action.act.kind === "run" && running} onClick={() => act(tip.action!.act)}>{tip.action.label}</button>}
        {tips.length > 1 && <button className="fg-more" onClick={() => setTipIdx((i) => (i + 1) % tips.length)} title="Next tip">{(tipIdx % tips.length) + 1}/{tips.length} ›</button>}
        <Stages s={analysis.stages} />
      </div>
      <div className="fed-main">
        <Palette onAdd={addNode} />
        <div className="fed-canvas" ref={wrap} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; }}
          onDrop={(e) => {
            e.preventDefault();
            const t = e.dataTransfer.getData("application/nexus-node");
            if (t) addNode(t, rf.screenToFlowPosition({ x: e.clientX - 90, y: e.clientY - 20 }));
          }}>
          {loaded && (
            <GuideCtx.Provider value={guide}>
            <ReactFlow<FNode, Edge> nodes={nodes} edges={styledEdges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
              onConnect={onConnect} isValidConnection={isValidConnection} onNodeDragStart={() => snap(false)}
              onBeforeDelete={async () => { snap(); return true; }} onMoveStart={() => setMenu(null)}
              onNodeClick={(_, n) => { setSel(n.id); setMenu(null); }} onPaneClick={() => { setSel(null); setMenu(null); }}
              onNodeDoubleClick={(_, n) => { setSel(n.id); setTab(runNodes[n.id]?.views?.length ? "results" : "settings"); }}
              deleteKeyCode={["Delete", "Backspace"]} multiSelectionKeyCode={["Shift", "Control", "Meta"]} snapToGrid snapGrid={[10, 10]}
              forceColorMode="dark" minZoom={0.15} maxZoom={2} proOptions={{ hideAttribution: true }}
              defaultEdgeOptions={{ style: { strokeWidth: 2 } }} connectionLineStyle={{ stroke: "#60a5fa", strokeWidth: 2 }}>
              <Background gap={20} size={1} color="rgba(148,163,184,0.16)" />
              <Controls showInteractive={false} position="bottom-left" />
              <MiniMap pannable zoomable position="bottom-right" nodeColor={(n) => useFlow.getState().cat[useFlow.getState().spec[(n.data as FData).type]?.cat ?? ""]?.color ?? "#64748b"}
                maskColor="rgba(7,10,16,0.7)" style={{ background: "#0b0f17", border: "1px solid rgba(148,163,184,0.2)" }} />
            </ReactFlow>
            </GuideCtx.Provider>
          )}
          {loaded && !nodes.length && (
            <button className="fed-start" onClick={(e) => openMenu(null, "start", null, e.currentTarget)}>
              <b>+</b><span>Add a data source</span><small>or pick a template on the AI Workflow home</small>
            </button>
          )}
          {menu && (
            <AddMenu menu={menu} nodes={nodes} edges={edges} onClose={() => setMenu(null)}
              onAdd={(type, port) => {
                if (menu.side === "out" && menu.id) addLinked(type, { id: menu.id, port: port! }, null);
                else if (menu.side === "in" && menu.id) addLinked(type, null, { id: menu.id, port: menu.port! });
                else addLinked(type, null, null);
              }}
              onLink={linkExisting} />
          )}
          {loaded && nodes.length > 1 && (showPath ? (
            <div className="fed-path" title="The engine runs one step at a time in this order; unchanged steps come back from cache">
              <span className="fp-h">Run order</span>
              {analysis.order.map((id, i) => {
                const n = nodes.find((x) => x.id === id);
                const sp = n && spec[n.data.type];
                const st = runNodes[id]?.status;
                return (
                  <Fragment key={id}>
                    {i > 0 && <span className="fp-arr">›</span>}
                    <button className={`fp-step ${st ?? ""} ${sel === id ? "sel" : ""}`} onClick={() => focusNode(id, !!runNodes[id]?.views?.length)}
                      title={`${sp?.label ?? id}${st ? ` · ${st}` : ""}${runNodes[id]?.summary ? ` · ${runNodes[id]!.summary}` : ""}`}>
                      <i>{st === "running" ? "◌" : st === "done" || st === "cached" ? "✓" : st === "error" ? "✕" : i + 1}</i>
                      {n?.data.label || sp?.label || id}{sp && isResult(sp) ? " 🏁" : ""}
                    </button>
                  </Fragment>
                );
              })}
              <button className="fp-x" onClick={() => { setShowPath(false); localStorage.setItem("flow.path", "0"); }} title="Hide the run order">×</button>
            </div>
          ) : (
            <button className="fed-path-open" onClick={() => { setShowPath(true); localStorage.setItem("flow.path", "1"); }}>☰ Run order</button>
          ))}
          {toast && <div className={`fed-toast ${toast.bad ? "bad" : ""}`} onClick={() => setToast(null)}>{toast.text}</div>}
        </div>
        <Inspector node={selNode} tab={tab} setTab={setTab} wide={wide} setWide={setWide} worker={worker} edges={edges}
          setParam={setParam} setLabel={setLabel} onRun={(id) => start(id)} running={running} onDelete={removeSel}
          onDuplicate={() => { copySel(); paste(); }} snap={snap} desc={desc} setDesc={(d) => { setDesc(d); setDirty(true); }} />
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ guide widgets
const STAGES: [keyof ReturnType<typeof analyse>["stages"], string, string][] = [
  ["data", "Data", "where the numbers come from"], ["features", "Features", "clean the data and describe each stock"],
  ["target", "Target", "what a model should predict (machine learning only; rule strategies skip it)"],
  ["model", "Model / signal", "learn a score, or apply rules, to pick positions"], ["result", "Result 🏁", "a backtest, an evaluation or a table you can read"],
];
function Stages({ s }: { s: ReturnType<typeof analyse>["stages"] }) {
  return (
    <span className="fg-stages" title="The usual shape of a workflow, left to right">
      {STAGES.map(([k, label, t], i) => (
        <Fragment key={k}>
          {i > 0 && <span className="fg-sep">›</span>}
          <span className={`fg-st ${s[k] ? "on" : ""} ${k === "target" ? "opt" : ""}`} title={t}>{s[k] ? "✓ " : ""}{label}</span>
        </Fragment>
      ))}
    </span>
  );
}

const START: [string, string][] = [["src.daily", "daily prices for ~900 stocks and the indices"], ["src.news", "news headlines, for language models"],
  ["src.index", "index prices, for options backtests"], ["src.snapshot", "the live board right now, for screeners"]];
type Item = { type: string; why?: string; rec: boolean; port: string | null };
type Link = { label: string; detail: string; source: string; sourceHandle: string; target: string; targetHandle: string };

/** The + menu: recommended next steps first, then steps already on the canvas that fit, then everything that fits. */
function AddMenu({ menu, nodes, edges, onClose, onAdd, onLink }: {
  menu: MenuState; nodes: FNode[]; edges: Edge[]; onClose: () => void;
  onAdd: (type: string, port: string | null) => void; onLink: (source: string, sourceHandle: string, target: string, targetHandle: string) => void;
}) {
  const spec = useFlow((s) => s.spec);
  const cats = useFlow((s) => s.cat);
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    const down = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as HTMLElement)) onClose(); };
    window.addEventListener("keydown", key);
    const t = window.setTimeout(() => window.addEventListener("mousedown", down), 0);
    return () => { window.clearTimeout(t); window.removeEventListener("keydown", key); window.removeEventListener("mousedown", down); };
  }, [onClose]);

  const self = menu.id ? nodes.find((n) => n.id === menu.id) ?? null : null;
  const sSpec = self ? spec[self.data.type] : undefined;
  const nameOf = (n: FNode) => n.data.label || spec[n.data.type]?.label || n.id;
  const downstream = (from: string) => {
    const out = new Set<string>([from]);
    const st = [from];
    while (st.length) { const u = st.pop()!; for (const e of edges) if (e.source === u && !out.has(e.target)) { out.add(e.target); st.push(e.target); } }
    return out;
  };
  let title = "Start with a data source";
  const sections: { head: string; items: Item[]; links: Link[] }[] = [];
  if (menu.side === "start" || !self || !sSpec) {
    const rec = START.filter(([t]) => spec[t]).map(([type, why]) => ({ type, why, rec: true, port: null }));
    const rest = Object.values(spec).filter((s) => !s.inputs.length && !START.some(([t]) => t === s.type)).map((s) => ({ type: s.type, rec: false, port: null }));
    sections.push({ head: "", items: [...rec, ...rest], links: [] });
  } else if (menu.side === "out") {
    title = `Next step after “${nameOf(self)}”`;
    const used = new Set(edges.filter((e) => e.source === self.id).map((e) => e.sourceHandle ?? "out"));
    const ports = sSpec.outputs.filter((o) => !used.has(o.id));
    for (const p of ports.length ? ports : sSpec.outputs) {
      const items = suggestNext(spec, self.data.type, p).map((x) => ({ ...x, port: p.id }));
      const links: Link[] = [];
      for (const n of nodes) {
        if (n.id === self.id || downstream(n.id).has(self.id)) continue;     // wiring into an upstream step would make a loop
        for (const ip of spec[n.data.type]?.inputs ?? []) {
          if (ip.type !== p.type || edges.some((e) => e.target === n.id && (e.targetHandle ?? "in") === ip.id)) continue;
          links.push({ label: nameOf(n), detail: `into its “${ip.label}” input`, source: self.id, sourceHandle: p.id, target: n.id, targetHandle: ip.id });
        }
      }
      sections.push({ head: (ports.length > 1 ? `${p.label} →` : ""), items, links });
    }
  } else {
    const p = sSpec.inputs.find((i) => i.id === menu.port);
    if (p) {
      title = `Feed “${p.label}” of “${nameOf(self)}”`;
      const below = downstream(self.id);
      const links: Link[] = [];
      for (const n of nodes) {
        if (below.has(n.id)) continue;
        for (const op of spec[n.data.type]?.outputs ?? []) {
          if (op.type === p.type) links.push({ label: nameOf(n), detail: `its “${op.label}” output`, source: n.id, sourceHandle: op.id, target: self.id, targetHandle: p.id });
        }
      }
      sections.push({ head: "", items: suggestFeed(spec, p.type).map((x) => ({ ...x, port: null })), links });
    }
  }
  const nq = q.trim().toLowerCase();
  const hit = (it: Item) => !nq || `${spec[it.type]?.label} ${spec[it.type]?.desc} ${it.type} ${it.why ?? ""} ${spec[it.type]?.tags}`.toLowerCase().includes(nq);
  // while searching, name matches come first (so Enter adds what was typed, not a step whose reason mentions it)
  const score = (it: Item) => {
    const l = (spec[it.type]?.label ?? it.type).toLowerCase();
    return l.startsWith(nq) ? 0 : l.includes(nq) ? 1 : it.type.toLowerCase().includes(nq) ? 2 : 3;
  };
  const view = sections.map((s) => ({ ...s, items: nq ? s.items.filter(hit).sort((a, b) => score(a) - score(b)) : s.items,
    links: s.links.filter((l) => !nq || l.label.toLowerCase().includes(nq)) }));
  const first = view.flatMap((s) => s.items).sort((a, b) => score(a) - score(b))[0];
  const Row = ({ it }: { it: Item }) => {
    const sp = spec[it.type];
    const c = cats[sp?.cat ?? ""];
    return (
      <button className={`fadd-item ${it.rec ? "rec" : ""}`} style={{ ["--c" as string]: c?.color ?? "#94a3b8" }} onClick={() => onAdd(it.type, it.port)} title={sp?.desc}>
        <span className="ic">{sp?.icon || c?.icon}</span>
        <span className="t"><b>{sp?.label ?? it.type}</b><small>{it.why ?? sp?.desc}</small></span>
        {it.rec ? <span className="star" title="Recommended next step">★</span> : <span className="cat">{c?.label}</span>}
      </button>
    );
  };
  return (
    <div className="fadd" ref={box} style={{ left: menu.x, top: menu.y, maxHeight: menu.h }} onWheel={(e) => e.stopPropagation()}>
      <div className="fadd-h"><b>{title}</b><button className="fp-x" onClick={onClose} title="Close (Esc)">×</button></div>
      <input autoFocus className="finput" placeholder="Search steps…  (Enter adds the first)" value={q} onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && first) onAdd(first.type, first.port); }} />
      <div className="fadd-list">
        {view.map((s, k) => {
          const rec = nq ? [] : s.items.filter((i) => i.rec), rest = nq ? s.items : s.items.filter((i) => !i.rec);
          return (
            <div key={k}>
              {s.head && <div className="fadd-sec">{s.head}</div>}
              {rec.length > 0 && <div className="fadd-lbl">Recommended</div>}
              {rec.map((it) => <Row key={it.type} it={it} />)}
              {s.links.length > 0 && <div className="fadd-lbl">Connect to a step already on the canvas</div>}
              {s.links.map((l) => (
                <button key={`${l.source}${l.sourceHandle}${l.target}${l.targetHandle}`} className="fadd-item link" onClick={() => onLink(l.source, l.sourceHandle, l.target, l.targetHandle)}>
                  <span className="ic">⤳</span><span className="t"><b>{l.label}</b><small>{l.detail}</small></span>
                </button>
              ))}
              {rest.length > 0 && <div className="fadd-lbl">{nq ? "Matches" : rec.length ? "More steps that fit" : "Steps that fit"} ({rest.length})</div>}
              {(all || nq || !rec.length || rest.length <= 4 ? rest : rest.slice(0, 4)).map((it) => <Row key={it.type} it={it} />)}
              {!all && !nq && rec.length > 0 && rest.length > 4 && <button className="fadd-more" onClick={() => setAll(true)}>Show {rest.length - 4} more…</button>}
            </div>
          );
        })}
        {!view.some((s) => s.items.length || s.links.length) && <div className="empty">Nothing matches “{q}”.</div>}
      </div>
    </div>
  );
}

function WorkerPill({ w }: { w: WorkerStatus | null }) {
  const [busy, setBusy] = useState(false);
  // warm the engine once when the studio opens (a cold start takes ~30 s); a failed start is left to the buttons
  const warmed = useRef(false);
  const state = w?.state;
  useEffect(() => {
    if (state === "stopped" && !warmed.current) { warmed.current = true; void api("/worker/start", "POST").catch(() => undefined); }
  }, [state]);
  if (!w) return <span className="pill"><span className="dot" />Engine …</span>;
  const libs = Object.entries(w.libs ?? {}).filter(([k]) => ["torch", "transformers", "lightgbm", "xgboost"].includes(k));
  const cls = w.state === "ready" || w.state === "busy" ? "ok" : w.state === "failed" ? "bad" : w.state === "starting" ? "warn" : "";
  const startIt = async (mode?: string) => { setBusy(true); try { await api(mode ? "/worker/restart" : "/worker/start", "POST", mode ? { mode } : undefined); } finally { setBusy(false); } };
  return (
    <span className="fed-worker">
      <span className={`pill ${cls}`} title={w.error ?? `Engine process ${w.pid ?? "—"} · Python ${w.info?.python ?? "?"}`}><span className="dot" />
        Engine {w.state === "busy" ? "running" : w.state}{w.mode === "core" ? " (core libs)" : ""}</span>
      {libs.map(([k, v]) => <span key={k} className={`tag ${v ? "up" : ""}`} title={v ? `${LIB_NAME[k] ?? k} ${v}` : `${LIB_NAME[k] ?? k} not loaded`}>{LIB_NAME[k] ?? k}{v ? " ✓" : " ✕"}</span>)}
      {(w.state === "stopped" || w.state === "failed") && <button className="chip" disabled={busy} onClick={() => startIt()}>Start engine</button>}
      {w.state === "failed" && <button className="chip" disabled={busy} onClick={() => startIt("core")} title="Start without PyTorch/transformers">Start core only</button>}
    </span>
  );
}

// ------------------------------------------------------------------ palette
function Palette({ onAdd }: { onAdd: (type: string) => void }) {
  const catalog = useFlow((s) => s.catalog)!;
  const [q, setQ] = useState("");
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const n = q.trim().toLowerCase();
  const match = (s: NodeSpec) => !n || `${s.label} ${s.desc} ${s.tags} ${s.type}`.toLowerCase().includes(n);
  return (
    <aside className="fpal">
      <input className="finput" placeholder="Search nodes…  (e.g. lstm, finbert, rsi)" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="fpal-list">
        {catalog.categories.map((c) => {
          const items = catalog.nodes.filter((s) => s.cat === c.id && match(s));
          if (!items.length) return null;
          const open = n ? true : !closed[c.id];
          return (
            <div key={c.id} className="fpal-cat">
              <button className="fpal-h" onClick={() => setClosed((x) => ({ ...x, [c.id]: !x[c.id] }))} style={{ ["--c" as string]: c.color }}>
                <span>{c.icon}</span><b>{c.label}</b><small>{items.length}</small><span className="muted">{open ? "▾" : "▸"}</span>
              </button>
              {open && items.map((s) => (
                <div key={s.type} className="fpal-item" draggable style={{ ["--c" as string]: c.color }} title={`${s.desc}\n\nDrag onto the canvas, or click to add (it connects to the selected node when the ports fit).`}
                  onDragStart={(e) => { e.dataTransfer.setData("application/nexus-node", s.type); e.dataTransfer.effectAllowed = "move"; }}
                  onClick={() => onAdd(s.type)}>
                  <span className="ic">{s.icon || c.icon}</span>
                  <span className="t"><b>{s.label}</b><small>{s.desc}</small></span>
                  {s.requires.length > 0 && <span className="tag" title={`needs ${s.requires.join(", ")}`}>{s.requires.map((r) => LIB_NAME[r] ?? r).join("+")}</span>}
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </aside>
  );
}

// ------------------------------------------------------------------ inspector
function Inspector({ node, tab, setTab, wide, setWide, worker, edges, setParam, setLabel, onRun, running, onDelete, onDuplicate, snap, desc, setDesc }: {
  node: FNode | null; tab: "settings" | "results" | "logs"; setTab: (t: "settings" | "results" | "logs") => void; wide: boolean; setWide: (w: boolean) => void;
  worker: WorkerStatus | null; edges: Edge[]; setParam: (id: string, k: string, v: unknown) => void; setLabel: (id: string, l: string) => void;
  onRun: (id: string) => void; running: boolean; onDelete: () => void; onDuplicate: () => void; snap: () => void; desc: string; setDesc: (d: string) => void;
}) {
  const spec = useFlow((s) => (node ? s.spec[node.data.type] : undefined));
  const cat = useFlow((s) => (spec ? s.cat[spec.cat] : undefined));
  const r = useFlow((s) => (node ? s.nodes[node.id] : undefined));
  const allRuns = useFlow((s) => s.nodes);
  const dynamic = useFlow((s) => s.catalog?.dynamic ?? {});
  const snapped = useRef<string | null>(null);
  if (!node || !spec) {
    return (
      <aside className="finsp">
        <div className="finsp-empty">
          <h3>Workflow</h3>
          <textarea className="finput" rows={3} placeholder="What does this workflow test? (notes)" value={desc} onChange={(e) => setDesc(e.target.value)} />
          <p className="note">Select a node to edit its settings and see its results. Double-click a node to jump to its results.</p>
          <ul className="note fhelp">
            <li>Click the <b>+</b> after the last step: the menu shows the recommended next steps first (★). A step marked 🏁 shows results, so it needs no +.</li>
            <li>The line above the canvas says what is missing and can fix it in one click; the numbers on the steps are the run order.</li>
            <li><b>Drag</b> nodes from the palette; <b>click</b> one to add it after the selected node.</li>
            <li>Connect an output dot to an input dot of the <b>same colour</b> (blue = panel, amber = table, green = model, orange = layers).</li>
            <li><b>Run workflow</b> executes everything; unchanged nodes come back instantly from cache.</li>
            <li><b>Ctrl+C / Ctrl+V / Ctrl+D</b> copy, paste, duplicate · <b>Del</b> removes · <b>Ctrl+Z</b> undoes.</li>
            <li>Heavy GPU training? <b>☁ Colab GPU</b> writes a notebook that runs this exact graph on Colab.</li>
          </ul>
        </div>
      </aside>
    );
  }
  const params = node.data.params;
  const upFields = (() => {
    const e = edges.find((x) => x.target === node.id && (x.targetHandle === "in" || x.targetHandle === "data" || x.targetHandle === "a"));
    return (e && allRuns[e.source]?.fields) || null;
  })();
  const missingLibs = spec.requires.filter((req) => worker && worker.state !== "stopped" && worker.libs && worker.libs[req] === null);
  const touch = () => { if (snapped.current !== node.id) { snap(); snapped.current = node.id; } };
  return (
    <aside className="finsp">
      <div className="finsp-h" style={{ ["--c" as string]: cat?.color }}>
        <span className="fn-ic">{spec.icon || cat?.icon}</span>
        <input className="fed-name sm" value={node.data.label ?? spec.label} onChange={(e) => setLabel(node.id, e.target.value === spec.label ? "" : e.target.value)} aria-label="Node name" />
        <button className="iconbtn" title={wide ? "Narrow panel" : "Wide panel (for charts and tables)"} onClick={() => setWide(!wide)}>{wide ? "⇥" : "⇤"}</button>
      </div>
      <div className="finsp-meta">
        <span className="tag">{cat?.label}</span><span className="note">{spec.desc}</span>
      </div>
      {missingLibs.length > 0 && <div className="banner">This node needs {missingLibs.map((m) => LIB_NAME[m] ?? m).join(", ")}, which the engine has not loaded. Restart the engine in full mode, or run it on Colab.</div>}
      <div className="seg sm finsp-tabs">
        <button className={tab === "settings" ? "on" : ""} onClick={() => setTab("settings")}>Settings</button>
        <button className={tab === "results" ? "on" : ""} onClick={() => setTab("results")}>Results {r?.views?.length ? `(${r.views.length})` : ""}</button>
        <button className={tab === "logs" ? "on" : ""} onClick={() => setTab("logs")}>Logs{r?.status === "error" ? " ⚠" : ""}</button>
      </div>
      <div className="finsp-body">
        {tab === "settings" && (
          <div className="fform">
            {spec.params.filter((p) => visible(p, params)).map((p) => (
              <ParamField key={p.id} p={p} v={params[p.id]} dynamic={dynamic} fields={upFields} onChange={(v) => { touch(); setParam(node.id, p.id, v); }} />
            ))}
            {!spec.params.length && <p className="note">This node has no settings.</p>}
            <div className="fform-ports note">
              <div>In: {spec.inputs.map((i) => `${i.label}${i.optional ? " (optional)" : ""}`).join(", ") || "—"}</div>
              <div>Out: {spec.outputs.map((o) => o.label).join(", ") || "—"}</div>
            </div>
          </div>
        )}
        {tab === "results" && (
          <>
            {r?.summary && <div className="finsp-sum"><b>{r.summary}</b>{r.ms != null && <span className="note"> · {r.status === "cached" ? "from cache" : `${(r.ms / 1000).toFixed(2)} s`}</span>}</div>}
            {r?.status === "error" && <div className="ferr"><b>Error</b><p>{r.error}</p>{r.trace && <details><summary>Trace</summary><pre>{r.trace}</pre></details>}</div>}
            {r?.status === "running" && <div className="note">Running… {r.msg}</div>}
            <Views views={r?.views ?? []} wide={wide} />
            {r?.fields && r.fields.length > 0 && (
              <div className="card" style={{ marginTop: 8 }}>
                <h3>Fields in the output <small>{r.fields.length}</small></h3>
                <div className="chips">{r.fields.map((f) => <span key={f} className="chip" title="click to copy" onClick={() => navigator.clipboard?.writeText(f)}>{f}</span>)}</div>
              </div>
            )}
          </>
        )}
        {tab === "logs" && (
          <div className="flogs">
            {r?.status === "error" && <div className="ferr"><b>Error</b><p>{r.error}</p>{r.trace && <pre>{r.trace}</pre>}</div>}
            {(r?.logs?.length ? r.logs : r?.live_logs ?? []).map((l, i) => <div key={i}>{l}</div>)}
            {!r && <p className="note">Not run yet.</p>}
          </div>
        )}
      </div>
      <div className="finsp-foot">
        <button className="iconbtn" disabled={running} onClick={() => onRun(node.id)} title="Run this node and the nodes it depends on">▷ Run to here</button>
        <button className="iconbtn" onClick={onDuplicate} title="Duplicate (Ctrl+D)">⧉ Duplicate</button>
        <button className="iconbtn" onClick={onDelete} title="Delete (Del)">🗑</button>
      </div>
    </aside>
  );
}

function ParamField({ p, v, onChange, dynamic, fields }: { p: Param; v: unknown; onChange: (v: unknown) => void; dynamic: Record<string, [string, string][]>; fields: string[] | null }) {
  const opts: [string, string][] = typeof p.options === "string" ? dynamic[p.options.replace(/^@/, "")] ?? [] : p.options ?? [];
  const listId = `fl_${p.id}`;
  const fieldList = fields ?? FALLBACK_FIELDS;
  let input: React.ReactNode;
  switch (p.type) {
    case "int": case "float":
      input = <input className="finput num" type="number" value={v as number} min={p.min} max={p.max} step={p.step ?? (p.type === "int" ? 1 : "any")}
        onChange={(e) => onChange(e.target.value === "" ? p.default : p.type === "int" ? parseInt(e.target.value, 10) : parseFloat(e.target.value))} />;
      break;
    case "bool":
      input = <label className="ftoggle"><input type="checkbox" checked={!!v} onChange={(e) => onChange(e.target.checked)} /><span>{v ? "On" : "Off"}</span></label>;
      break;
    case "select":
      input = <select className="finput" value={String(v)} onChange={(e) => onChange(e.target.value)}>{opts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>;
      break;
    case "multi":
      input = <Multi v={(v as string[]) ?? []} opts={opts} onChange={onChange} />;
      break;
    case "rules":
      input = <Rules v={(v as { a: string; op: string; b: string }[]) ?? []} onChange={onChange} fields={fieldList} />;
      break;
    case "date":
      input = <input className="finput" type="date" value={String(v ?? "")} onChange={(e) => onChange(e.target.value)} />;
      break;
    case "column":
      input = <><input className="finput" list={listId} value={String(v ?? "")} onChange={(e) => onChange(e.target.value)} placeholder="field name" />
        <datalist id={listId}>{fieldList.map((f) => <option key={f} value={f} />)}</datalist></>;
      break;
    case "symbols":
      input = <textarea className="finput" rows={2} value={String(v ?? "")} onChange={(e) => onChange(e.target.value.toUpperCase())} />;
      break;
    default:
      input = String(v ?? "").length > 40 || p.id === "features"
        ? <textarea className="finput" rows={p.id === "features" ? 2 : 3} value={String(v ?? "")} onChange={(e) => onChange(e.target.value)} />
        : <input className="finput" value={String(v ?? "")} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <div className="ffield">
      <label title={p.help}>{p.label}{p.help && <span className="muted" title={p.help}> ⓘ</span>}</label>
      {input}
      {p.help && p.type !== "bool" && <small className="note">{p.help}</small>}
      {p.id === "features" && fields && <small className="note">Available: {fields.filter((f) => !["open", "high", "low", "close", "volume", "label", "fwd_ret", "hold"].includes(f)).slice(0, 30).join(", ")}</small>}
    </div>
  );
}

function Multi({ v, opts, onChange }: { v: string[]; opts: [string, string][]; onChange: (v: unknown) => void }) {
  const [q, setQ] = useState("");
  const toggle = (k: string) => onChange(v.includes(k) ? v.filter((x) => x !== k) : [...v, k]);
  if (opts.length <= 16) {
    return <div className="chips">{opts.map(([k, l]) => <button key={k} className={`chip ${v.includes(k) ? "on" : ""}`} onClick={() => toggle(k)}>{l}</button>)}</div>;
  }
  const n = q.trim().toLowerCase();
  return (
    <div className="fmulti">
      <input className="finput" placeholder={`Search ${opts.length}…  (${v.length} picked)`} value={q} onChange={(e) => setQ(e.target.value)} />
      {v.length > 0 && <div className="chips" style={{ margin: "4px 0" }}>{v.map((k) => <button key={k} className="chip on" onClick={() => toggle(k)}>{opts.find((o) => o[0] === k)?.[1] ?? k} ✕</button>)}</div>}
      <div className="fmulti-list">
        {opts.filter(([k, l]) => !n || `${k} ${l}`.toLowerCase().includes(n)).slice(0, 200).map(([k, l]) => (
          <label key={k}><input type="checkbox" checked={v.includes(k)} onChange={() => toggle(k)} />{l}</label>
        ))}
      </div>
    </div>
  );
}

const OPS: [string, string][] = [["<", "<"], [">", ">"], ["<=", "≤"], [">=", "≥"], ["==", "="], ["xa", "crosses above"], ["xb", "crosses below"]];
function Rules({ v, onChange, fields }: { v: { a: string; op: string; b: string }[]; onChange: (v: unknown) => void; fields: string[] }) {
  const set = (i: number, k: "a" | "op" | "b", x: string) => onChange(v.map((r, j) => (j === i ? { ...r, [k]: x } : r)));
  return (
    <div className="frules">
      <datalist id="rule_fields">{fields.map((f) => <option key={f} value={f} />)}</datalist>
      {v.map((r, i) => (
        <div key={i} className="frule">
          <input className="finput" list="rule_fields" value={r.a} onChange={(e) => set(i, "a", e.target.value)} placeholder="field" />
          <select className="finput" value={r.op} onChange={(e) => set(i, "op", e.target.value)}>{OPS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <input className="finput" list="rule_fields" value={r.b} onChange={(e) => set(i, "b", e.target.value)} placeholder="number or field" />
          <button className="iconbtn" onClick={() => onChange(v.filter((_, j) => j !== i))} title="Remove">✕</button>
        </div>
      ))}
      <button className="chip" onClick={() => onChange([...v, { a: "rsi", op: "<", b: "30" }])}>+ condition</button>
    </div>
  );
}

export { fmtVal };
