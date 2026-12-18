import type { Time } from './types.js';
/**
 * Time-sorted store of recent raw ticks, used for intrabar inspection ("Bar X-ray").
 * Bounded: when full, the oldest quarter is dropped, so memory is capped in long sessions.
 * Late ticks are inserted in time order (rare, O(n) shift).
 */
export declare class TickTape {
    private t;
    private p;
    private n;
    private readonly cap;
    /** Times of prices that arrived out of order (bounded): their arrival order is not the order stored here. */
    private lateTimes;
    constructor(capacity?: number);
    get length(): number;
    private upperBound;
    private lowerBound;
    add(time: Time, price: number): void;
    /** Copies of the ticks with from <= time < to, in time order. */
    range(from: Time, to: Time): {
        t: Float64Array;
        p: Float64Array;
        late: boolean;
    };
    clear(): void;
}
