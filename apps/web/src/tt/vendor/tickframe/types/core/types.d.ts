/** UTC epoch milliseconds. Every time value inside the core uses this unit. */
export type Time = number;
/** One OHLCV bar. `time` is the bucket open time (UTC ms). */
export interface Bar {
    time: Time;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
}
/** One live price event from a feed. */
export interface Tick {
    /** Event time. Seconds or milliseconds: values below 1e12 are treated as seconds. */
    time: number;
    price: number;
    /** Quantity traded in this event, if the feed reports it. */
    volume?: number;
    /** Cumulative session volume (Twelve Data `day_volume`); converted to per-bar deltas. */
    dayVolume?: number;
    /** Unique event id. When present it is the de-duplication key. */
    id?: string;
}
export type TimeframeId = '1m' | '5m' | '15m' | '30m' | '1h' | '4h' | '1D';
export interface Rect {
    x: number;
    y: number;
    w: number;
    h: number;
}
