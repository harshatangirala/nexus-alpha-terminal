/**
 * Every listener, observer, frame and timer the chart creates is registered here,
 * so destroy() can prove it leaves nothing behind.
 */
export declare class Disposer {
    private readonly fns;
    private done;
    get disposed(): boolean;
    get size(): number;
    add(fn: () => void): void;
    listen(target: EventTarget, type: string, fn: EventListener, opts?: AddEventListenerOptions | boolean): void;
    dispose(): void;
}
