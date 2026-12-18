// Tangirala Terminal data layer: one WebSocket (/ws/tt) carries the whole board.
// Rows live in a mutable map (cheap updates at stream rate); React re-renders on a throttled `tick`.
import { create } from "zustand";

export type Kind = "S" | "I" | "E" | "F" | "O";
export interface Row {
  i: number;
  key: string;
  sym: string;
  kind: Kind;
  name: string;
  industry: string;
  bucket: string;
  idx: string[];
  last: number | null; chg: number | null; vol: number | null; val: number | null; atp: number | null;
  op: number | null; hi: number | null; lo: number | null; pc: number | null; r5: number | null; r15: number | null;
  rvol: number | null; bp: number | null; rsi: number | null; tr: number | null; w52: number | null; gap: number | null;
  sc: number | null; vw: number | null; t: number | null;
  oi: number | null; oic: number | null; bas: number | null; basp: number | null; cry: number | null; bu: number | null;
  dte: number | null;
  fl: number; ft: number;          // last price flash direction and time
  // futures rows: underlying symbol, its row key, expiry, series (1 near, 2 next, 3 far), lot, underlying kind, instrument
  und?: string; spot?: string; exp?: string; ser?: number; lot?: number; uk?: string; inst?: string;
}
export interface IndexInfo {
  id: string; name: string; long: string; group: string; family: string | null; key: string | null;
  members: string[]; listed: number; unmapped: number; source: "dhan" | "constituents" | "none";
}
export interface Alert {
  id: number; ts: number; day: string; key: string; sym: string; kind: Kind; rule: string; dir: number; sev: number;
  title: string; detail: string; price: number | null; chg: number | null;
  x: { rvol?: number | null; r5?: number | null; r15?: number | null; step?: number };
}
export interface Status {
  state: string; rows: number; stocks: number; indices: number; live_index_rows: number;
  seed: { ctx_done: number; ctx_total: number; bars_done: number; bars_total: number; errors: number; finished: string | null };
  scan_ms: number; alerts_today: number; market_open: boolean; server_time?: string;
}
interface Meta {
  groups: { id: string; label: string }[];
  buckets: { id: string; label: string; index: string | null }[];
  indices: IndexInfo[];
  fields: string[];
  rules: Record<string, string>;
  rows: [string, string, Kind][];
  stocks: Record<string, [string, string, string, string[]]>;
  ew: Record<string, string>;
  futs: Record<string, [string, string, string, number, number, string, string]>;
  buildup: Record<string, string>;
}

const FIELD_KEYS = ["last", "chg", "vol", "val", "atp", "op", "hi", "lo", "pc", "r5", "r15", "rvol", "bp", "rsi", "tr", "w52",
  "gap", "sc", "vw", "t", "oi", "oic", "bas", "basp", "cry", "bu", "dte"] as const;

export const board = {
  rows: [] as Row[],
  byKey: new Map<string, Row>(),
  indices: [] as IndexInfo[],
  indexById: new Map<string, IndexInfo>(),
  indexRow: new Map<string, Row>(),       // index id -> its row (live or equal-weighted)
  groups: [] as Meta["groups"],
  buckets: [] as Meta["buckets"],
  rules: {} as Record<string, string>,
  alerts: [] as Alert[],
  alertsByKey: new Map<string, Alert[]>(),
  sparks: new Map<number, number[]>(),
  listeners: new Map<string, Set<(r: Row) => void>>(),
  futs: [] as Row[],
  futByUnd: new Map<string, Row[]>(),     // underlying symbol -> [near, next, far]
  buildup: {} as Record<string, string>,
};

/** A chartable contract that is not a board row (an option from a chain): registered on demand for the drawer. */
export function contractRow(key: string, sym: string, inst: string, last: number | null, pc: number | null): Row {
  const r: Row = {
    i: -1, key, sym, kind: "O", name: sym, industry: "", bucket: "", idx: [], last, chg: last != null && pc ? (last / pc - 1) * 100 : null,
    vol: null, val: null, atp: null, op: null, hi: null, lo: null, pc, r5: null, r15: null, rvol: null, bp: null, rsi: null, tr: null,
    w52: null, gap: null, sc: null, vw: null, t: null, oi: null, oic: null, bas: null, basp: null, cry: null, bu: null, dte: null,
    fl: 0, ft: 0, inst,
  };
  board.byKey.set(key, r);
  return r;
}

