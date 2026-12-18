import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { useShallow } from "zustand/react/shallow";
import { api, qs } from "./api/http";
import { market } from "./api/sockets";
import type { Instrument, Quote } from "./api/types";
import { useTerminal } from "./store";

/** Live quotes for keys via the shared market socket (reference counted). */
export function useQuotes(keys: string[]): (Quote | undefined)[] {
  const keyStr = keys.join(",");
  useEffect(() => {
    const ks = keyStr ? keyStr.split(",") : [];
    if (!ks.length) return;
    market.acquire(ks);
    return () => market.release(ks);
  }, [keyStr]);
  return useTerminal(useShallow((s) => keys.map((k) => s.quotes[k])));
}

export function useQuote(key: string | undefined): Quote | undefined {
  return useQuotes(key ? [key] : [])[0];
}

interface PollState<T> {
  data?: T;
  error?: string;
  loading: boolean;
  updatedAt?: number;
}

/** Fetch now and every `ms` while the tab is visible. Keeps the last good value on error. */
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: unknown[]): PollState<T> & { refresh: () => void } {
  const [state, setState] = useState<PollState<T>>({ loading: true });
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const seq = useRef(0);
  const run = useCallback(() => {
    const id = ++seq.current;
    fnRef.current().then(
      (data) => id === seq.current && setState({ data, loading: false, updatedAt: Date.now() }),
      (e: unknown) => id === seq.current && setState((s) => ({ ...s, loading: false, error: e instanceof Error ? e.message : String(e) })),
    );
  }, []);
  useEffect(() => {
    setState((s) => ({ ...s, loading: true, error: undefined }));
    run();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") run();
    }, ms);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, run, ...deps]);
  return { ...state, refresh: run };
}

export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}

/** Instrument metadata, cached in the store. */
export function useInstrument(key: string | undefined): Instrument | undefined {
  const inst = useTerminal((s) => (key ? s.instruments[key] : undefined));
  useEffect(() => {
    if (!key || inst) return;
    let cancelled = false;
    api<Instrument>(`/api/v1/instruments/${encodeURIComponent(key)}`).then(
      (i) => !cancelled && useTerminal.getState().remember([i]),
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [key, inst]);
  return inst;
}

/** Debounced instrument search against the catalog. */
export function useInstrumentSearch(query: string, limit = 12): { results: Instrument[]; loading: boolean } {
  const [results, setResults] = useState<Instrument[]>([]);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setResults([]);
      return;
    }
    setLoading(true);
    let cancelled = false;
    const t = window.setTimeout(() => {
      api<Instrument[]>(`/api/v1/instruments/search?${qs({ q: q.slice(0, 40), limit })}`).then(
        (r) => {
          if (cancelled) return;
          useTerminal.getState().remember(r);
          setResults(r);
          setLoading(false);
        },
        () => !cancelled && setLoading(false),
      );
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
    };
  }, [query, limit]);
  return { results, loading };
}

export interface RowWindow { start: number; end: number; before: number; after: number; row: number }

/**
 * Row windowing for long fixed-pitch tables: only rows in view (plus `overscan` either side) are rendered,
 * so a 500-symbol watchlist reconciles and lays out ~40 rows per update instead of 500. Row pitch is the
 * --row density variable, re-read on scroll, resize and density changes.
 */
export function useRowWindow(ref: RefObject<HTMLElement | null>, count: number, overscan = 10): RowWindow {
  const [view, setView] = useState({ top: 0, height: 0, row: 24 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let raf = 0;
    const measure = () => {
      raf = 0;
      const row = parseFloat(getComputedStyle(el).getPropertyValue("--row")) || 24;
      setView((v) => (v.top === el.scrollTop && v.height === el.clientHeight && v.row === row ? v : { top: el.scrollTop, height: el.clientHeight, row }));
    };
    const schedule = () => { if (!raf) raf = requestAnimationFrame(measure); };
    measure();
    el.addEventListener("scroll", schedule, { passive: true });
    const ro = new ResizeObserver(schedule);
    ro.observe(el);
    const mo = new MutationObserver(schedule);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-density"] });
    return () => {
      el.removeEventListener("scroll", schedule);
      ro.disconnect();
      mo.disconnect();
      if (raf) cancelAnimationFrame(raf);
    };
  }, [ref]);
  const start = Math.min(count, Math.max(0, Math.floor(view.top / view.row) - overscan));
  const end = Math.min(count, Math.ceil((view.top + view.height) / view.row) + overscan);
  return { start, end: Math.max(start, end), before: start * view.row, after: Math.max(0, count - Math.max(start, end)) * view.row, row: view.row };
}

/** Element size via ResizeObserver (for pixel-accurate SVG charts). */
export function useSize<T extends HTMLElement>(): [RefObject<T | null>, { width: number; height: number }] {
  const ref = useRef<T | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const r = entry.contentRect;
      setSize((s) => (Math.abs(s.width - r.width) < 1 && Math.abs(s.height - r.height) < 1 ? s : { width: r.width, height: r.height }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, size];
}
