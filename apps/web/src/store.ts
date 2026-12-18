import { create } from "zustand";
import type { Instrument, Quote, StrategyLeg } from "./api/types";

export interface OptionsState {
  key: string;
  expiry: string | null;
  legs: StrategyLeg[];
  spot: number | null;
  lot: number | null;
}

export type LinkGroup = "A" | "B";
export type WsState = "connecting" | "open" | "closed";
export type PageId = "home" | "equities" | "options" | "futures" | "strategies" | "alerts" | "lab" | "economy" | "portfolio" | "data";
export const PAGES: PageId[] = ["home", "equities", "options", "futures", "strategies", "alerts", "lab", "economy", "portfolio", "data"];
export interface Tile { id: string; type: string; collapsed: boolean }
export const MAX_TILES = 6;
export const DEFAULT_TILES: Tile[] = [
  { id: "t1", type: "chart", collapsed: false }, { id: "t2", type: "watchlist", collapsed: false },
  { id: "t3", type: "liveAlertsMini", collapsed: false }, { id: "t4", type: "strategiesMini", collapsed: false },
  { id: "t5", type: "news", collapsed: false }, { id: "t6", type: "movers", collapsed: false },
];
const TILES_KEY = "nexus.home.v1";
const PREFS_KEY = "nexus.prefs.v2";

function loadTiles(): Tile[] {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(TILES_KEY) : null;
    const t = raw ? JSON.parse(raw) : null;
    if (Array.isArray(t) && t.every((x) => typeof x?.id === "string" && typeof x?.type === "string")) return t.slice(0, MAX_TILES);
  } catch {
    /* corrupt -> defaults */
  }
  return DEFAULT_TILES.map((t) => ({ ...t }));
}
function saveTiles(t: Tile[]) {
  try { localStorage.setItem(TILES_KEY, JSON.stringify(t)); } catch { /* storage full */ }
}
function pageFromHash(): { page: PageId; tab?: string } {
  const h = typeof location !== "undefined" ? location.hash.replace(/^#\/?/, "") : "";
  const [p, tab] = h.split("/");
  return PAGES.includes(p as PageId) ? { page: p as PageId, tab } : { page: "home" };
}
function loadPrefs(): { interval: string; tickerSpeed: "slow" | "normal" | "fast" } {
  try {
    const p = JSON.parse((typeof localStorage !== "undefined" && localStorage.getItem(PREFS_KEY)) || "{}");
    return { interval: typeof p.interval === "string" ? p.interval : "5", tickerSpeed: ["slow", "normal", "fast"].includes(p.tickerSpeed) ? p.tickerSpeed : "normal" };
  } catch {
    return { interval: "5", tickerSpeed: "normal" };
  }
}

export interface Toast {
  id: number;
  kind: "info" | "alert" | "error";
  title: string;
  body?: string;
  simulated?: boolean;
}

interface TerminalState {
  mode: string | null;
  provider: string | null;
  selected: Record<LinkGroup, string>;
  instruments: Record<string, Instrument>;
  quotes: Record<string, Quote>;
  ws: WsState;
  lastQuoteAt: number | null;
  toasts: Toast[];
  paletteOpen: boolean;
  alertsVersion: number;
  page: PageId;
  tabs: Partial<Record<PageId, string>>;
  tiles: Tile[];
  maximized: string | null;
  interval: string;
  tickerSpeed: "slow" | "normal" | "fast";
  setPage(page: PageId, tab?: string): void;
  addTile(type: string): boolean;
  removeTile(id: string): void;
  toggleTile(id: string): void;
  swapTiles(a: string, b: string): void;
  setMaximized(id: string | null): void;
  resetTiles(): void;
  setInterval(interval: string): void;
  setTickerSpeed(speed: "slow" | "normal" | "fast"): void;
  options: OptionsState;
  setOptions(patch: Partial<OptionsState>): void;
  addLeg(leg: StrategyLeg): void;
  updateLeg(i: number, patch: Partial<StrategyLeg>): void;
  removeLeg(i: number): void;
  setMode(mode: string, provider: string): void;
  select(group: LinkGroup, key: string): void;
  remember(list: Instrument[]): void;
  upsertQuotes(list: Quote[]): void;
  setWs(state: WsState): void;
  toast(t: Omit<Toast, "id">): void;
  dismiss(id: number): void;
  setPalette(open: boolean): void;
  bumpAlerts(): void;
}

const SELECT_KEY = "nexus.selected.v1";
const DEFAULT_SELECTION: Record<LinkGroup, string> = { A: "dhan:NSE_EQ:2885", B: "dhan:IDX_I:13" };

function loadSelection(): Record<LinkGroup, string> {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(SELECT_KEY) : null;
    const parsed = raw ? JSON.parse(raw) : null;
    if (parsed && typeof parsed.A === "string" && typeof parsed.B === "string") return parsed;
  } catch {
    /* corrupt value -> defaults */
  }
  return { ...DEFAULT_SELECTION };
}

