// Watchlist state shared by every screen inside the app shell: loads the
// list, applies live socket price updates and exposes add/remove helpers.

import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api } from './api';
import { useAuth } from './auth';
import { events, EVT } from './events';
import { notify } from './notifications';
import { usePrefs } from './prefs';
import { connectSocket, disconnectSocket, getSocket, joinUserRoom, joinWatchlistUpdates, onWatchlistUpdated } from './socket';
import type { StockItem } from '../types/models';

export interface WatchItem extends StockItem {
    original_price?: number;
    notes?: string;
    date_added?: string;
    /** Yesterday's close, so live prices can update the day change. */
    prev_close?: number;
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
    const { autoRefresh } = usePrefs();
    const [items, setItems] = useState<WatchItem[]>([]);
    const [loading, setLoading] = useState(false);
    const [loaded, setLoaded] = useState(false);

    const refreshPrices = useCallback((symbols: string[]) => {
        symbols.forEach((sym) => {
            api.stocks.company(sym).then((d: any) => {
                const price = Number(d?.price);
                if (!(price > 0)) return;
                const change = Number(d.priceChange);
                setItems((prev) => prev.map((x) => (x.symbol === sym
                    ? {
                        ...x, current_price: price, price,
                        change_percent: Number(d.priceChangePercent ?? d.percentageChange ?? x.change_percent ?? 0),
                        prev_close: Number.isFinite(change) && change !== 0 ? price - change : x.prev_close,
                    }
                    : x)));
            }).catch(() => {});
        });
    }, []);

    const reload = useCallback(async () => {
        if (!currentUser) { setItems([]); setLoaded(true); return; }
        setLoading(true);
        try {
            const list = await api.watchlist.list();
            const rows = Array.isArray(list) ? (list as WatchItem[]) : [];
            setItems((prev) => {
                const old = new Map(prev.map((x) => [x.symbol, x]));
                return rows.map((r) => {
                    const o = old.get(r.symbol);
                    return o ? { ...r, current_price: r.current_price ?? o.current_price, price: r.price ?? o.price, change_percent: r.change_percent ?? o.change_percent, prev_close: o.prev_close } : r;
                });
            });
            // The list endpoint has no prices, so fetch them; the socket keeps them live after that.
            refreshPrices(rows.map((r) => r.symbol));
        } catch (e: any) {
            if (e?.status !== 401) console.warn('watchlist load failed', e);
        } finally {
            setLoading(false);
            setLoaded(true);
        }
    }, [currentUser, refreshPrices]);

    useEffect(() => {
        if (authReady) reload();
    }, [authReady, reload]);

    useEffect(() => {
        const a = events.on(EVT.WATCHLIST_REFRESH, () => reload());
        const b = events.on(EVT.WATCHLIST_CHANGED, () => reload());
        return () => { a(); b(); };
    }, [reload]);

    // Optional refresh every two minutes, in case the live feed is quiet
    const symbolKey = items.map((x) => x.symbol).join(',');
    useEffect(() => {
        if (!autoRefresh || !symbolKey) return;
        const t = setInterval(() => { if (!document.hidden) refreshPrices(symbolKey.split(',')); }, 120_000);
        return () => clearInterval(t);
    }, [autoRefresh, symbolKey, refreshPrices]);

    // Live prices over socket.io
    useEffect(() => {
        if (!currentUser) return;
        const sock = getSocket();
        let live = true;
        const join = async () => {
            try {
                const token = await currentUser.getIdToken();
                if (!live) return;
                joinUserRoom(token);
                joinWatchlistUpdates(token);
            } catch (e) { console.warn('live prices unavailable', e); }
        };
        sock.on('connect', join);
        if (sock.connected) join();
        else connectSocket(() => currentUser.getIdToken());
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
                        // The feed sends prices only; the day change is worked out from yesterday's close.
                        change_percent: cur.prev_close ? ((u.price - cur.prev_close) / cur.prev_close) * 100 : cur.change_percent,
                        _dir: u.price > old ? 1 : u.price < old ? -1 : cur._dir,
                        _last_updated: u.last_updated,
                    });
                }
                return prev.map((s) => map.get(s.symbol) || s);
            });
        });
        return () => { live = false; sock.off('connect', join); off(); disconnectSocket(); };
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
