import type { Bar, Tick, Time, TimeframeId } from '../core/types.js';
import { type ChartDescription, type ChartEvents, type ChartOptions, type FeedStatus } from '../core/model.js';
import type { IntegrityStats, TickStatus } from '../core/instrument.js';
import type { RangeStats } from '../core/range-stats.js';
import type { IndicatorType } from '../core/indicators.js';
export interface CreateChartOptions extends ChartOptions {
    /** CSS touch-action on the chart surface. 'none' (default) gives the chart every gesture; 'pan-y' lets pages scroll vertically. */
    touchAction?: 'none' | 'pan-y';
}
export interface BackfillResult {
    /** Bars that were missing and are now present. */
    healed: number;
    /** Closed live bars replaced by the authoritative aggregate. */
    settled: number;
    /** Settled bars whose OHLC differed from what live ticks had built. */
    corrected: number;
}
export interface RenderStats {
    frames: number;
    lastFrameMs: number;
    avgFrameMs: number;
    /** Time from a pushTick() call to the end of the frame that painted it (moving average). */
    tickToPaintMs: number;
    visibleBars: number;
    totalBars: number;
}
export interface ChartApi {
    /** Replace the bars of a timeframe (default: the active one). Any order; validated and de-duplicated. */
    setHistory(bars: readonly Bar[], opts?: {
        timeframe?: TimeframeId;
        formingLast?: boolean;
    }): void;
    /** Older bars for infinite scroll. The view stays on the same bars. */
    prependHistory(bars: readonly Bar[], opts?: {
        timeframe?: TimeframeId;
        exhausted?: boolean;
    }): number;
    /**
     * Authoritative bars for a range already on screen: after a gap, after a reconnect, or as a settlement pass.
     * Missing closed bars are inserted (healed) unless `fillMissing: false`, existing closed bars are replaced (settled),
     * the forming bar only widens.
     */
    applyBackfill(bars: readonly Bar[], opts?: {
        timeframe?: TimeframeId;
        fillMissing?: boolean;
    }): BackfillResult;
    /** One live event. Out-of-order, duplicate and late ticks are handled by explicit rules. */
    pushTick(tick: Tick): TickStatus;
    /** Bar-level live update (for feeds that stream bars). */
    pushBar(bar: Bar, opts?: {
        timeframe?: TimeframeId;
    }): void;
    setTimeframe(tf: TimeframeId): void;
    getTimeframe(): TimeframeId;
    setSymbol(symbol: string): void;
    setOptions(opts: ChartOptions): void;
    setFeedStatus(status: FeedStatus): void;
    /** Count a reconnect in the integrity statistics. */
    noteReconnect(): void;
    historyFailed(before: Time | null, opts?: {
        timeframe?: TimeframeId;
    }): void;
    addIndicator(type: IndicatorType, period: number, color?: string): string;
    removeIndicator(id: string): void;
    /** Drop the crosshair, the clicked bar and any measurement. */
    clearSelection(): void;
    setMeasureMode(on: boolean): void;
    /** Explicit size in CSS px. Without arguments, re-reads the container size. */
    resize(width?: number, height?: number): void;
    fitContent(): void;
    scrollToRealtime(): void;
    /** Live edge, default zoom, automatic price scale, no crosshair or selection. */
    resetView(): void;
    getVisibleRange(): {
        from: Time;
        to: Time;
    } | null;
    getRangeStats(from: Time, to: Time): RangeStats | null;
    getIntegrity(): IntegrityStats & {
        gapsVisible: number;
    };
    getStats(): RenderStats;
    /** Copies of bars with open time in [from, to] (never the internal arrays). Default: the active timeframe. */
    getBars(from?: Time, to?: Time, opts?: {
        timeframe?: TimeframeId;
    }): Bar[];
    /**
     * What is on screen, as plain JSON (visible window summary, selection, hovered bar with its X-ray verdict,
     * integrity, feed state, plain-language notes). Made for AI agents and test harnesses: no pixels, no raw series.
     */
    describe(): ChartDescription | null;
    on<K extends keyof ChartEvents>(event: K, fn: (payload: ChartEvents[K]) => void): () => void;
    destroy(): void;
    readonly destroyed: boolean;
}
/**
 * Mount a chart into any element. Framework-free; the element only needs a size.
 * All browser resources are tracked by one Disposer, released by destroy().
 */
export declare function createChart(container: HTMLElement, options?: CreateChartOptions): ChartApi;
