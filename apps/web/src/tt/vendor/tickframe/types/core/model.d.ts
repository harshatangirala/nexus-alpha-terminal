import type { Bar, Tick, Time, TimeframeId } from './types.js';
import { Instrument, type IntegrityStats, type TickStatus } from './instrument.js';
import type { BarSeries } from './bar-series.js';
import { tfMs } from './timeframe.js';
import { type TimeScaleState } from './time-scale.js';
import type { PriceRange } from './price-scale.js';
import { type IndicatorSpec, type IndicatorType } from './indicators.js';
import { type RangeStats } from './range-stats.js';
import { type Theme } from './theme.js';
import { Emitter } from './emitter.js';
import type { TimeZoneMode } from './format.js';
export declare const DIRTY_MAIN = 1;
export declare const DIRTY_OVERLAY = 2;
export declare const DIRTY_ALL = 3;
export declare const TIME_AXIS_H = 28;
export declare const MIN_AXIS_W = 64;
export type FeedState = 'idle' | 'connecting' | 'live' | 'stale' | 'reconnecting' | 'offline';
export interface FeedStatus {
    state: FeedState;
    attempt?: number;
    /** Epoch ms of the next reconnect attempt. */
    retryAt?: number;
    message?: string;
}
export type ChartEvents = {
    crosshair: {
        index: number;
        time: Time;
        bar: Bar;
    } | null;
    viewport: {
        from: Time;
        to: Time;
        following: boolean;
        barSpacing: number;
    };
    requestHistory: {
        symbol: string;
        timeframe: TimeframeId;
        before: Time | null;
        count: number;
    };
    gap: {
        symbol: string;
        timeframe: TimeframeId;
        from: Time;
        to: Time;
        missing: number;
    };
    measure: RangeStats | null;
    timeframe: {
        timeframe: TimeframeId;
    };
    /** Measure mode switched on or off (toolbar button, M key or API), so a host's button can stay in sync. */
    mode: {
        measure: boolean;
    };
};
export interface ChartOptions {
    symbol?: string;
    timeframe?: TimeframeId;
    theme?: 'dark' | 'light' | Partial<Theme>;
    timeZone?: TimeZoneMode;
    /** Decimal places, or 'auto' to infer from the data. */
    pricePrecision?: number | 'auto';
    /**
     * candles: filled bodies, colour = close vs open.
     * hollow: colour = close vs the previous close (did price rise since the last bar?), body hollow when close >= open
     * (buyers won the bar), filled when close < open. Two facts per candle instead of one, at no extra width.
     * line: closes only.
     */
    chartType?: 'candles' | 'hollow' | 'line';
    barSpacing?: number;
    /** Empty bars kept to the right of the latest bar while following live data. */
    rightOffset?: number;
    volume?: boolean;
    gapMarkers?: boolean;
    /** Bar X-ray, the price path inside one bar. true: follows the crosshair. 'click': only for a bar the user clicks or taps. */
    xray?: boolean | 'click';
    /** false: draw no result card on the chart; the host shows the figures from the 'measure' event. */
    measureCard?: boolean;
    watermark?: boolean;
    /** Bars requested per history page. */
    historyChunk?: number;
    /** Memory cap per timeframe; the oldest bars are dropped beyond it. */
    maxBars?: number;
    /** Short provenance label shown in the legend, e.g. "Twelve Data". */
    sourceLabel?: string;
    /** The market trades around the clock (crypto): every absent interval is a gap, none is a session break. */
    continuous?: boolean;
}
export interface ResolvedOptions {
    symbol: string;
    timeframe: TimeframeId;
    theme: 'dark' | 'light' | Partial<Theme>;
    timeZone: TimeZoneMode;
    pricePrecision: number | 'auto';
    chartType: 'candles' | 'hollow' | 'line';
    barSpacing: number;
    rightOffset: number;
    volume: boolean;
    gapMarkers: boolean;
    xray: boolean | 'click';
    measureCard: boolean;
    watermark: boolean;
    historyChunk: number;
    maxBars: number;
    sourceLabel: string;
    continuous: boolean;
}
export declare function resolveOptions(o: ChartOptions, prev?: ResolvedOptions): ResolvedOptions;
export interface Crosshair {
    x: number;
    y: number;
    index: number;
}
export interface MeasureState {
    a: number;
    b: number;
    dragging: boolean;
    /** Prices the two ends are snapped to (open, high, low or close of their bar). Absent: whole bars, open to close. */
    pa?: number;
    pb?: number;
}
export interface IntrabarPath {
    t0: Time;
    t1: Time;
    /** Line through the bar: sampled prices, or the open followed by each minute's close. */
    times: Float64Array;
    prices: Float64Array;
    source: 'ticks' | '1m bars';
    /** One-minute bars only: each minute's start, high and low (drawn as small wicks). */
    minutes?: {
        t: Float64Array;
        h: Float64Array;
        l: Float64Array;
    };
    /** The source covers the whole bar and its extremes equal the bar's own high and low. */
    complete: boolean;
    /**
     * Which extreme came first, only when the evidence settles it: complete one-minute bars with the high and the low
     * in different minutes, or a complete sample of received prices. Otherwise 'unknown', with the reason.
     */
    order: 'high-first' | 'low-first' | 'unknown';
    reason: string;
    /** Where the high and the low sit: the minute start (1m bars) or the sample time (ticks). */
    highAt: Time;
    lowAt: Time;
    /** Highest and lowest value in the source (equal to the bar's own when complete). */
    high: number;
    low: number;
    samples: number;
}
/**
 * What the chart shows, as plain JSON: for an AI agent, a test harness or a screen reader. Summaries of the visible
 * window, never the raw series (a few bars at most). Times are epoch ms plus ISO strings in UTC.
 */
