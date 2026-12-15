// Watchlist state shared by every screen inside the app shell: loads the
// list, applies live socket price updates and exposes add/remove helpers.

import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api } from './api';
import { useAuth } from './auth';
import { events, EVT } from './events';
import { notify } from './notifications';
import { getSocket, joinUserRoom, joinWatchlistUpdates, onWatchlistUpdated } from './socket';
import type { StockItem } from '../types/models';

export interface WatchItem extends StockItem {
    original_price?: number;
    notes?: string;
    date_added?: string;
    target_price?: number;
    stop_loss?: number;
    _dir?: 1 | -1;
}

interface WatchlistState {
    items: WatchItem[];
    loading: boolean;
    loaded: boolean;
    categories: string[];
    reload: () => Promise<void>;
    add: (symbol: string, category?: string) => Promise<boolean>;
    remove: (symbol: string) => Promise<boolean>;
    has: (symbol: string) => boolean;
    patchLocal: (symbol: string, patch: Partial<WatchItem>) => void;
}

const Ctx = createContext<WatchlistState | null>(null);

export function WatchlistProvider({ children }: { children: ReactNode }) {
    const { currentUser, authReady } = useAuth();
    const [items, setItems] = useState<WatchItem[]>([]);
    const [loading, setLoading] = useState(false);
    const [loaded, setLoaded] = useState(false);

    const reload = useCallback(async () => {
        if (!currentUser) { setItems([]); setLoaded(true); return; }
        setLoading(true);
        try {
            const list = await api.watchlist.list();
            const rows = Array.isArray(list) ? (list as WatchItem[]) : [];
            setItems(rows);
            // The list endpoint has no prices; fill them in until socket updates arrive.
            rows.filter((r) => r.current_price == null && r.price == null).forEach((r) => {
                api.stocks.company(r.symbol).then((d: any) => {
                    const price = Number(d?.price);
                    if (!Number.isFinite(price)) return;
                    setItems((prev) => prev.map((x) => (x.symbol === r.symbol && x.current_price == null
                        ? { ...x, current_price: price, price, change_percent: Number(d.priceChangePercent ?? d.percentageChange ?? 0), company_name: x.company_name && x.company_name !== x.symbol ? x.company_name : (d.name || x.company_name) }
                        : x)));
                }).catch(() => {});
            });
        } catch (e: any) {
            if (e?.status !== 401) console.warn('watchlist load failed', e);
        } finally {
            setLoading(false);
            setLoaded(true);
        }
    }, [currentUser]);

    useEffect(() => {
        if (authReady) reload();
    }, [authReady, reload]);

    useEffect(() => {
        const a = events.on(EVT.WATCHLIST_REFRESH, () => reload());
        const b = events.on(EVT.WATCHLIST_CHANGED, () => reload());
        return () => { a(); b(); };
    }, [reload]);

    // Live prices over socket.io
    useEffect(() => {
        if (!currentUser) return;
        const sock = getSocket();
        const join = () => { joinUserRoom(currentUser.uid); joinWatchlistUpdates(currentUser.uid); };
        sock.on('connect', join);
        if (sock.connected) join();
        const off = onWatchlistUpdated((payload) => {
            if (!payload?.prices) return;
            setItems((prev) => {
                const map = new Map(prev.map((s) => [s.symbol, s]));
                for (const u of payload.prices) {
                    const cur = map.get(u.symbol);
                    if (!cur || typeof u.price !== 'number') continue;
                    const old = cur.current_price ?? cur.price ?? u.price;
                    map.set(u.symbol, {
                        ...cur,
                        current_price: u.price,
                        price: u.price,
                        change_percent: u.change_percent ?? u.price_change_percent ?? u.priceChangePercent ?? cur.change_percent,
                        _dir: u.price > old ? 1 : u.price < old ? -1 : cur._dir,
                        _last_updated: u.last_updated,
                    });
                }
                return prev.map((s) => map.get(s.symbol) || s);
            });
        });
        return () => { sock.off('connect', join); off(); };
    }, [currentUser]);

    const add = useCallback(async (symbol: string, category?: string) => {
        const sym = symbol.trim().toUpperCase();
        if (!sym) return false;
        if (!currentUser) { notify('Sign in to keep a watchlist', 'info'); return false; }
        try {
            await api.watchlist.add({ symbol: sym, ...(category ? { category } : {}) });
            notify(`${sym} added to your watchlist`, 'success');
            await reload();
            return true;
        } catch (e: any) {
            notify(e?.message || `Couldn't add ${sym}`, 'error');
            return false;
        }
    }, [currentUser, reload]);

    const remove = useCallback(async (symbol: string) => {
        const prev = items;
        setItems((p) => p.filter((s) => s.symbol !== symbol));
        try {
            await api.watchlist.remove(symbol);
            notify(`${symbol} removed`, 'success');
            return true;
        } catch (e: any) {
            setItems(prev);
            notify(e?.message || `Couldn't remove ${symbol}`, 'error');
            return false;
        }
    }, [items]);

    const patchLocal = useCallback((symbol: string, patch: Partial<WatchItem>) => {
        setItems((p) => p.map((s) => (s.symbol === symbol ? { ...s, ...patch } : s)));
    }, []);

    const categories = useMemo(() => {
        const set = new Set<string>();
        items.forEach((s) => set.add((s.category || 'General').trim() || 'General'));
        return Array.from(set).sort();
    }, [items]);

    const value = useMemo<WatchlistState>(() => ({
        items, loading, loaded, categories, reload, add, remove, patchLocal,
        has: (s: string) => items.some((i) => i.symbol === s),
    }), [items, loading, loaded, categories, reload, add, remove, patchLocal]);

    return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useWatchlist(): WatchlistState {
    const c = useContext(Ctx);
    if (!c) throw new Error('useWatchlist outside WatchlistProvider');
    return c;
}
