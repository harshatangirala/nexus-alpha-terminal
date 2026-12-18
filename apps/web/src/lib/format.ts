const MINUS = "−";

const cache = new Map<string, Intl.NumberFormat>();
function nf(locale: string, digits: number): Intl.NumberFormat {
  const k = `${locale}|${digits}`;
  let f = cache.get(k);
  if (!f) {
    f = new Intl.NumberFormat(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits });
    cache.set(k, f);
  }
  return f;
}

export function priceDigits(v: number): number {
  const a = Math.abs(v);
  if (a >= 1) return 2;
  if (a >= 0.01) return 4;
  return 6;
}

/** Price with exchange-appropriate grouping (lakh grouping for INR). Missing -> em dash. */
export function fmtPrice(v: number | null | undefined, currency = "INR"): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return nf(currency === "INR" ? "en-IN" : "en-US", priceDigits(v)).format(v);
}

export function fmtSigned(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const s = Math.abs(v).toFixed(digits);
  return v > 0 ? `+${s}` : v < 0 ? `${MINUS}${s}` : s;
}

export function fmtPct(v: number | null | undefined, digits = 2): string {
  const s = fmtSigned(v, digits);
  return s === "—" ? s : `${s}%`;
}

export function fmtVolume(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(v);
}

export function direction(v: number | null | undefined): "up" | "down" | "flat" {
  if (v === null || v === undefined || !Number.isFinite(v) || v === 0) return "flat";
  return v > 0 ? "up" : "down";
}

export const ARROW = { up: "▲", down: "▼", flat: "•" } as const;

export function fmtClock(iso: string | null | undefined, tz: string, seconds = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleTimeString("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", second: seconds ? "2-digit" : undefined, hourCycle: "h23" });
}

export function fmtAge(ms: number): string {
  if (ms < 1500) return "now";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s ago`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m}m ago` : `${Math.round(m / 60)}h ago`;
}

export function venueOf(key: string): string {
  const seg = key.split(":")[1] ?? "";
  return { NSE_EQ: "NSE", BSE_EQ: "BSE", IDX_I: "IDX", INX_EQ: "US", GLOBAL: "GLB", MACRO: "MAC" }[seg] ?? seg;
}

export function tzForKey(key: string, currency?: string): string {
  const seg = key.split(":")[1] ?? "";
  return seg === "INX_EQ" || seg === "GLOBAL" || seg === "MACRO" || currency === "USD" ? "America/New_York" : "Asia/Kolkata";
}
