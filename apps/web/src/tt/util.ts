import { board, type Row } from "./data";

const nf2 = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const px = (v: number | null | undefined) => (v == null ? "—" : nf2.format(v));
export const pct = (v: number | null | undefined, d = 2) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);
export const num = (v: number | null | undefined, d = 1) => (v == null ? "—" : v.toFixed(d));
export function vol(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v < 0) return `−${vol(-v)}`;
  if (v >= 1e7) return `${(v / 1e7).toFixed(2)} Cr`;
  if (v >= 1e5) return `${(v / 1e5).toFixed(2)} L`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}
/** Signed compact quantity (OI change): +1.20 L, −81.6K. */
export const svol = (v: number | null | undefined) => (v == null ? "—" : v > 0 ? `+${vol(v)}` : vol(v));
export const crore = (v: number | null | undefined) => (v == null ? "—" : v >= 1000 ? `₹${(v / 1000).toFixed(2)}K Cr` : `₹${v.toFixed(v >= 100 ? 0 : 1)} Cr`);
export const cls = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "dn");
export const timeHM = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });

export const stocks = (): Row[] => board.rows.filter((r) => r.kind === "S");
export const live = (r: Row) => r.last != null || r.chg != null;

export function membersOf(indexId: string): Row[] {
  const ix = board.indexById.get(indexId);
  if (!ix) return [];
  const out: Row[] = [];
  for (const k of ix.members) {
    const r = board.byKey.get(k);
    if (r) out.push(r);
  }
  return out;
}

export function bucketRows(bucket: string): Row[] {
  const all = stocks();
  if (bucket === "ALL") return all.filter((r) => r.bucket !== "OTHER");
  if (bucket === "EVERY") return all;
  return all.filter((r) => r.bucket === bucket);
}

export function movers(rows: Row[], n: number): { up: Row[]; down: Row[] } {
  const ok = rows.filter((r) => r.chg != null);
  const up = [...ok].sort((a, b) => b.chg! - a.chg!).slice(0, n).filter((r) => r.chg! > 0);
  const down = [...ok].sort((a, b) => a.chg! - b.chg!).slice(0, n).filter((r) => r.chg! < 0);
  return { up, down };
}

export interface Breadth { adv: number; dec: number; unch: number; n: number; avg: number | null; vwap: number | null }
export function breadth(rows: Row[]): Breadth {
  let adv = 0, dec = 0, unch = 0, sum = 0, n = 0, vwUp = 0, vwN = 0;
  for (const r of rows) {
    if (r.chg == null) continue;
    n++;
    sum += r.chg;
    if (r.chg > 0.0001) adv++;
    else if (r.chg < -0.0001) dec++;
    else unch++;
    if (r.vw != null) { vwN++; if (r.vw > 0) vwUp++; }
  }
  return { adv, dec, unch, n, avg: n ? sum / n : null, vwap: vwN ? (vwUp / vwN) * 100 : null };
}

export const attention = (r: Row) => Math.abs(r.sc ?? 0) * Math.sqrt(Math.min(Math.max(r.rvol ?? 1, 0.25), 9));

export function trending(rows: Row[], n: number): Row[] {
  return rows.filter((r) => r.sc != null && r.last != null).sort((a, b) => attention(b) - attention(a)).slice(0, n);
}

