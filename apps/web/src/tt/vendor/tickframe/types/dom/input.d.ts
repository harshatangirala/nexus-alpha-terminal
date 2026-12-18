import type { HitRegion } from '../core/display-list.js';
import type { Rect } from '../core/types.js';
import type { Disposer } from './disposer.js';
/** What the input layer may ask of the chart. Nothing here knows about pixels-to-price math. */
export interface InputTarget {
    regions(): {
        plot: Rect;
        priceAxis: Rect;
        timeAxis: Rect;
    } | null;
    hits(): readonly HitRegion[];
    tap(id: HitRegion['id']): void;
    pan(dx: number, dy: number): void;
    zoom(x: number, factor: number): void;
    crosshair(x: number, y: number): void;
    clearCrosshair(): void;
    clearSelection(): void;
    select(x: number, y: number): void;
    measureStart(x: number, y: number): void;
    measureMove(x: number, y: number): void;
    measureEnd(): void;
    measureClear(): void;
    measureMode(): boolean;
    toggleMeasureMode(): void;
    priceScale(factor: number): void;
    priceReset(): void;
    goLive(): void;
    fit(): void;
    schedule(): void;
}
/**
 * Unified mouse / touch / pen input via Pointer Events.
 *  mouse: drag = pan, wheel = zoom at cursor, shift+drag = measure, drag axis = scale, dbl-click = reset
 *  touch: drag = pan, pinch = zoom, long-press = inspect (crosshair), tap = crosshair, measure via toggle
 *  keys:  arrows pan, +/- zoom, Home fit, End live, M measure mode, Esc clear
 */
export declare function attachInput(el: HTMLElement, t: InputTarget, d: Disposer, win: Window): void;
