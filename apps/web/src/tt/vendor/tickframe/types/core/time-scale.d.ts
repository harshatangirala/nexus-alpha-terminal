/**
 * Horizontal coordinate system. Bars are placed by LOGICAL INDEX, not by time:
 *   x(i) = plotW - (rightIndex - i) * spacing        (centre of bar i, CSS px)
 *   i(x) = rightIndex - (plotW - x) / spacing
 * `rightIndex` is the (fractional) logical index sitting exactly on the right edge of the plot.
 * Index spacing means weekends and feed gaps do not leave empty holes; gaps are drawn as explicit
 * markers instead, so they are visible without distorting candle widths.
 */
export interface TimeScaleState {
    spacing: number;
    rightIndex: number;
    following: boolean;
}
export declare const MIN_SPACING = 0.5;
export declare const MAX_SPACING = 64;
export declare function indexToX(ts: TimeScaleState, plotW: number, i: number): number;
export declare function xToIndex(ts: TimeScaleState, plotW: number, x: number): number;
/** Inclusive index range that intersects the plot (one bar of slack each side), or null. */
export declare function visibleRange(ts: TimeScaleState, plotW: number, n: number): [number, number] | null;
/** Keep at least a few bars on screen and at most half a screen of empty future. Updates `following`. */
export declare function clampView(ts: TimeScaleState, plotW: number, n: number): void;
/** Zoom keeping the bar under `anchorX` fixed on screen. `factor` > 1 widens bars. */
export declare function zoomAt(ts: TimeScaleState, plotW: number, anchorX: number, factor: number, n: number): void;
/** Drag by dx CSS px. Positive dx moves content right (reveals older bars). */
export declare function panBy(ts: TimeScaleState, plotW: number, dx: number, n: number): void;
export declare function toRealtime(ts: TimeScaleState, n: number, rightOffset: number): void;
export declare function fitAll(ts: TimeScaleState, plotW: number, n: number, rightOffset: number): void;
