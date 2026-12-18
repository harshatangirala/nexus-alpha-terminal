import type { Time, TimeframeId } from './types.js';
export declare const TIMEFRAME_MS: Readonly<Record<TimeframeId, number>>;
export declare const TIMEFRAMES: readonly TimeframeId[];
export declare function tfMs(tf: TimeframeId): number;
export declare function isTimeframe(x: unknown): x is TimeframeId;
/**
 * Bucket rule (explicit, portable): a bar with open time `b` covers [b, b + tf).
 * Buckets are aligned to UTC epoch multiples, so 1D bars open at 00:00 UTC.
 */
export declare function bucketStart(t: Time, tf: number): Time;
/**
 * Feeds send seconds or milliseconds. Values below 1e11 are seconds: 1e11 s is the year 5138, 1e11 ms is March 1973,
 * so every realistic timestamp of either unit is read correctly (including millisecond dates in the 1970s-2000s).
 */
export declare function normalizeTime(t: number): Time;
/**
 * Missing-interval rule, shared by the renderer, the integrity counter and the docs (one definition, no drift).
 * Two consecutive bars `diff` ms apart are separated by a feed gap when whole buckets are absent AND the absence
 * cannot be a market closure:
 *  - continuous markets (crypto, 24/7): every absent bucket is a gap;
 *  - intraday bars on session markets: absences shorter than 2 h are gaps, longer ones are treated as closures
 *    (nights, weekends, holidays);
 *  - daily bars on session markets: more than 4 days apart is a gap (a weekend plus a holiday is 4 days).
 */
export declare function isMissingInterval(diff: number, tf: number, continuous?: boolean): boolean;