/** One expected one-minute bucket inside a bar, and what we hold for it. */
export interface MinuteEvidence {
    t: Time;
    status: 'official' | 'provisional' | 'missing';
    /** Set only when complete official minutes settle which extreme came first. */
    mark?: 'H' | 'L';
}
export interface ChartDescription {
    symbol: string;
    timeframe: TimeframeId;
    chartType: string;
    view: {
        from: string;
        to: string;
        bars: number;
        following: boolean;
    } | null;
    last: {
        time: string;
        open: number;
        high: number;
        low: number;
        close: number;
        changePct: number;
        forming: boolean;
    } | null;
    visible: {
        changePct: number;
        high: number;
        low: number;
        maxDrawdownPct: number;
        maxRunUpPct: number;
        efficiency: number;
    } | null;
    selection: {
        from: string;
        to: string;
        bars: number;
        changePct: number;
        maxDrawdownPct: number;
        maxRunUpPct: number;
        efficiency: number;
        realizedVolPct: number | null;
    } | null;
    hover: {
        time: string;
        open: number;
        high: number;
        low: number;
        close: number;
        xray: {
            order: string;
            reason: string;
            source: string;
        } | null;
        settledFrom: number[] | null;
        evidence: Array<{
            time: string;
            status: string;
            mark: string | null;
        }> | null;
    } | null;
    indicators: Array<{
        type: string;
        period: number;
        value: number | null;
    }>;
    feed: {
        state: FeedState;
        secondsSinceLastPrice: number | null;
        message: string | null;
    };
    integrity: {
        gapsOnScreen: number;
        gapsDetected: number;
        barsHealed: number;
        barsSettled: number;
        liveBarsCorrected: number;
        duplicatesDropped: number;
        outOfOrder: number;
        reconnects: number;
    };
    /** Plain-language facts worth knowing before reading the numbers. */
    notes: string[];
}
/**
 * All chart state, and every action that changes it. Pure TypeScript: no DOM, no timers.
 * Actions mark `dirty` (main layer / overlay layer); the host schedules a frame.
 */
