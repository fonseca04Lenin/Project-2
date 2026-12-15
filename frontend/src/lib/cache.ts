// Tiny in-memory promise cache so two widgets asking for the same endpoint
// share one request.

const store = new Map<string, { at: number; p: Promise<any> }>();

export function cached<T>(key: string, ttlMs: number, fn: () => Promise<T>): Promise<T> {
    const hit = store.get(key);
    if (hit && Date.now() - hit.at < ttlMs) return hit.p as Promise<T>;
    const p = fn().catch((e) => { store.delete(key); throw e; });
    store.set(key, { at: Date.now(), p });
    return p;
}
