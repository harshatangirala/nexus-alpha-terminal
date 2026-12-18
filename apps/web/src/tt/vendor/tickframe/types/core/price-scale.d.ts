import type { BarSeries } from './bar-series.js';
/**
 * Vertical coordinate system (linear):
 *   y(p) = top + (max - p) / (max - min) * height
 *   p(y) = max - (y - top) / height * (max - min)
 */
export interface PriceRange {
    min: number;
    max: number;
}
export declare function priceToY(p: number, r: PriceRange, top: number, height: number): number;
export declare function yToPrice(y: number, r: PriceRange, top: number, height: number): number;
/** Min low / max high over visible bars (closes only in line mode) plus overlay values. */
export declare function autoRange(s: BarSeries, from: number, to: number, closesOnly: boolean, extras: readonly Float64Array[]): PriceRange | null;
/** Expand a data range so it leaves `topPx` / `bottomPx` of empty space inside a plot of `height`. */
export declare function withMargins(r: PriceRange, height: number, topPx: number, bottomPx: number): PriceRange;
/** 1-2-2.5-5 x 10^k step so that about `maxTicks` labels fit. */
export declare function niceStep(span: number, maxTicks: number): number;
export declare function priceTicks(r: PriceRange, height: number, minGapPx?: number): {
    ticks: number[];
    step: number;
};
/** Exact decimals of a tick step (0.25 -> 2, 0.0002 -> 4), so adjacent axis labels never print the same text. */
export declare function stepDecimals(step: number): number;
export declare function decimalsForStep(step: number): number;
/** Decimal places actually present in recent prices (2..8). */
export declare function inferPrecision(s: BarSeries): number;
