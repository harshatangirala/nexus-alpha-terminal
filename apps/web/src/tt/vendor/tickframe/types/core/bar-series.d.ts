import type { Bar, Time } from './types.js';
/** Bar provenance. Drives the merge rules in `instrument.ts`. */
export declare const SRC_HISTORY = 0;
export declare const SRC_FORMING = 1;
export declare const SRC_LIVE = 2;
export declare const SRC_BACKFILL = 3;
export type UpsertKind = 'append' | 'update' | 'insert';
export interface UpsertResult {
    index: number;
    kind: UpsertKind;
}
/**
 * Columnar, time-sorted OHLCV store (struct of typed arrays).
 * Flat memory, no per-bar objects, maps 1:1 to Float64List in Dart.
 * Invariant: `t` is strictly increasing over [0, length).
 */
export declare class BarSeries {
    readonly tf: number;
    t: Float64Array;
    o: Float64Array;
    h: Float64Array;
    l: Float64Array;
    c: Float64Array;
    v: Float64Array;
    /** Event time of the earliest / latest tick merged into each bar. Decides open/close for late ticks. */
    ft: Float64Array;
    lt: Float64Array;
    src: Uint8Array;
    /** Monotonic mutation counter. Caches (indicators, autoscale) key off it. */
    version: number;
    /** Set when the history provider reports there is no older data. */
    exhausted: boolean;
    private n;
    constructor(tf: number, capacity?: number);
    get length(): number;
    get firstTime(): Time;
    get lastTime(): Time;
    private reserve;
    private columns;
    /** First index with t[i] >= time (binary search). */
    lowerBound(time: Time): number;
    indexOf(time: Time): number;
    write(i: number, time: Time, o: number, h: number, l: number, c: number, v: number, ft: number, lt: number, src: number): void;
    /** Make room for `count` bars at index i (shifts later bars right). */
    private openGap;
    /** Insert or replace the bar that opens at `time`. Keeps time order. */
    upsert(time: Time, o: number, h: number, l: number, c: number, v: number, src: number, ft?: number, lt?: number): UpsertResult;
    /**
     * Replace everything with validated, sorted, de-duplicated bars. Returns how many bars were repaired and how many
     * live bars were kept.
     * - Live bars NEWER than the last history bar are kept: a slow history response, or a background re-fetch,
     *   must never erase prices that arrived while it was in flight.
     * - A live bar at the same time as the last history bar only widens it (high/low) and keeps its latest close.
     * - The last bar counts as still forming (ticks may extend it) unless `now` shows its bucket closed more than a
     *   minute ago; a closed page is fully authoritative.
     */
    load(bars: readonly Bar[], formingLast: boolean, now?: number): {
        repaired: number;
        kept: number;
    };
    /** Insert older bars in front. Bars at or after the first held bar are skipped (held data is fresher). */
    prepend(bars: readonly Bar[]): {
        inserted: number;
        repaired: number;
    };
    /** Drop the oldest `count` bars (memory cap for long sessions). */
    trimFront(count: number): number;
    /** A copy of bar i. Never hands out internal arrays. */
    bar(i: number): Bar;
    clear(): void;
}
export interface SanitizeResult {
    bars: Bar[];
    repaired: number;
    dropped: number;
}
/**
 * Validation rule for any bar entering the core:
 * - non-finite time or price fields: dropped
 * - high/low that do not contain open/close: repaired (high = max, low = min) and counted
 * - unsorted input: sorted; equal times: the last occurrence wins
 */
export declare function sanitizeBars(input: readonly Bar[]): SanitizeResult;
