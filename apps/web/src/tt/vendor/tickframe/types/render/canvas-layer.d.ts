import type { Cmd } from '../core/display-list.js';
export interface Fonts {
    ui: string;
    mono: string;
}
/**
 * Canvas 2D backend: interprets the core's display list.
 * Works in device pixels internally and snaps strokes/rects to the pixel grid so 1px lines stay crisp.
 */
export declare class CanvasLayer {
    readonly canvas: HTMLCanvasElement;
    private readonly ctx;
    private dpr;
    private fonts;
    private readonly widths;
    constructor(doc: Document, fonts: Fonts);
    setFonts(fonts: Fonts): void;
    resize(w: number, h: number, dpr: number): void;
    private font;
    measure(text: string, size: number, weight?: number, mono?: boolean): number;
    draw(cmds: readonly Cmd[]): void;
    private roundRect;
    /** Release the backing store (matters on iOS Safari, which caps total canvas memory). */
    release(): void;
}
