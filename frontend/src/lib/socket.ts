// SocketIO client. Lazy singleton — connects once a signed-in user asks for it.
// The server only accepts a connection whose first request (long-polling)
// carries a Firebase ID token, then upgrades it to a websocket.

import { io, Socket } from 'socket.io-client';
import { API_BASE_URL } from '../config';

let socket: Socket | null = null;

export function getSocket(): Socket {
    if (socket) return socket;
    socket = io(API_BASE_URL, {
        autoConnect: false,
        transports: ['polling', 'websocket'],
        withCredentials: true,
        reconnection: true,
        reconnectionDelay: 1200,
        reconnectionDelayMax: 30_000,
    });
    return socket;
}

/** Connects as the signed-in user, fetching the token again for every reconnect. */
export async function connectSocket(getToken: () => Promise<string>): Promise<void> {
    const s = getSocket();
    const authorize = async () => {
        try {
            s.io.opts.extraHeaders = { Authorization: `Bearer ${await getToken()}` };
        } catch (e) {
            console.warn('live prices unavailable', e);
        }
    };
    // Firebase returns its cached token at once unless it has expired, in which
    // case this attempt is refused and the next one carries the new token.
    s.io.on('reconnect_attempt', authorize);
    await authorize();
    // The user may have signed out while we were waiting for the token
    if (s === socket) s.connect();
}

/** Drops the connection so the next user on this browser starts a fresh one. */
export function disconnectSocket(): void {
    socket?.disconnect();
    socket = null;
}

// The server identifies the user from the Firebase ID token, never from an id we send.
export function joinUserRoom(token: string): void {
    getSocket().emit('join_user_room', { token });
}

export function joinWatchlistUpdates(token: string): void {
    getSocket().emit('join_watchlist_updates', { token });
}

export function joinMarketUpdates(): void {
    getSocket().emit('join_market_updates');
}

export function joinNewsUpdates(): void {
    getSocket().emit('join_news_updates');
}

export function trackStockView(symbol: string): void {
    getSocket().emit('track_stock_view', { symbol });
}

export function untrackStockView(symbol: string): void {
    getSocket().emit('untrack_stock_view', { symbol });
}

export function trackSearchStock(symbols: string[]): void {
    getSocket().emit('track_search_stock', { symbols });
}

// Server → Client helpers
export interface WatchlistUpdatePayload {
    prices: Array<{
        symbol: string;
        price: number;
        price_change?: number;
        price_change_percent?: number;
        change_percent?: number;
        priceChangePercent?: number;
        last_updated?: string;
        _fresh?: boolean;
    }>;
    timestamp: string;
}

export function onWatchlistUpdated(cb: (p: WatchlistUpdatePayload) => void): () => void {
    const s = getSocket();
    s.on('watchlist_updated', cb);
    return () => s.off('watchlist_updated', cb);
}

export function onMarketStatusUpdated(cb: (p: any) => void): () => void {
    const s = getSocket();
    s.on('market_status_updated', cb);
    return () => s.off('market_status_updated', cb);
}
