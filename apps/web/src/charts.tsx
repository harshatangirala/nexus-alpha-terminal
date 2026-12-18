// Small pixel-accurate SVG charts (no extra charting dependency).
import { useId, useState, type MouseEvent } from "react";
import { useSize } from "./hooks";

const PAD = { l: 52, r: 10, t: 10, b: 20 };

function ticks(min: number, max: number, n = 5): number[] {
  if (!(max > min)) return [min];
  const raw = (max - min) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(Number(v.toFixed(10)));
  return out;
}

const full = (v: number) => new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(v);
const compact = (v: number) => new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 1 }).format(v);

export interface Marker { x: number; label: string; color: string; dashed?: boolean }

/** Strategy payoff: expiry P&L (solid) and T+0 (dashed) over an underlying grid. */
export function PayoffChart({ grid, expiry, now, markers, height = 170 }: { grid: number[]; expiry: number[]; now: number[]; markers: Marker[]; height?: number }) {
  const [ref, size] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const w = Math.max(size.width, 200), h = height;
  if (!grid.length) return <div ref={ref} style={{ height }} />;
  const xs = (v: number) => PAD.l + ((v - grid[0]) / (grid[grid.length - 1] - grid[0])) * (w - PAD.l - PAD.r);
  const all = [...expiry, ...now, 0];
  let lo = Math.min(...all), hi = Math.max(...all);
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const padY = (hi - lo) * 0.08;
  lo -= padY; hi += padY;
  const ys = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo)) * (h - PAD.t - PAD.b);
  const path = (vals: number[]) => vals.map((v, i) => `${i ? "L" : "M"}${xs(grid[i]).toFixed(1)},${ys(v).toFixed(1)}`).join("");
  const zero = ys(0);
  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - box.left;
    let best = 0;
    for (let i = 1; i < grid.length; i++) if (Math.abs(xs(grid[i]) - x) < Math.abs(xs(grid[best]) - x)) best = i;
    setHover(best);
  };
  return (
    <div ref={ref} className="svgchart" style={{ height }}>
      <svg width={w} height={h} onMouseMove={onMove} onMouseLeave={() => setHover(null)} role="img" aria-label="Strategy payoff chart">
        <defs>
          <clipPath id={`${uid}a`}><rect x={0} y={0} width={w} height={Math.max(0, zero)} /></clipPath>
          <clipPath id={`${uid}b`}><rect x={0} y={zero} width={w} height={Math.max(0, h - zero)} /></clipPath>
        </defs>
        {ticks(lo, hi, 4).map((t) => (
          <g key={t}><line x1={PAD.l} x2={w - PAD.r} y1={ys(t)} y2={ys(t)} className="grid" />
            <text x={PAD.l - 6} y={ys(t) + 3} textAnchor="end" className="axis">{compact(t)}</text></g>
        ))}
        {ticks(grid[0], grid[grid.length - 1], 6).map((t) => (
          <text key={t} x={xs(t)} y={h - 5} textAnchor="middle" className="axis">{full(t)}</text>
        ))}
        <line x1={PAD.l} x2={w - PAD.r} y1={zero} y2={zero} className="zero" />
        <path d={path(expiry)} className="pnl up-line" clipPath={`url(#${uid}a)`} />
        <path d={path(expiry)} className="pnl down-line" clipPath={`url(#${uid}b)`} />
        <path d={path(now)} className="pnl now-line" />
        {markers.map((m, i) => (
          <g key={i}><line x1={xs(m.x)} x2={xs(m.x)} y1={PAD.t} y2={h - PAD.b} stroke={m.color} strokeDasharray={m.dashed ? "3 3" : undefined} strokeWidth={1} />
            <text x={xs(m.x) + 3} y={PAD.t + 9 + (i % 3) * 10} className="axis" fill={m.color}>{m.label}</text></g>
        ))}
        {hover !== null && (
          <g><line x1={xs(grid[hover])} x2={xs(grid[hover])} y1={PAD.t} y2={h - PAD.b} className="cross" />
            <circle cx={xs(grid[hover])} cy={ys(expiry[hover])} r={3} className="dot-exp" />
            <circle cx={xs(grid[hover])} cy={ys(now[hover])} r={3} className="dot-now" /></g>
        )}
      </svg>
      {hover !== null && (
        <div className="svg-tip num">
          S {grid[hover].toFixed(1)} · expiry {expiry[hover] >= 0 ? "+" : ""}{expiry[hover].toFixed(0)} · T+0 {now[hover] >= 0 ? "+" : ""}{now[hover].toFixed(0)}
        </div>
      )}
    </div>
  );
}

