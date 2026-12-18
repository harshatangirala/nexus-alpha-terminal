import type { Cmd, HitRegion, Measure } from './display-list.js';
import type { Rect, Time } from './types.js';
import type { IndicatorSpec } from './indicators.js';
import { type ChartModel } from './model.js';
import { type PriceRange } from './price-scale.js';
import { type TimeLabel } from './time-axis.js';
export interface GapMark {
    x: number;
    index: number;
    missing: number;
    from: Time;
    to: Time;
}
/** Everything derived for one frame: layout, visible window, scales. Pure function of the model. */
export interface View {
    width: number;
    height: number;
    plot: Rect;
    priceAxis: Rect;
    timeAxis: Rect;
    from: number;
    to: number;
    spacing: number;
    rightIndex: number;
    range: PriceRange;
    precision: number;
    /** Decimals for axis labels: at least the price precision, more when the tick step needs them. */
    axisPrecision: number;
    ticks: number[];
    labels: TimeLabel[];
    volMax: number;
    hasVolume: boolean;
    inds: Array<{
        spec: IndicatorSpec;
        data: Float64Array;
    }>;
    gaps: GapMark[];
    dpr: number;
}
export declare function xOf(v: View, i: number): number;
export declare function yOf(v: View, p: number): number;
export declare function computeView(m: ChartModel, measure: Measure): View;
export declare function buildMain(m: ChartModel, v: View): Cmd[];
export interface OverlayResult {
    cmds: Cmd[];
    hits: HitRegion[];
}
export declare function buildOverlay(m: ChartModel, v: View, now: number, measure: Measure): OverlayResult;
