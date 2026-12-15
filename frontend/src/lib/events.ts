// Thin event bus. Mirrors the custom window events the legacy app used
// (`app:navigate`, `pt:prefill`, `watchlistChanged`, `stock-details:open`,
// etc.) so migrated components keep behaving the same without rewiring
// them into React context.

type Listener<T> = (payload: T) => void;

const target = new EventTarget();

export const events = {
    emit<T = unknown>(name: string, payload?: T): void {
        target.dispatchEvent(new CustomEvent(name, { detail: payload }));
    },
    on<T = unknown>(name: string, cb: Listener<T>): () => void {
        const handler = (e: Event) => cb((e as CustomEvent<T>).detail);
        target.addEventListener(name, handler);
        return () => target.removeEventListener(name, handler);
    },
};

export const EVT = {
    NAVIGATE: 'app:navigate',
    WATCHLIST_CHANGED: 'watchlistChanged',
    WATCHLIST_REFRESH: 'watchlist:refresh',
    STOCK_DETAILS_OPEN: 'stock-details:open',
    STOCK_DETAILS_CLOSE: 'stock-details:close',
    UPGRADE_SHOW: 'upgrade:show',
    UPGRADE_HIDE: 'upgrade:hide',
    SUBSCRIPTION_RELOAD: 'subscription:reload',
    PT_PREFILL: 'pt:prefill',
    NOTIFY: 'app:notify',
} as const;