/** Open interest by strike: calls vs puts, with spot / max-pain markers. */
export function OiProfile({ strikes, calls, puts, markers, height = 130 }: { strikes: number[]; calls: number[]; puts: number[]; markers: Marker[]; height?: number }) {
  const [ref, size] = useSize<HTMLDivElement>();
  const w = Math.max(size.width, 200), h = height;
  if (!strikes.length) return <div ref={ref} style={{ height }} />;
  const n = strikes.length;
  const band = (w - PAD.l - PAD.r) / n;
  const max = Math.max(1, ...calls, ...puts);
  const ys = (v: number) => PAD.t + (1 - v / max) * (h - PAD.t - PAD.b);
  // Strikes are not evenly spaced far from the money: interpolate on the bar index, not the strike value.
  const xOf = (k: number) => {
    let i = 0;
    while (i < n - 2 && strikes[i + 1] < k) i++;
    const span = strikes[i + 1] - strikes[i];
    const frac = n > 1 && span > 0 ? Math.min(1, Math.max(0, (k - strikes[i]) / span)) : 0;
    return PAD.l + band / 2 + (i + frac) * band;
  };
  const every = Math.max(1, Math.ceil(n / 8));
  return (
    <div ref={ref} className="svgchart" style={{ height }}>
      <svg width={w} height={h} role="img" aria-label="Open interest by strike">
        {ticks(0, max, 3).map((t) => (
          <g key={t}><line x1={PAD.l} x2={w - PAD.r} y1={ys(t)} y2={ys(t)} className="grid" />
            <text x={PAD.l - 6} y={ys(t) + 3} textAnchor="end" className="axis">{compact(t)}</text></g>
        ))}
        {strikes.map((k, i) => {
          const x0 = PAD.l + i * band;
          const bw = Math.max(1, band / 2 - 1);
          return (
            <g key={k}>
              <rect x={x0 + 1} y={ys(calls[i])} width={bw} height={Math.max(0, h - PAD.b - ys(calls[i]))} className="bar-call" />
              <rect x={x0 + 1 + bw} y={ys(puts[i])} width={bw} height={Math.max(0, h - PAD.b - ys(puts[i]))} className="bar-put" />
              {i % every === 0 && <text x={x0 + band / 2} y={h - 5} textAnchor="middle" className="axis">{k}</text>}
            </g>
          );
        })}
        {markers.map((m, i) => (
          <g key={i}><line x1={xOf(m.x)} x2={xOf(m.x)} y1={PAD.t} y2={h - PAD.b} stroke={m.color} strokeDasharray={m.dashed ? "3 3" : undefined} />
            <text x={xOf(m.x) + 3} y={PAD.t + 9 + i * 10} className="axis" fill={m.color}>{m.label}</text></g>
        ))}
      </svg>
    </div>
  );
}

