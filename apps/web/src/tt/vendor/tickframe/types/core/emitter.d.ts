/** Minimal typed event emitter. A throwing listener never breaks the update path; the error is kept. */
export declare class Emitter<E extends Record<string, unknown>> {
    private readonly map;
    readonly errors: unknown[];
    on<K extends keyof E>(key: K, fn: (payload: E[K]) => void): () => void;
    emit<K extends keyof E>(key: K, payload: E[K]): void;
    listenerCount(): number;
    clear(): void;
}
