/**
 * Provider timestamps can be coarser than the event rate. Twelve Data stamps crypto price frames to the
 * minute (every frame inside 09:22 carries 09:22:00), so the stamp alone cannot order events inside a bar.
 *
 * Rules (per symbol):
 *  - a newer stamp starts a new run: time = stamp (or just after the previous event if that is later, same minute);
 *  - an equal stamp is ordered by arrival: time = stamp + ms since that stamp was first seen, kept monotonic,
 *    and never leaves the stamped minute, so a frame can never land in the wrong bar;
 *  - an older stamp (late frame) keeps its raw stamp: inside its bar it can widen high/low but cannot
 *    claim to be the open or the close, because we do not know where in the minute it happened.
 * The raw provider identity (stamp|price|dayVolume) is returned as `id`, so exact re-sends still dedupe.
 */
export declare class StampSequencer {
    private readonly runs;
    sequence(symbol: string, stampMs: number, arrivalMs: number): number;
    reset(symbol?: string): void;
}
