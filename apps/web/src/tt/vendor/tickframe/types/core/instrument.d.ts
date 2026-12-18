import type { Bar, Tick, Time, TimeframeId } from './types.js';
import { BarSeries } from './bar-series.js';
import { TickTape } from './tick-tape.js';
export interface IntegrityStats {
    ticks: number;
    applied: number;
    duplicates: number;
    outOfOrder: number;
    lateMerged: number;
    gapFills: number;
    stale: number;
    invalid: number;
    historicalIgnored: number;
    repairedBars: number;
    /** Bars that were missing (gap or outage) and were restored from the authoritative source. */
    backfilledBars: number;
    /** Closed live bars replaced by the authoritative aggregate ("settlement"). */
    settledBars: number;
    /** Settled bars whose OHLC differed from what the live ticks had built. */
    correctedBars: number;
    gapsDetected: number;
    reconnects: number;
    lastTickTime: number;
    lastTickAt: number;
}
export type TickStatus = 'applied' | 'duplicate' | 'invalid' | 'stale';
export interface SeriesChange {
    tf: TimeframeId;
    kind: 'append' | 'update' | 'insert' | 'ignored' | 'stale';
    index: number;
    /** For appends: number of whole buckets skipped since the previous bar (a missing interval). */
    missing: number;
}
export interface TickOutcome {
    status: TickStatus;
    changes: SeriesChange[];
}
export interface InstrumentOptions {
    dedupeWindow?: number;
    tickCapacity?: number;
}
export declare function freshStats(): IntegrityStats;
/**
 * One symbol: its bar series per timeframe, the raw tick tape, and the update rules.
 *
 * UPDATE RULES (the contract a port must reproduce):
 *  R1 Validate: non-finite or non-positive price, or non-finite time -> `invalid`, dropped.
 *  R2 De-duplicate: key = id, else time|price|dayVolume|volume, over a sliding window of recent keys -> `duplicate`, dropped.
 *     Distinct prices inside the same second are NOT duplicates (the real feed sends several per second).
 *  R3 Bucket: b = floor(time / tf) * tf, computed independently for every loaded timeframe.
 *  R4 b newer than the last bar -> append. If whole buckets were skipped, that is a missing interval:
 *     it is reported (never filled with invented flat bars).
 *  R5 b equals an existing bar -> merge: high = max, low = min, close = price only if time >= latest tick time seen
 *     for that bar, open = price only if time < earliest tick time seen. This makes the result independent of
 *     arrival order: a shuffled stream builds the same bars as a sorted one.
 *  R6 b falls in a hole between bars (a late tick for a missing interval) -> insert a bar there.
 *  R7 b older than all held bars -> `stale`, dropped (we cannot place it honestly).
 *  R8 Closed history bars and backfilled bars are authoritative: ticks never modify them.
 */
export declare class Instrument {
    readonly symbol: string;
    readonly series: Map<TimeframeId, BarSeries>;
    readonly tape: TickTape;
    readonly stats: IntegrityStats;
    /** What the live candle said before settlement replaced it, per timeframe and bar time (bounded). */
    readonly corrections: Map<TimeframeId, Map<number, [o: number, h: number, l: number, c: number]>>;
    private readonly seen;
    private readonly ring;
    private ringPos;
    private dayVolume;
    constructor(symbol: string, opts?: InstrumentOptions);
    get(tf: TimeframeId): BarSeries;
    /** Replace a timeframe's bars. Live bars newer than the history survive (see BarSeries.load). Returns bars loaded. */
    setHistory(tf: TimeframeId, bars: readonly Bar[], formingLast?: boolean, now?: number): number;
    prependHistory(tf: TimeframeId, bars: readonly Bar[]): number;
    /**
     * Bars re-fetched after a reconnect or a detected gap.
     * Closed buckets: the provider is authoritative, so the bar is replaced (or inserted into the hole).
     * The still-forming bucket: merged (extremes widened) so live ticks are not thrown away.
     * Returns the indices of bars inserted (in order) so the viewport can stay anchored.
     */
    /**
     * Merge authoritative bars for a range we already show (after a gap, an outage, or on a settlement pass).
     * - forming bucket: only widens high/low, live ticks keep owning open/close;
     * - missing closed bucket: inserted and marked SRC_BACKFILL ("healed", drawn with a provenance mark);
     * - existing closed bucket: replaced and marked SRC_HISTORY ("settled"); late ticks for it are ignored from then on.
     */
    mergeBackfill(tf: TimeframeId, bars: readonly Bar[], now: Time, fillMissing?: boolean): {
        inserted: number[];
        settled: number;
        corrected: number;
    };
    private remember;
    applyTick(tick: Tick, now: number): TickOutcome;
}
