// Shared pieces for the Futures and Options sections: a visibility-aware poller and small SVG charts
// (volatility smile, open interest by strike, line/area series). Pure SVG keeps them light enough for a wall of 225 smiles.
import { useEffect, useMemo, useRef, useState } from "react";
import { board, type Row } from "./data";
import { num, px, vol } from "./util";

// ------------------------------------------------------------------ data
export function usePoll<T>(url: string | null, ms: number): { data: T | null; err: string | null; at: number } {
  const [state, setState] = useState<{ data: T | null; err: string | null; at: number }>({ data: null, err: null, at: 0 });
  useEffect(() => {
    if (!url) return;
    let alive = true;
    let timer = 0;
    let missed = false;          // a tick was skipped while the tab was hidden: fetch as soon as it is shown
    const run = async () => {
      window.clearTimeout(timer);
      if (document.hidden) {
        missed = true;
      } else {
        missed = false;
        try {
          const res = await fetch(url);
          const j = res.ok ? ((await res.json()) as T) : null;
          if (!alive) return;
          setState(res.ok ? { data: j, err: null, at: Date.now() } : (s) => ({ ...s, err: `${res.status}` }));
        } catch (e) {
          if (alive) setState((s) => ({ ...s, err: (e as Error).message }));
        }
      }
      if (alive) timer = window.setTimeout(run, ms);
    };
    const onShow = () => { if (alive && missed && !document.hidden) run(); };
    document.addEventListener("visibilitychange", onShow);
    setState((s) => (s.data ? s : { data: null, err: null, at: 0 }));
    run();
    return () => { alive = false; window.clearTimeout(timer); document.removeEventListener("visibilitychange", onShow); };
  }, [url, ms]);
  return state;
}

export const BU_CLASS: Record<number, string> = { 1: "lb", 2: "sb", 3: "sc", 4: "lu" };
export const BU_SHORT: Record<number, string> = { 1: "Long buildup", 2: "Short buildup", 3: "Short covering", 4: "Long unwinding" };
export function BuTag({ v }: { v: number | null | undefined }) {
  if (v == null) return <span className="muted">—</span>;
  if (v === 0) return <span className="butag n">Neutral</span>;
  if (v === -1) return <span className="butag n" title="Open interest moved 25% or more in a day: usually the monthly expiry, when the series moves to the next contract">Expiry / roll</span>;
  return <span className={`butag ${BU_CLASS[v]}`}>{BU_SHORT[v]}</span>;
}

