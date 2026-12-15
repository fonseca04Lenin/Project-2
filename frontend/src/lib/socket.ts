// SocketIO client. Lazy singleton — connects on first subscription.

import { io, Socket } from 'socket.io-client';
import { API_BASE_URL } from '../config';

let socket: Socket | null = null;

export function getSocket(): Socket {
    if (socket) return socket;
    socket = io(API_BASE_URL, {
        transports: ['websocket', 'polling'],
        withCredentials: true,
        reconnection: true,
        reconnectionDelay: 1200,
        reconnectionDelayMax: 10_000,
    });
    return socket;
}

export function joinUserRoom(user_id: string): void {
    getSocket().emit('join_user_room', { user_id });
}

export function joinWatchlistUpdates(user_id: string): void {
    getSocket().emit('join_watchlist_updates', { user_id });
}

export function joinMarketUpdates(): void {
    getSocket().emit('join_market_updates');
}

export function joinNewsUpdates(): void {
    getSocket().emit('join_news_updates');
}

export function trackStockView(user_id: string, symbol: string): void {
    getSocket().emit('track_stock_view', { user_id, symbol });
}

export function untrackStockView(user_id: string, symbol: string): void {
    getSocket().emit('untrack_stock_view', { user_id, symbol });
}

export function trackSearchStock(user_id: string, symbols: string[]): void {
    getSocket().emit('track_search_stock', { user_id, symbols });
}

export function sendChatMessage(user_id: string, message: string): void {
    getSocket().emit('chat_message', { user_id, message });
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

export interface ChatResponsePayload {
    success: boolean;
    response: string;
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

export function onChatResponse(cb: (p: ChatResponsePayload) => void): () => void {
    const s = getSocket();
    s.on('chat_response', cb);
    return () => s.off('chat_response', cb);
}

export function onChatError(cb: (p: { error: string; response?: string }) => void): () => void {
    const s = getSocket();
    s.on('chat_error', cb);
    return () => s.off('chat_error', cb);
}
