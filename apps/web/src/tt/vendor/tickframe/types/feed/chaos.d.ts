import type { SocketFactory } from './feed-client.js';
export interface ChaosStats {
    duplicated: number;
    delayed: number;
    dropped: number;
    kills: number;
}
export interface ChaosControls {
    /** Re-deliver the next `n` price frames twice, plus a replay of the last 3. */
    duplicateBurst(n?: number): void;
    /**
     * Hold the next `n` price frames and release them late, in reverse order. Without `delayMs` they are released
     * just after the current minute closes, so they arrive stamped for a bar that is no longer the live one.
     */
    outOfOrder(n?: number, delayMs?: number): void;
    /** Swallow price frames for `ms` (heartbeats still pass): creates a missing interval. */
    dropFor(ms: number): void;
    /** Close the socket abruptly, like a network drop. */
    kill(): void;
    readonly stats: ChaosStats;
    dispose(): void;
}
/**
 * Fault injection BELOW the feed client: the chart and the client see real disorder,
 * exactly as a flaky network would deliver it. Used by the demo's chaos panel and the tests.
 */
export declare function withChaos(inner: SocketFactory, timers?: {
    setTimeout(fn: () => void, ms: number): unknown;
    clearTimeout(id: unknown): void;
}): {
    factory: SocketFactory;
    controls: ChaosControls;
};
