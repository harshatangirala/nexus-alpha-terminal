import type { BarSeries } from './bar-series.js';
import { type TimeZoneMode } from './format.js';
export interface TimeLabel {
    index: number;
    text: string;
    /** Day / month / year boundaries are drawn stronger. */
    major: boolean;
}
/**
 * Pick a calendar step whose labels are at least `minGapPx` apart, then label every bar that
 * starts a new step in wall-clock time. Labels sit on real bars, so they stay glued to candles
 * during pan and zoom (no sliding).
 */
export declare function timeLabels(s: BarSeries, from: number, to: number, spacing: number, tz: TimeZoneMode, minGapPx?: number): TimeLabel[];