/** Cumulative displayed depth: bids step down-left from the best bid, asks step up-right from the best ask. */
export function DepthCurve({ bids, asks, height = 120 }: { bids: [number, number][]; asks: [number, number][]; height?: number }) {
  const [ref, size] = useSize<HTMLDivElement>();
  const w = Math.max(size.width, 160), h = height;
  if (!bids.length && !asks.length) return <div ref={ref} style={{ height }} />;
  const pts = [...bids, ...asks];
  const pMin = Math.min(...pts.map((p) => p[0])), pMax = Math.max(...pts.map((p) => p[0]));
  const qMax = Math.max(1, ...pts.map((p) => p[1]));
  const L = 44, R = 8, T = 6, B = 18;
  const xs = (p: number) => L + ((p - pMin) / Math.max(1e-9, pMax - pMin)) * (w - L - R);
  const ys = (q: number) => T + (1 - q / qMax) * (h - T - B);
  const step = (side: [number, number][]) => side.map(([p, q], i) => `${i ? "L" : "M"}${xs(p).toFixed(1)},${ys(i ? side[i - 1][1] : 0).toFixed(1)}L${xs(p).toFixed(1)},${ys(q).toFixed(1)}`).join("");
  return (
    <div ref={ref} className="svgchart" style={{ height }}>
      <svg width={w} height={h} role="img" aria-label="Cumulative depth curve">
        {ticks(0, qMax, 2).map((t) => <g key={t}><line x1={L} x2={w - R} y1={ys(t)} y2={ys(t)} className="grid" /><text x={L - 5} y={ys(t) + 3} textAnchor="end" className="axis">{compact(t)}</text></g>)}
        <path d={step(bids)} className="pnl up-line" />
        <path d={step(asks)} className="pnl down-line" />
        <text x={L} y={h - 4} className="axis">{pMin.toFixed(2)}</text>
        <text x={w - R} y={h - 4} textAnchor="end" className="axis">{pMax.toFixed(2)}</text>
      </svg>
    </div>
  );
}

export interface BookFrame { mid: number | null; bids: [number, number][]; asks: [number, number][] }

/** Liquidity heatmap over locally collected snapshots: x = time (oldest left), y = price, colour = displayed size. */
export function LiquidityHeatmap({ frames, tick, rows = 30, height = 150 }: { frames: BookFrame[]; tick: number; rows?: number; height?: number }) {
  const [ref, size] = useSize<HTMLDivElement>();
  const w = Math.max(size.width, 160), h = height;
  const draw = (canvas: HTMLCanvasElement | null) => {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, w, h);
    const last = [...frames].reverse().find((f) => f.mid !== null);
    if (!last || last.mid === null || !(tick > 0)) return;
    const centre = Math.round(last.mid / tick) * tick;
    const lo = centre - (rows / 2) * tick;
    const cellW = w / Math.max(1, frames.length), cellH = h / rows;
    const qMax = Math.max(1, ...frames.flatMap((f) => [...f.bids, ...f.asks].map((l) => l[1])));
    const css = getComputedStyle(document.documentElement);
    const green = css.getPropertyValue("--green").trim() || "#39d9a0", rose = css.getPropertyValue("--rose").trim() || "#fb7185";
    frames.forEach((f, x) => {
      for (const [side, color] of [[f.bids, green], [f.asks, rose]] as const) {
        for (const [p, q] of side) {
          const row = Math.round((p - lo) / tick);
          if (row < 0 || row >= rows) continue;
          ctx.globalAlpha = Math.min(1, 0.08 + Math.log1p(q) / Math.log1p(qMax));
          ctx.fillStyle = color;
          ctx.fillRect(x * cellW, h - (row + 1) * cellH, Math.ceil(cellW), Math.ceil(cellH));
        }
      }
      if (f.mid !== null) {
        ctx.globalAlpha = 0.9;
        ctx.fillStyle = css.getPropertyValue("--text").trim() || "#0f1b2d";
        ctx.fillRect(x * cellW, h - ((f.mid - lo) / tick + 0.5) * cellH, Math.ceil(cellW), 1);
      }
    });
    ctx.globalAlpha = 1;
  };
  return (
    <div ref={ref} className="svgchart" style={{ height }}>
      <canvas ref={draw} width={w} height={h} role="img" aria-label="Liquidity heatmap of displayed depth over time" />
    </div>
  );
}