export function onRow(key: string, fn: (r: Row) => void): () => void {
  let set = board.listeners.get(key);
  if (!set) board.listeners.set(key, (set = new Set()));
  set.add(fn);
  return () => set!.delete(fn);
}

type Conn = "connecting" | "live" | "reconnecting" | "offline";
interface UI {
  tick: number;
  ready: boolean;
  conn: Conn;
  status: Status | null;
  alertTick: number;
  toasts: Alert[];
  chartKey: string | null;
  setChart: (k: string | null) => void;
  dismiss: (id: number) => void;
}
export const useTT = create<UI>((set) => ({
  tick: 0,
  ready: false,
  conn: "connecting",
  status: null,
  alertTick: 0,
  toasts: [],
  chartKey: null,
  setChart: (k) => set({ chartKey: k }),
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}));

// ------------------------------------------------------------------ preferences
export interface Prefs { sound: boolean; minSev: number; desktop: boolean; pinned: boolean; watch: string[] }
const PREF_KEY = "tt.prefs";
export const usePrefs = create<Prefs & { set: (p: Partial<Prefs>) => void; toggleWatch: (k: string) => void }>((set, get) => {
  let saved: Partial<Prefs> = {};
  try { saved = JSON.parse(localStorage.getItem(PREF_KEY) ?? "{}"); } catch { /* fresh */ }
  const save = () => {
    const { sound, minSev, desktop, pinned, watch } = get();
    localStorage.setItem(PREF_KEY, JSON.stringify({ sound, minSev, desktop, pinned, watch }));
  };
  return {
    sound: saved.sound ?? true, minSev: saved.minSev ?? 2, desktop: saved.desktop ?? false,
    pinned: saved.pinned ?? true, watch: saved.watch ?? [],
    set: (p) => { set(p); save(); },
    toggleWatch: (k) => { const w = get().watch; set({ watch: w.includes(k) ? w.filter((x) => x !== k) : [...w, k] }); save(); },
  };
});

// ------------------------------------------------------------------ apply messages
function applyMeta(m: Meta) {
  board.groups = m.groups;
  board.buckets = m.buckets;
  board.rules = m.rules;
  board.indices = m.indices;
  board.indexById = new Map(m.indices.map((i) => [i.id, i]));
  board.rows = m.rows.map(([key, sym, kind], i) => {
    const s = m.stocks[key];
    const r: Row = {
      i, key, sym, kind, name: s ? s[0] : sym, industry: s ? s[1] : "", bucket: s ? s[2] : "", idx: s ? s[3] : [],
      last: null, chg: null, vol: null, val: null, atp: null, op: null, hi: null, lo: null, pc: null, r5: null, r15: null,
      rvol: null, bp: null, rsi: null, tr: null, w52: null, gap: null, sc: null, vw: null, t: null, fl: 0, ft: 0,
      oi: null, oic: null, bas: null, basp: null, cry: null, bu: null, dte: null,
    };
    const f = m.futs?.[key];
    if (f) {
      [r.und, r.spot, r.exp, r.ser, r.lot, r.uk, r.inst] = f;
      r.name = `${f[0]} futures · ${f[2]}`;
      r.industry = f[5] === "I" ? "Index futures" : "Stock futures";
    }
    return r;
  });
  board.futs = board.rows.filter((r) => r.kind === "F");
  board.futByUnd = new Map();
  for (const r of board.futs) {
    let l = board.futByUnd.get(r.und!);
    if (!l) board.futByUnd.set(r.und!, (l = []));
    l.push(r);
  }
  for (const l of board.futByUnd.values()) l.sort((a, b) => (a.ser ?? 0) - (b.ser ?? 0));
  board.buildup = m.buildup ?? {};
  board.byKey = new Map(board.rows.map((r) => [r.key, r]));
  board.indexRow = new Map();
  for (const ix of m.indices) {
    const r = ix.key ? board.byKey.get(ix.key) : board.byKey.get(`ew:${ix.id}`);
    if (r) {
      board.indexRow.set(ix.id, r);
      if (r.kind !== "S") { r.name = ix.long; r.industry = ix.group; }
    }
  }
}

