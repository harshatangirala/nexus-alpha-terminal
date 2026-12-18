import type { Tick } from '../core/types.js';
/** The subset of WebSocket the client needs. Real sockets, test fakes and the chaos wrapper all fit. */
export interface SocketLike {
    readonly readyState: number;
    send(data: string): void;
    close(code?: number, reason?: string): void;
    onopen: ((ev: unknown) => void) | null;
    onmessage: ((ev: {
        data: unknown;
    }) => void) | null;
    onclose: ((ev: unknown) => void) | null;
    onerror: ((ev: unknown) => void) | null;
}
export type SocketFactory = (url: string) => SocketLike;
export interface Timers {
    setTimeout(fn: () => void, ms: number): unknown;
    clearTimeout(id: unknown): void;
    setInterval(fn: () => void, ms: number): unknown;
    clearInterval(id: unknown): void;
    now(): number;
}
export type FeedMessage = {
    type: 'tick';
    symbol: string;
    tick: Tick;
} | {
    type: 'status';
    ok: boolean;
    fails: string[];
    message?: string;
} | {
    type: 'heartbeat';
} | {
    type: 'other';
};
export type FeedClientState = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'stopped';
export interface FeedClientStatus {
    state: FeedClientState;
    attempt: number;
    retryAt?: number;
    lastMessageAt: number;
    error?: string;
}
export interface FeedClientOptions {
    url: string | (() => string);
    symbols: string[];
    socketFactory?: SocketFactory;
    timers?: Timers;
    /** Translate a raw frame to a FeedMessage. Default: Twelve Data price stream format. */
    parse?: (raw: unknown) => FeedMessage | null;
    onTick: (symbol: string, tick: Tick) => void;
    onStatus?: (status: FeedClientStatus) => void;
    /** Fired after a successful reconnect, so the host can backfill the outage window. */
    onReconnect?: (info: {
        downtimeMs: number;
        since: number;
    }) => void;
    heartbeatMs?: number;
    /** No message for this long while open: treat the socket as dead and reconnect. */
    staleMs?: number;
    backoffBaseMs?: number;
    backoffMaxMs?: number;
    random?: () => number;
    /** Order equal-stamped frames by arrival (see StampSequencer). Default true. */
    sequenceStamps?: boolean;
}
/** Twelve Data `quotes/price` frames: {event:'price', symbol, timestamp (s), price, day_volume?}. */
export declare function parseTwelveData(raw: unknown): FeedMessage | null;
/**
 * Reconnecting stream client.
 *  - exponential backoff with jitter (0.5s, 1s, 2s ... capped), reset after a healthy connection
 *  - application heartbeat every 10s (Twelve Data protocol) and a stale-socket watchdog
 *  - re-subscribes on every connect; reports the outage window so the host can backfill
 * Every timer it creates is cleared by stop().
 */
export declare class FeedClient {
    private readonly o;
    private socket;
    private symbols;
    private st;
    private heartbeat;
    private watchdog;
    private retry;
    private connectedOnce;
    private downSince;
    private lastTickTime;
    private readonly sequencer;
    constructor(opts: FeedClientOptions);
    get status(): FeedClientStatus;
    start(): void;
    stop(): void;
    setSymbols(symbols: string[]): void;
    /** Drop the current socket (or the pending retry) and connect again now: after a phone wakes, or on "refresh". */
    reconnectNow(): void;
    /** Force-close the current socket as if the network dropped (demo + tests). */
    simulateDrop(): void;
    private setState;
    private clearTimers;
    private connect;
    private handleClose;
    private scheduleReconnect;
}