export function Age({ s }: { s: number | null | undefined }) {
  if (s == null) return <span className="age none" title="Not fetched yet">not yet</span>;
  const c = s < 15 ? "fresh" : s < 120 ? "ok" : s < 900 ? "stale" : "old";
  const t = s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`;
  return <span className={`age ${c}`} title="Time since this chain was fetched from Dhan">{t} ago</span>;
}

export const oiFmt = (v: number | null | undefined) => vol(v);
export const signed = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);

/** Rollover: share of open interest in the next and far contracts. */
export function rollover(und: string): number | null {
  const l = board.futByUnd.get(und);
  if (!l || !l.length) return null;
  const tot = l.reduce((a, r) => a + (r.oi ?? 0), 0);
  if (!tot) return null;
  return ((tot - (l[0].oi ?? 0)) / tot) * 100;
}

export function spotOf(r: Row): Row | undefined {
  return r.spot ? board.byKey.get(r.spot) : undefined;
}

// ------------------------------------------------------------------ scales
function ticks(lo: number, hi: number, n: number): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

// ------------------------------------------------------------------ smile
export interface SmileData { k: number[]; ce?: (number | null)[]; pe?: (number | null)[]; otm: (number | null)[] }
const OTHER_COLORS = ["#a78bfa", "#f472b6", "#2dd4bf", "#fbbf24"];

export function SmileChart({ s, spot, first, others, h = 300, atm }: {
  s: SmileData; spot: number | null | undefined; first?: SmileData | null; others?: Record<string, SmileData>; h?: number; atm?: number | null;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const W = 760, H = h, L = 44, R = 12, T = 12, B = 28;
  const geo = useMemo(() => {
    const ks = s.k;
    if (ks.length < 2) return null;
    const ys: number[] = [];
    const push = (a?: (number | null)[]) => a?.forEach((v) => { if (v != null) ys.push(v); });
    push(s.otm); push(s.ce); push(s.pe);
    if (first) first.otm.forEach((v, i) => { if (v != null && first.k[i] >= ks[0] && first.k[i] <= ks[ks.length - 1]) ys.push(v); });
    if (!ys.length) return null;
    ys.sort((a, b) => a - b);
    // trim the extreme 2% so one stale far strike does not flatten the curve
    const lo = ys[Math.floor(ys.length * 0.02)], hi = ys[Math.ceil(ys.length * 0.98) - 1];
    const pad = Math.max(0.5, (hi - lo) * 0.12);
    const y0 = Math.max(0, lo - pad), y1 = hi + pad;
    const x0 = ks[0], x1 = ks[ks.length - 1];
    const X = (k: number) => L + ((k - x0) / (x1 - x0)) * (W - L - R);
    const Y = (v: number) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
    return { X, Y, x0, x1, y0, y1 };
  }, [s, first, H]);
  if (!geo) return <div className="empty">No traded strikes with an implied volatility yet.</div>;
  const { X, Y, x0, x1, y0, y1 } = geo;
  const path = (k: number[], v: (number | null)[]) => {
    let d = "";
    let pen = false;
    k.forEach((kk, i) => {
      const y = v[i];
      if (y == null || kk < x0 || kk > x1 || y < y0 || y > y1) { pen = false; return; }   // off-scale: break the line
      d += `${pen ? "L" : "M"}${X(kk).toFixed(1)},${Y(y).toFixed(1)}`;
      pen = true;
    });
    return d;
  };
  const hv = hover != null ? hover : null;
  const onMove = (e: React.MouseEvent) => {
    const box = ref.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    let best = 0, bd = Infinity;
    s.k.forEach((k, i) => { const d = Math.abs(X(k) - x); if (d < bd) { bd = d; best = i; } });
    setHover(best);
  };
  return (
    <div className="smile">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height: H }} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks(y0, y1, 4).map((v) => (
          <g key={`y${v}`}>
            <line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} className="grid" />
            <text x={L - 6} y={Y(v) + 3} textAnchor="end" className="ax">{v.toFixed(v < 10 ? 1 : 0)}%</text>
          </g>
        ))}
        {ticks(x0, x1, 6).map((v) => (
          <text key={`x${v}`} x={X(v)} y={H - 8} textAnchor="middle" className="ax">{v.toLocaleString("en-IN")}</text>
        ))}
        {spot != null && spot >= x0 && spot <= x1 && <>
          <line x1={X(spot)} x2={X(spot)} y1={T} y2={H - B} className="spotline" />
          <text x={X(spot) + 4} y={T + 10} className="ax spot">spot {px(spot)}</text>
        </>}
        {atm != null && atm >= x0 && atm <= x1 && <line x1={X(atm)} x2={X(atm)} y1={H - B - 6} y2={H - B} className="atmtick" />}
        {others && Object.entries(others).map(([e, o], i) => (
          <path key={e} d={path(o.k, o.otm)} className="other" stroke={OTHER_COLORS[i % OTHER_COLORS.length]} />
        ))}
        {first && <path d={path(first.k, first.otm)} className="first" />}
        {s.ce && s.k.map((k, i) => s.ce![i] != null && s.ce![i]! >= y0 && s.ce![i]! <= y1 && <circle key={`c${k}`} cx={X(k)} cy={Y(s.ce![i]!)} r={2.2} className="cedot" />)}
        {s.pe && s.k.map((k, i) => s.pe![i] != null && s.pe![i]! >= y0 && s.pe![i]! <= y1 && <circle key={`p${k}`} cx={X(k)} cy={Y(s.pe![i]!)} r={2.2} className="pedot" />)}
        <path d={path(s.k, s.otm)} className="otm" />
        {hv != null && (
          <g>
            <line x1={X(s.k[hv])} x2={X(s.k[hv])} y1={T} y2={H - B} className="cross" />
            {s.otm[hv] != null && <circle cx={X(s.k[hv])} cy={Y(Math.min(y1, Math.max(y0, s.otm[hv]!)))} r={4} className="hdot" />}
          </g>
        )}
      </svg>
      {hv != null && (
        <div className="tip" style={{ left: `${Math.min(80, (X(s.k[hv]) / W) * 100)}%` }}>
          <b>{s.k[hv].toLocaleString("en-IN")}</b>{spot ? <span className="muted"> · {((s.k[hv] / spot - 1) * 100).toFixed(1)}% from spot</span> : null}
          <div>Smile (OTM) <b>{num(s.otm[hv], 2)}%</b></div>
          {s.ce && <div><i className="sw ce" />Call IV <b>{num(s.ce[hv], 2)}%</b></div>}
          {s.pe && <div><i className="sw pe" />Put IV <b>{num(s.pe[hv], 2)}%</b></div>}
          {first && (() => { const j = first.k.indexOf(s.k[hv]); return j >= 0 && first.otm[j] != null ? <div><i className="sw fi" />First fetch today <b>{num(first.otm[j], 2)}%</b></div> : null; })()}
        </div>
      )}
      <div className="legend">
        <span><i className="sw otm" />Smile (OTM puts below spot, OTM calls above)</span>
        {s.ce && <span><i className="sw ce" />Call IV</span>}
        {s.pe && <span><i className="sw pe" />Put IV</span>}
        {first && <span><i className="sw fi" />First fetch today</span>}
        {others && Object.keys(others).map((e, i) => <span key={e}><i className="sw" style={{ background: OTHER_COLORS[i % OTHER_COLORS.length] }} />{e}</span>)}
      </div>
    </div>
  );
}

/** Tiny smile for the wall: points are [moneyness %, IV]. */
export function MiniSmile({ pts, w = 200, h = 54 }: { pts: [number, number | null][] | undefined; w?: number; h?: number }) {
  const ok = (pts ?? []).filter((p) => p[1] != null) as [number, number][];
  if (ok.length < 3) return <svg viewBox={`0 0 ${w} ${h}`} className="mini" />;
  const xs = ok.map((p) => p[0]), ys = ok.map((p) => p[1]).sort((a, b) => a - b);
  const x0 = Math.min(...xs), x1 = Math.max(...xs);
  const y0 = ys[0], y1 = ys[ys.length - 1] === y0 ? y0 + 1 : ys[ys.length - 1];
  const X = (x: number) => 2 + ((x - x0) / (x1 - x0 || 1)) * (w - 4);
  const Y = (y: number) => 3 + (1 - (y - y0) / (y1 - y0)) * (h - 6);
  const d = ok.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="mini">
      {x0 < 0 && x1 > 0 && <line x1={X(0)} x2={X(0)} y1={0} y2={h} className="spotline" />}
      <path d={d} className="otm" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

// ------------------------------------------------------------------ OI by strike
export function OIChart({ rows, spot, maxPain, h = 240 }: {
  rows: { k: number; ce: number; pe: number; cec: number; pec: number }[]; spot?: number | null; maxPain?: number | null; h?: number;
}) {
  const [hover, setHover] = useState<number | null>(null);
  if (!rows.length) return <div className="empty">No open interest yet.</div>;
  const W = 760, H = h, L = 46, R = 8, T = 10, B = 26;
  const max = Math.max(1, ...rows.map((r) => Math.max(r.ce, r.pe, r.ce - Math.min(0, r.cec), r.pe - Math.min(0, r.pec))));
  const bw = (W - L - R) / rows.length;
  const Y = (v: number) => T + (1 - v / max) * (H - T - B);
  const k0 = rows[0].k, k1 = rows[rows.length - 1].k;
  const X = (k: number) => L + ((k - k0) / (k1 - k0 || 1)) * (W - L - R - bw) + bw / 2;
  const every = Math.max(1, Math.ceil(rows.length / 10));
  return (
    <div className="smile">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height: H }} onMouseLeave={() => setHover(null)}>
        {ticks(0, max, 4).map((v) => (
          <g key={v}><line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} className="grid" /><text x={L - 6} y={Y(v) + 3} textAnchor="end" className="ax">{vol(v)}</text></g>
        ))}
        {rows.map((r, i) => {
          const x = X(r.k);
          const w = Math.max(1, bw * 0.38);
          return (
            <g key={r.k} onMouseEnter={() => setHover(i)}>
              <rect x={x - bw / 2} y={T} width={bw} height={H - T - B} fill="transparent" />
              <rect x={x - w - 0.5} y={Y(r.ce)} width={w} height={Y(0) - Y(r.ce)} className="cebar" />
              <rect x={x + 0.5} y={Y(r.pe)} width={w} height={Y(0) - Y(r.pe)} className="pebar" />
              {r.cec > 0 && <rect x={x - w - 0.5} y={Y(r.ce)} width={w} height={Y(r.ce - r.cec) - Y(r.ce)} className="addbar" />}
              {r.pec > 0 && <rect x={x + 0.5} y={Y(r.pe)} width={w} height={Y(r.pe - r.pec) - Y(r.pe)} className="addbar" />}
              {i % every === 0 && <text x={x} y={H - 8} textAnchor="middle" className="ax">{r.k.toLocaleString("en-IN")}</text>}
            </g>
          );
        })}
        {spot != null && spot >= k0 && spot <= k1 && <line x1={X(spot)} x2={X(spot)} y1={T} y2={H - B} className="spotline" />}
        {maxPain != null && maxPain >= k0 && maxPain <= k1 && <>
          <line x1={X(maxPain)} x2={X(maxPain)} y1={T} y2={H - B} className="mpline" />
          <text x={X(maxPain) + 3} y={T + 9} className="ax mp">max pain</text></>}
      </svg>
      {hover != null && (
        <div className="tip" style={{ left: `${Math.min(78, (X(rows[hover].k) / W) * 100)}%` }}>
          <b>{rows[hover].k.toLocaleString("en-IN")}</b>
          <div><i className="sw ceb" />Call OI <b>{vol(rows[hover].ce)}</b> <span className={rows[hover].cec >= 0 ? "up" : "dn"}>{rows[hover].cec >= 0 ? "+" : ""}{vol(rows[hover].cec)}</span></div>
          <div><i className="sw peb" />Put OI <b>{vol(rows[hover].pe)}</b> <span className={rows[hover].pec >= 0 ? "up" : "dn"}>{rows[hover].pec >= 0 ? "+" : ""}{vol(rows[hover].pec)}</span></div>
        </div>
      )}
      <div className="legend"><span><i className="sw ceb" />Call OI (resistance)</span><span><i className="sw peb" />Put OI (support)</span><span><i className="sw add" />Added today</span><span><i className="sw spot" />Spot</span>{maxPain != null && <span><i className="sw mp" />Max pain</span>}</div>
    </div>
  );
}

// ------------------------------------------------------------------ line / area
export interface Series { pts: [number, number][]; color: string; label: string; area?: boolean; right?: boolean; fmt?: (v: number) => string }
export function LineChart({ series, h = 200, xfmt }: { series: Series[]; h?: number; xfmt?: (x: number) => string }) {
  const [hover, setHover] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  const all = series.flatMap((s) => s.pts.map((p) => p[0]));
  if (all.length < 2) return <div className="empty">Not enough data yet.</div>;
  const W = 760, H = h, L = 50, T = 10, B = 24;
  const hasRight = series.some((s) => s.right);
  const R = hasRight ? 56 : 10;
  const x0 = Math.min(...all), x1 = Math.max(...all);
  const X = (x: number) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
  const rng = (ss: Series[]) => {
    const v = ss.flatMap((s) => s.pts.map((p) => p[1]));
    if (!v.length) return [0, 1];
    let lo = Math.min(...v), hi = Math.max(...v);
    if (hi === lo) { hi += 1; lo -= 1; }
    const pad = (hi - lo) * 0.08;
    return [lo - pad, hi + pad];
  };
  const [l0, l1] = rng(series.filter((s) => !s.right));
  const [r0, r1] = rng(series.filter((s) => s.right));
  const Y = (v: number, right?: boolean) => {
    const [a, b] = right ? [r0, r1] : [l0, l1];
    return T + (1 - (v - a) / (b - a)) * (H - T - B);
  };
  const left = series.find((s) => !s.right), right = series.find((s) => s.right);
  const ref0 = series[0].pts;
  const onMove = (e: React.MouseEvent) => {
    const box = ref.current!.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    let best = 0, bd = Infinity;
    ref0.forEach((p, i) => { const d = Math.abs(X(p[0]) - x); if (d < bd) { bd = d; best = i; } });
    setHover(best);
  };
  return (
    <div className="smile">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ height: H }} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {left && ticks(l0, l1, 4).map((v) => (
          <g key={`l${v}`}><line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} className="grid" /><text x={L - 6} y={Y(v) + 3} textAnchor="end" className="ax">{left.fmt ? left.fmt(v) : v.toFixed(1)}</text></g>
        ))}
        {right && ticks(r0, r1, 4).map((v) => (
          <text key={`r${v}`} x={W - R + 6} y={Y(v, true) + 3} className="ax">{right.fmt ? right.fmt(v) : v.toFixed(1)}</text>
        ))}
        {xfmt && ticks(x0, x1, 5).map((v) => <text key={`x${v}`} x={X(v)} y={H - 6} textAnchor="middle" className="ax">{xfmt(v)}</text>)}
        {series.map((s, i) => {
          const d = s.pts.map((p, j) => `${j ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1], s.right).toFixed(1)}`).join("");
          return (
            <g key={i}>
              {s.area && s.pts.length > 1 && <path d={`${d}L${X(s.pts[s.pts.length - 1][0])},${H - B}L${X(s.pts[0][0])},${H - B}Z`} fill={s.color} opacity={0.12} />}
              <path d={d} fill="none" stroke={s.color} strokeWidth={1.6} vectorEffect="non-scaling-stroke" />
            </g>
          );
        })}
        {hover != null && ref0[hover] && <line x1={X(ref0[hover][0])} x2={X(ref0[hover][0])} y1={T} y2={H - B} className="cross" />}
      </svg>
      {hover != null && ref0[hover] && (
        <div className="tip" style={{ left: `${Math.min(76, (X(ref0[hover][0]) / W) * 100)}%` }}>
          {xfmt && <b>{xfmt(ref0[hover][0])}</b>}
          {series.map((s, i) => { const p = s.pts[Math.min(hover, s.pts.length - 1)]; return p ? <div key={i}><i className="sw" style={{ background: s.color }} />{s.label} <b>{s.fmt ? s.fmt(p[1]) : p[1].toFixed(2)}</b></div> : null; })}
        </div>
      )}
      <div className="legend">{series.map((s, i) => <span key={i}><i className="sw" style={{ background: s.color }} />{s.label}{s.right ? " (right axis)" : ""}</span>)}</div>
    </div>
  );
}

export const hm = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
export const dm = (ms: number) => new Date(ms).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short" });
