import type { Time } from './types.js';
export type TimeZoneMode = 'local' | 'UTC';
export declare function formatPrice(p: number, precision: number): string;
export declare function formatSigned(p: number, precision: number): string;
export declare function formatPct(x: number, digits?: number): string;
export declare function formatVolume(v: number): string;
export declare function formatDuration(ms: number): string;
/** mm:ss or h:mm:ss for countdowns and intrabar offsets. */
export declare function formatClock(ms: number): string;
/** A Date whose UTC fields hold the wall-clock time in the chosen zone. */
export declare function wall(t: Time, tz: TimeZoneMode): Date;
export declare function formatHM(t: Time, tz: TimeZoneMode): string;
export declare function formatHMS(t: Time, tz: TimeZoneMode): string;
export declare function formatDayMonth(t: Time, tz: TimeZoneMode): string;
export declare function formatMonth(t: Time, tz: TimeZoneMode): string;
export declare function formatYear(t: Time, tz: TimeZoneMode): string;
/** Crosshair / tooltip time: "Sun 13 Dec '26 14:05", or without the clock for daily bars. */
export declare function formatFullTime(t: Time, tfMs: number, tz: TimeZoneMode): string;