export declare class ChartModel {
    opts: ResolvedOptions;
    theme: Theme;
    inst: Instrument;
    tf: TimeframeId;
    readonly ts: TimeScaleState;
    priceAuto: boolean;
    manualRange: PriceRange | null;
    /** Price range used by the last rendered frame (start point for manual scaling). */
    lastRange: PriceRange | null;
    width: number;
    height: number;
    dpr: number;
    /** Price-axis width. Only grows while viewing one series, so live updates never shift the layout. */
    axisW: number;
    crosshair: Crosshair | null;
    measure: MeasureState | null;
    measureMode: boolean;
    /** The clicked bar (by open time) while xray is 'click', and where it was clicked. */
    pinned: {
        time: number;
        y: number;
    } | null;
    indicators: IndicatorSpec[];
    feed: FeedStatus;
    loading: boolean;
    loadingOlder: boolean;
    private historyFailures;
    private historyRetryAt;
    dirty: number;
    readonly events: Emitter<ChartEvents>;
    private readonly requested;
    private readonly indCache;
    private pendingCenter;
    private indSeq;
    constructor(options?: ChartOptions);
    get series(): BarSeries;
    get plotW(): number;
    get plotH(): number;
    invalidate(mask?: number): void;
    setOptions(o: ChartOptions): void;
    setSize(width: number, height: number, dpr: number): void;
    setSymbol(symbol: string): void;
    /**
     * Replace a timeframe's bars. Live bars newer than the history are kept. An empty answer for the active timeframe
     * is treated like a failure (backed off), so a source with no data is not asked again every frame.
     */
    setHistory(bars: readonly Bar[], tf?: TimeframeId, formingLast?: boolean, now?: number): void;
    prependHistory(bars: readonly Bar[], tf?: TimeframeId, exhausted?: boolean): number;
    /** Re-fetched bars after a reconnect or a detected gap. Returns bars replaced. */
    applyBackfill(bars: readonly Bar[], tf: TimeframeId, now: Time, fillMissing?: boolean): {
        healed: number;
        settled: number;
        corrected: number;
    };
    applyTick(tick: Tick, now: number): TickStatus;
    /** Bar-level update (for feeds that stream bars instead of ticks). Authoritative for that bar. */
    pushBar(bar: Bar, tf?: TimeframeId): void;
    /** Hard cap on every ingestion path (ticks, bars, history, paging, backfill). Paging stops at the cap. */
    private enforceMemoryCap;
    /** Keep the view on the same bars when bars are inserted (k > 0) or removed (k < 0) at `at`. */
    private shiftIndices;
    setTimeframe(tf: TimeframeId): void;
    private centerTime;
    private restoreCenter;
    /** Called by the host once per frame: asks for data when the view needs it (not before a failure's backoff ends). */
    maybeRequestHistory(now?: number): void;
    /** Host reports a failed history request so the spinner clears; the same page can be retried later. */
    historyFailed(before: Time | null, now?: number, tf?: TimeframeId): void;
    private emitViewport;
    pan(dx: number, dy?: number): void;
    zoomAt(x: number, factor: number): void;
    scrollToRealtime(): void;
    fitContent(): void;
    /** Back to the default view: live edge, default zoom, automatic price scale, no crosshair or selection. */
    resetView(): void;
    private afterViewportChange;
    scalePrice(factor: number): void;
    panPrice(dy: number): void;
    resetPriceScale(): void;
    indexAtX(x: number): number;
    setCrosshair(x: number, y: number): void;
    private updateCrosshairIndex;
    setMeasureMode(on: boolean): void;
    clearCrosshair(): void;
    /** A click or tap on a bar. Opens its X-ray; the same bar again closes it. One card at a time: a measurement is dropped. */
    select(x: number, y: number): void;
    /** Position of the clicked bar in the active series, or -1. */
    pinnedIndex(): number;
    clearPinned(): void;
    /** Drop everything the user has selected: crosshair, clicked bar and measurement. */
    clearSelection(): void;
    /** The open, high, low or close of bar `i` closest to `price` (line charts have only the close). */
    private snap;
    /** Pick up one end of an existing measurement to move it; the other end stays where it is. */
    grabMeasure(end: 'a' | 'b'): void;
    beginMeasure(x: number, price?: number): void;
    updateMeasure(x: number, price?: number): void;
    endMeasure(): void;
    clearMeasure(): void;
    measureStats(): RangeStats | null;
    private resetInteraction;
    addIndicator(type: IndicatorType, period: number, color?: string, id?: string): string;
    removeIndicator(id: string): void;
    indicatorData(): Array<{
        spec: IndicatorSpec;
        data: Float64Array;
    }>;
    setFeedStatus(status: FeedStatus): void;
    noteReconnect(): void;
    /**
     * What we know about the path inside bar i, and how sure we can be.
     * Preference: complete one-minute bars (provider aggregates, every minute present) > prices received live >
     * partial one-minute bars. The order of the extremes is only claimed when the evidence settles it.
     */
    intrabarEvidence(i: number): MinuteEvidence[] | null;
    intrabar(i: number): IntrabarPath | null;
    /** Missing intervals inside the visible window, by the same rule the renderer uses for its seams. */
    integrity(): IntegrityStats & {
        gapsVisible: number;
    };
    /** A JSON-safe description of the current view (see ChartDescription). */
    describe(now: number): ChartDescription;
    dispose(): void;
}
export { tfMs };
