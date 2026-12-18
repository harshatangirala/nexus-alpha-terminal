const offsetCache = new Map<string, number>();

/**
 * UTC offset (seconds) of an IANA zone at an instant. Lightweight Charts renders
 * timestamps as UTC, so intraday bars are shifted by the exchange offset for display.
 * Cached per zone per UTC hour, which stays correct across DST transitions.
 */
export function tzOffsetSeconds(epochSec: number, tz: string): number {
  const k = `${tz}|${Math.floor(epochSec / 3600)}`;
  const hit = offsetCache.get(k);
  if (hit !== undefined) return hit;
  const d = new Date(epochSec * 1000);
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(d);
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
  const asUtc = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute"), get("second"));
  const off = Math.round((asUtc - Math.floor(d.getTime() / 1000) * 1000) / 1000);
  offsetCache.set(k, off);
  return off;
}