export interface ListDef { id: string; label: string; hint: string; tone: "up" | "dn" | "neutral"; pick: (rows: Row[]) => Row[] }
const by = (f: (r: Row) => number) => (a: Row, b: Row) => f(b) - f(a);
export const LISTS: ListDef[] = [
  { id: "mom_up", label: "Momentum ↑", tone: "up", hint: "15-min move ≥ 1.5× its typical size, relative volume ≥ 1.2",
    pick: (rs) => rs.filter((r) => (r.sc ?? 0) >= 1.5 && (r.rvol ?? 0) >= 1.2).sort(by((r) => r.sc ?? 0)) },
  { id: "mom_dn", label: "Momentum ↓", tone: "dn", hint: "15-min fall ≥ 1.5× its typical size, relative volume ≥ 1.2",
    pick: (rs) => rs.filter((r) => (r.sc ?? 0) <= -1.5 && (r.rvol ?? 0) >= 1.2).sort(by((r) => -(r.sc ?? 0))) },
  { id: "vol", label: "Volume shockers", tone: "neutral", hint: "Relative volume ≥ 2× (time-of-day adjusted)",
    pick: (rs) => rs.filter((r) => (r.rvol ?? 0) >= 2).sort(by((r) => r.rvol ?? 0)) },
  { id: "hod", label: "At day high", tone: "up", hint: "Within 0.3% of the day high, above VWAP, green",
    pick: (rs) => rs.filter((r) => r.last != null && r.hi != null && r.last >= r.hi * 0.997 && (r.vw ?? 0) > 0 && (r.chg ?? 0) > 0).sort(by((r) => r.rvol ?? 0)) },
  { id: "lod", label: "At day low", tone: "dn", hint: "Within 0.3% of the day low, below VWAP, red",
    pick: (rs) => rs.filter((r) => r.last != null && r.lo != null && r.last <= r.lo * 1.003 && (r.vw ?? 0) < 0 && (r.chg ?? 0) < 0).sort(by((r) => r.rvol ?? 0)) },
  { id: "w52h", label: "52-week high zone", tone: "up", hint: "Top 3% of the 52-week range",
    pick: (rs) => rs.filter((r) => (r.w52 ?? 0) >= 97).sort(by((r) => r.chg ?? 0)) },
  { id: "w52l", label: "52-week low zone", tone: "dn", hint: "Bottom 3% of the 52-week range",
    pick: (rs) => rs.filter((r) => r.w52 != null && r.w52 <= 3).sort(by((r) => -(r.chg ?? 0))) },
  { id: "buy", label: "Buy pressure", tone: "up", hint: "Bid quantity ≥ 70% of the order book, turnover ≥ ₹1 Cr",
    pick: (rs) => rs.filter((r) => (r.bp ?? 0) >= 70 && (r.val ?? 0) >= 1).sort(by((r) => r.bp ?? 0)) },
  { id: "sell", label: "Sell pressure", tone: "dn", hint: "Ask quantity ≥ 70% of the order book, turnover ≥ ₹1 Cr",
    pick: (rs) => rs.filter((r) => r.bp != null && r.bp <= 30 && (r.val ?? 0) >= 1).sort(by((r) => -(r.bp ?? 0))) },
  { id: "trend", label: "Trend above VWAP", tone: "up", hint: "≥ 1% above VWAP, 5-min EMA 9 > EMA 21, rising last 15 min",
    pick: (rs) => rs.filter((r) => (r.vw ?? 0) >= 1 && r.tr === 1 && (r.r15 ?? 0) > 0).sort(by((r) => r.vw ?? 0)) },
  { id: "weak", label: "Trend below VWAP", tone: "dn", hint: "≥ 1% below VWAP, 5-min EMA 9 < EMA 21, falling last 15 min",
    pick: (rs) => rs.filter((r) => (r.vw ?? 0) <= -1 && r.tr === -1 && (r.r15 ?? 0) < 0).sort(by((r) => -(r.vw ?? 0))) },
  { id: "gapup", label: "Gap up & holding", tone: "up", hint: "Opened ≥ 1.5% up and trading above the open",
    pick: (rs) => rs.filter((r) => (r.gap ?? 0) >= 1.5 && r.last != null && r.op != null && r.last >= r.op).sort(by((r) => r.gap ?? 0)) },
  { id: "gapdn", label: "Gap down & weak", tone: "dn", hint: "Opened ≥ 1.5% down and trading below the open",
    pick: (rs) => rs.filter((r) => (r.gap ?? 0) <= -1.5 && r.last != null && r.op != null && r.last <= r.op).sort(by((r) => -(r.gap ?? 0))) },
  { id: "ob", label: "RSI overbought (5m)", tone: "up", hint: "RSI(14) on 5-minute bars ≥ 70",
    pick: (rs) => rs.filter((r) => (r.rsi ?? 0) >= 70).sort(by((r) => r.rsi ?? 0)) },
  { id: "os", label: "RSI oversold (5m)", tone: "dn", hint: "RSI(14) on 5-minute bars ≤ 30",
    pick: (rs) => rs.filter((r) => r.rsi != null && r.rsi <= 30).sort(by((r) => -(r.rsi ?? 0))) },
  { id: "alerted", label: "Most alerted today", tone: "neutral", hint: "Stocks with the most scanner alerts today",
    pick: (rs) => rs.filter((r) => (board.alertsByKey.get(r.key)?.length ?? 0) > 0)
      .sort(by((r) => board.alertsByKey.get(r.key)?.length ?? 0)) },
];

export function sparkPath(xs: number[] | undefined, w: number, h: number): string {
  if (!xs || xs.length < 2) return "";
  let lo = Infinity, hi = -Infinity;
  for (const x of xs) { if (x < lo) lo = x; if (x > hi) hi = x; }
  const span = hi - lo || 1;
  return xs.map((x, i) => `${i ? "L" : "M"}${((i / (xs.length - 1)) * w).toFixed(1)},${(h - ((x - lo) / span) * h).toFixed(1)}`).join("");
}

export const BUCKET_LABEL: Record<string, string> = { LARGE: "Large cap", MID: "Mid cap", SMALL: "Small cap", MICRO: "Micro cap", OTHER: "Other", ALL: "All 750", EVERY: "Every stock" };