let toastSeq = 1;

export const useTerminal = create<TerminalState>((set) => ({
  mode: null,
  provider: null,
  selected: loadSelection(),
  instruments: {},
  quotes: {},
  ws: "connecting",
  lastQuoteAt: null,
  toasts: [],
  paletteOpen: false,
  alertsVersion: 0,
  page: pageFromHash().page,
  tabs: pageFromHash().tab ? { [pageFromHash().page]: pageFromHash().tab } : {},
  tiles: loadTiles(),
  maximized: null,
  ...loadPrefs(),
  setPage: (page, tab) =>
    set((s) => {
      const tabs = tab ? { ...s.tabs, [page]: tab } : s.tabs;
      const t = tab ?? tabs[page];
      try { history.replaceState(null, "", `#/${page}${t ? `/${t}` : ""}`); } catch { /* not in a browser */ }
      return { page, tabs, maximized: page === "home" ? s.maximized : null };
    }),
  addTile: (type) => {
    let ok = false;
    set((s) => {
      if (s.tiles.length >= MAX_TILES) return {};
      ok = true;
      const tiles = [...s.tiles, { id: `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`, type, collapsed: false }];
      saveTiles(tiles);
      return { tiles };
    });
    return ok;
  },
  removeTile: (id) => set((s) => { const tiles = s.tiles.filter((t) => t.id !== id); saveTiles(tiles); return { tiles, maximized: s.maximized === id ? null : s.maximized }; }),
  toggleTile: (id) => set((s) => { const tiles = s.tiles.map((t) => (t.id === id ? { ...t, collapsed: !t.collapsed } : t)); saveTiles(tiles); return { tiles }; }),
  swapTiles: (a, b) =>
    set((s) => {
      const i = s.tiles.findIndex((t) => t.id === a), j = s.tiles.findIndex((t) => t.id === b);
      if (i < 0 || j < 0 || i === j) return {};
      const tiles = [...s.tiles];
      [tiles[i], tiles[j]] = [tiles[j], tiles[i]];
      saveTiles(tiles);
      return { tiles };
    }),
  setMaximized: (maximized) => set({ maximized }),
  resetTiles: () => { const tiles = DEFAULT_TILES.map((t) => ({ ...t })); saveTiles(tiles); set({ tiles, maximized: null }); },
  setInterval: (interval) => set((s) => { try { localStorage.setItem(PREFS_KEY, JSON.stringify({ interval, tickerSpeed: s.tickerSpeed })); } catch { /* */ } return { interval }; }),
  setTickerSpeed: (tickerSpeed) => set((s) => { try { localStorage.setItem(PREFS_KEY, JSON.stringify({ interval: s.interval, tickerSpeed })); } catch { /* */ } return { tickerSpeed }; }),
  options: { key: "dhan:IDX_I:13", expiry: null, legs: [], spot: null, lot: null },
  setOptions: (patch) => set((s) => ({ options: { ...s.options, ...patch } })),
  addLeg: (leg) =>
    set((s) => {
      const legs = [...s.options.legs];
      const same = legs.findIndex((l) => l.kind === leg.kind && l.strike === leg.strike && Math.sign(l.lots) === Math.sign(leg.lots));
      if (same >= 0) legs[same] = { ...legs[same], lots: legs[same].lots + leg.lots };
      else if (legs.length < 12) legs.push(leg);
      return { options: { ...s.options, legs } };
    }),
  updateLeg: (i, patch) => set((s) => ({ options: { ...s.options, legs: s.options.legs.map((l, j) => (j === i ? { ...l, ...patch } : l)) } })),
  removeLeg: (i) => set((s) => ({ options: { ...s.options, legs: s.options.legs.filter((_, j) => j !== i) } })),
  setMode: (mode, provider) => set({ mode, provider }),
  select: (group, key) =>
    set((s) => {
      const selected = { ...s.selected, [group]: key };
      try {
        localStorage.setItem(SELECT_KEY, JSON.stringify(selected));
      } catch {
        /* storage full or disabled */
      }
      return { selected };
    }),
  remember: (list) =>
    set((s) => {
      const instruments = { ...s.instruments };
      for (const i of list) instruments[i.key] = i;
      return { instruments };
    }),
  upsertQuotes: (list) =>
    set((s) => {
      if (!list.length) return {};
      const quotes = { ...s.quotes };
      for (const q of list) quotes[q.key] = q;
      return { quotes, lastQuoteAt: Date.now() };
    }),
  setWs: (ws) => set({ ws }),
  toast: (t) =>
    set((s) => {
      const id = toastSeq++;
      return { toasts: [...s.toasts.slice(-4), { ...t, id }] };
    }),
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  setPalette: (paletteOpen) => set({ paletteOpen }),
  bumpAlerts: () => set((s) => ({ alertsVersion: s.alertsVersion + 1 })),
}));
