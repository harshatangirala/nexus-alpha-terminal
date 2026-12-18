import type { BarSeries } from './bar-series.js';
import type { Time } from './types.js';
export interface RangeStats {
    fromIndex: number;
    toIndex: number;
    from: Time;
    to: Time;
    bars: number;
    durationMs: number;
    open: number;
    close: number;
    change: number;
    changePct: number;
    high: number;
    low: number;
    highTime: Time;
    lowTime: Time;
    rangePct: number;
    /**
     * Worst peak-to-trough fall that the bars PROVE happened, as a ratio (negative). Inside one bar only the order
     * open -> {high, low} -> close is known, so a bar's high counts against its own close and every later price, never
     * against its own low. A conservative bound: the true drawdown can only be larger.
     */
    maxDrawdownPct: number;
    /** Best trough-to-peak rise that the bars prove (positive), same ordering rule. */
    maxRunUpPct: number;
    /**
     * Annualised standard deviation of close-to-close log returns between ADJACENT bars (returns across a missing
     * interval or a market closure are skipped), on a 24/7 calendar. NaN with fewer than 2 returns.
     */
    realizedVolPct: number;
    /** Kaufman efficiency ratio: |net move| / sum of |bar-to-bar moves|. 1 = straight line, near 0 = chop. */
    efficiency: number;
    volume: number;
    upBars: number;
    downBars: number;
}
/** Pure statistics over bars [i0, i1] (inclusive, either order). */
export declare function rangeStats(s: BarSeries, i0: number, i1: number): RangeStats | null;
