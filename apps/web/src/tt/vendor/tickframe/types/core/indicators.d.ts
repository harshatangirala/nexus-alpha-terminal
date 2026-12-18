import type { BarSeries } from './bar-series.js';
export type IndicatorType = 'ema' | 'sma';
export interface IndicatorSpec {
    id: string;
    type: IndicatorType;
    period: number;
    color: string;
}
/**
 * Full recompute over the series. Deliberate choice: O(n) per change is ~50 microseconds for 5k bars,
 * and it stays correct when late ticks or backfill rewrite bars in the middle of the series,
 * which an incremental (append-only) EMA silently gets wrong.
 */
export declare function computeIndicator(type: IndicatorType, period: number, s: BarSeries): Float64Array;
