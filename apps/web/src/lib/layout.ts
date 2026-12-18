export const LAYOUT_KEY = "nexus.layout";
export const LAYOUT_VERSION = 2;

export interface StorageLike {
  getItem(k: string): string | null;
  setItem(k: string, v: string): void;
  removeItem(k: string): void;
}

/** Returns the saved dock layout only if it matches the current schema version. */
export function loadLayout(storage: StorageLike): unknown | null {
  try {
    const raw = storage.getItem(LAYOUT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.version !== LAYOUT_VERSION || typeof parsed.layout !== "object" || !parsed.layout) return null;
    return parsed.layout;
  } catch {
    return null;
  }
}

export function saveLayout(storage: StorageLike, layout: unknown): void {
  storage.setItem(LAYOUT_KEY, JSON.stringify({ version: LAYOUT_VERSION, savedAt: new Date().toISOString(), layout }));
}

export function clearLayout(storage: StorageLike): void {
  storage.removeItem(LAYOUT_KEY);
}
