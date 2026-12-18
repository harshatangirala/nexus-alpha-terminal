// AI Workflow Studio: types mirroring nexus/flow (catalog.py, engine.py events, service.py run views) and a small store.
import { create } from "zustand";

export const FLOW = "/api/v1/flow";

export interface Port { id: string; type: string; label: string; optional?: boolean }
export interface Param {
  id: string; type: string; default: unknown; label: string; help?: string; min?: number; max?: number; step?: number;
  options?: [string, string][] | string; show?: Record<string, string | string[]>;
}
export interface NodeSpec {
  type: string; cat: string; label: string; desc: string; inputs: Port[]; outputs: Port[]; params: Param[]; icon: string;
  requires: string[]; tags: string;
}
export interface Category { id: string; label: string; color: string; icon: string }
export interface Catalog {
  categories: Category[]; ports: Record<string, { label: string; color: string }>; nodes: NodeSpec[];
  dynamic: Record<string, [string, string][]>;
}
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type View = { kind: string; title: string } & Record<string, any>;
export interface NodeRun {
  status: "running" | "done" | "cached" | "error" | "skipped"; ms?: number; summary?: string; views?: View[]; logs?: string[];
  error?: string; trace?: string; p?: number; msg?: string; live_logs?: string[]; fields?: string[] | null; seq?: number;
}
export interface RunView {
  id: string; wid: string | null; target: string | null; status: "running" | "done" | "error" | "cancelled"; started: number;
  finished: number | null; ms: number | null; error: string | null; plan: string[] | null; errors: string[] | null;
  nodes: Record<string, NodeRun>; seq: number; worker?: string;
}
export interface GNode { id: string; type: string; position: { x: number; y: number }; params: Record<string, unknown>; label?: string }
export interface GEdge { id: string; source: string; target: string; sourceHandle: string; targetHandle: string }
export interface Graph { nodes: GNode[]; edges: GEdge[] }
export interface Template { id: string; name: string; desc: string; tags: string[]; minutes: number; graph: Graph }
export interface WorkflowMeta { id: string; name: string; updated: number; nodes: number; desc: string }
export interface WorkerStatus {
  state: "stopped" | "starting" | "ready" | "busy" | "failed"; libs: Record<string, string | null>; mode: string; error: string | null;
  info: { python?: string; pid?: number; import_s?: number }; pid: number | null; active: string | null;
}

export async function api<T>(path: string, method: "GET" | "POST" | "PUT" | "DELETE" = "GET", body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (method !== "GET") {
    init.headers = { "X-Nexus-Client": "web", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) };   // CSRF guard
    if (body !== undefined) init.body = JSON.stringify(body);
  }
  const r = await fetch(`${FLOW}${path}`, init);
  if (!r.ok) {
    let msg = `${r.status}`;
    try { const j = await r.json(); msg = j.detail ? String(j.detail) : msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return (await r.json()) as T;
}

interface FlowState {
  catalog: Catalog | null;
  spec: Record<string, NodeSpec>;
  cat: Record<string, Category>;
  run: RunView | null;          // latest run of the open workflow
  nodes: Record<string, NodeRun>;
  loadCatalog: () => Promise<void>;
  resetRun: () => void;
}

export const useFlow = create<FlowState>((set, get) => ({
  catalog: null, spec: {}, cat: {}, run: null, nodes: {},
  loadCatalog: async () => {
    if (get().catalog) return;
    const c = await api<Catalog>("/catalog");
    set({ catalog: c, spec: Object.fromEntries(c.nodes.map((n) => [n.type, n])), cat: Object.fromEntries(c.categories.map((x) => [x.id, x])) });
  },
  resetRun: () => set({ run: null, nodes: {} }),
}));

export function defaultsOf(spec: NodeSpec): Record<string, unknown> {
  return Object.fromEntries(spec.params.map((p) => [p.id, structuredClone(p.default)]));
}

export function visible(p: Param, params: Record<string, unknown>): boolean {
  if (!p.show) return true;
  return Object.entries(p.show).every(([k, v]) => (Array.isArray(v) ? v.includes(String(params[k])) : String(params[k]) === v));
}

// ------------------------------------------------------------------ formatting shared by views and nodes
const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
export function fmtVal(v: unknown, fmt?: string): string {
  if (v == null || v === "") return "—";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v !== "number") return String(v);
  if (!Number.isFinite(v)) return "—";
  switch (fmt) {
    case "pct": return `${(v * 100).toFixed(1)}%`;
    case "pct2": return `${(v * 100).toFixed(2)}%`;
    case "f2": return v.toFixed(2);
    case "f3": return v.toFixed(3);
    case "inr": return `₹${inrFmt.format(v)}`;
    case "int": return inrFmt.format(Math.round(v));
  }
  const a = Math.abs(v);
  if (Number.isInteger(v)) return a >= 1e5 ? inrFmt.format(v) : String(v);
  if (a >= 1e5) return inrFmt.format(v);
  if (a >= 100) return v.toFixed(1);
  if (a >= 1) return v.toFixed(2);
  if (a === 0) return "0";
  return v.toPrecision(3);
}

export const PALETTE = ["#60a5fa", "#22c55e", "#f59e0b", "#f472b6", "#a78bfa", "#2dd4bf", "#f43f5e", "#facc15", "#94a3b8", "#fb923c", "#38bdf8", "#c084fc"];
export const ago = (s: number) => {
  const d = Date.now() / 1000 - s;
  return d < 60 ? "just now" : d < 3600 ? `${Math.round(d / 60)} min ago` : d < 86400 ? `${Math.round(d / 3600)} h ago` : `${Math.round(d / 86400)} d ago`;
};