function applyRows(rows: unknown[][]) {
  const now = Date.now();
  for (const a of rows) {
    const r = board.rows[a[0] as number];
    if (!r) continue;
    const prev = r.last;
    for (let f = 0; f < FIELD_KEYS.length; f++) (r as unknown as Record<string, unknown>)[FIELD_KEYS[f]] = a[f + 1];
    if (prev != null && r.last != null && r.last !== prev) { r.fl = r.last > prev ? 1 : -1; r.ft = now; }
    const ls = board.listeners.get(r.key);
    if (ls) for (const fn of ls) fn(r);
  }
}

function addAlerts(items: Alert[], live: boolean) {
  for (const a of items) {
    board.alerts.push(a);
    let l = board.alertsByKey.get(a.key);
    if (!l) board.alertsByKey.set(a.key, (l = []));
    l.push(a);
  }
  if (board.alerts.length > 5000) board.alerts.splice(0, board.alerts.length - 5000);
  if (!live) return;
  const p = usePrefs.getState();
  const fresh = items.filter((a) => a.sev >= p.minSev && Date.now() - a.ts < 20_000);
  if (!fresh.length) return;
  const watch = new Set(p.watch);
  useTT.setState((s) => ({ toasts: [...fresh.slice(-4).reverse(), ...s.toasts].slice(0, 6) }));
  if (p.sound) beep(fresh[fresh.length - 1].dir, fresh.some((a) => a.sev >= 3 || watch.has(a.key)));
  if (p.desktop && document.hidden && "Notification" in window && Notification.permission === "granted") {
    for (const a of fresh.slice(-3)) new Notification(a.title, { body: a.detail, tag: `tt-${a.id}` });
  }
}

let audio: AudioContext | null = null;
export function beep(dir: number, strong: boolean) {
  try {
    audio ??= new AudioContext();
    const t = audio.currentTime;
    const notes = dir >= 0 ? [660, 880] : [520, 390];
    notes.forEach((f, n) => {
      const o = audio!.createOscillator();
      const g = audio!.createGain();
      o.frequency.value = f;
      o.type = "sine";
      g.gain.setValueAtTime(0.0001, t + n * 0.12);
      g.gain.exponentialRampToValueAtTime(strong ? 0.18 : 0.08, t + n * 0.12 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + n * 0.12 + 0.11);
      o.connect(g).connect(audio!.destination);
      o.start(t + n * 0.12);
      o.stop(t + n * 0.12 + 0.12);
    });
  } catch { /* audio blocked until the first click */ }
}

// ------------------------------------------------------------------ connection
let ws: WebSocket | null = null;
let attempt = 0;
let dirty = false;
let liveSince = 0;

export function connect() {
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/tt`;
  useTT.setState({ conn: attempt ? "reconnecting" : "connecting" });
  ws = new WebSocket(url);
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data as string);
    switch (m.type) {
      case "meta":
        applyMeta(m as Meta);
        break;
      case "snap":
        board.alerts = [];
        board.alertsByKey = new Map();
        applyRows(m.rows);
        addAlerts(m.alerts, false);
        board.sparks = new Map(Object.entries(m.sparks as Record<string, number[]>).map(([k, v]) => [Number(k), v]));
        liveSince = Date.now();
        useTT.setState((s) => ({ ready: true, conn: "live", tick: s.tick + 1, alertTick: s.alertTick + 1 }));
        attempt = 0;
        break;
      case "d":
        applyRows(m.rows);
        dirty = true;
        break;
      case "alerts":
        addAlerts(m.items, Date.now() - liveSince > 3000);
        useTT.setState((s) => ({ alertTick: s.alertTick + 1 }));
        break;
      case "spark":
        board.sparks = new Map(Object.entries(m.items as Record<string, number[]>).map(([k, v]) => [Number(k), v]));
        dirty = true;
        break;
      case "status":
        useTT.setState({ status: m as Status });
        break;
    }
  };
  ws.onclose = () => {
    ws = null;
    attempt += 1;
    useTT.setState({ conn: attempt > 5 ? "offline" : "reconnecting" });
    window.setTimeout(connect, Math.min(15_000, 600 * 2 ** Math.min(attempt, 5)));
  };
  ws.onerror = () => ws?.close();
}

// Throttled repaint: at most every 500 ms, only when something changed and the tab is visible.
window.setInterval(() => {
  if (dirty && !document.hidden) {
    dirty = false;
    useTT.setState((s) => ({ tick: s.tick + 1 }));
  }
}, 500);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) dirty = true;
});
