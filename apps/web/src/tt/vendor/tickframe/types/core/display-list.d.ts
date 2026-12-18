/**
 * The boundary between the portable core and any renderer.
 * The core emits plain-data drawing commands in CSS pixels; a backend (Canvas 2D today,
 * Flutter CustomPainter tomorrow) is a ~150-line interpreter of this list.
 * Batched commands (`rects`, `segs`) let a backend draw every up-candle in one path.
 */
export type Cmd = {
    k: 'fill';
    color: string;
} | {
    k: 'rect';
    x: number;
    y: number;
    w: number;
    h: number;
    color: string;
    radius?: number;
    stroke?: string;
} | {
    k: 'rects';
    data: number[];
    color: string;
} | {
    k: 'segs';
    data: number[];
    color: string;
    width: number;
    dash?: number[];
} | {
    k: 'poly';
    data: number[];
    color: string;
    width: number;
    dash?: number[];
    fill?: string;
} | {
    k: 'circle';
    x: number;
    y: number;
    r: number;
    color: string;
    stroke?: string;
} | {
    k: 'text';
    x: number;
    y: number;
    text: string;
    color: string;
    size: number;
    weight?: number;
    mono?: boolean;
    align?: 'left' | 'center' | 'right';
    baseline?: 'top' | 'middle' | 'bottom';
    bg?: string;
    padX?: number;
    padY?: number;
    radius?: number;
} | {
    k: 'clip';
    x: number;
    y: number;
    w: number;
    h: number;
} | {
    k: 'unclip';
};
/** Text width in CSS px. Injected by the renderer, so layout stays pure. */
export type Measure = (text: string, size: number, weight?: number, mono?: boolean) => number;
/** Clickable area produced by the core (e.g. the "Live" button), hit-tested by the input layer. */
export interface HitRegion {
    id: 'go-live' | 'measure-close' | 'xray-close';
    x: number;
    y: number;
    w: number;
    h: number;
}
