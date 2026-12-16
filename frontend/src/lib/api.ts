// Typed fetch client for every backend endpoint listed in BACKEND_API.md.
// Thin on purpose — one function per route, returns parsed JSON. Call sites
// own their own loading/error state, same as before.

import { API_BASE_URL } from '../config';
import { getAuthHeaders } from './auth';
import type {
    StockItem,
    SubscriptionInfo,
    NewsArticle,
    Mover,
    IndexQuote,
    ScreenerRow,
    MarketStatus,
} from '../types/models';

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

interface RequestOpts {
    method?: Method;
    body?: unknown;
    query?: Record<string, string | number | boolean | undefined | null>;
    auth?: boolean;
    headers?: Record<string, string>;
    signal?: AbortSignal;
    source?: string; // X-Request-Source header value
}

async function request<T>(path: string, opts: RequestOpts = {}): Promise<T> {
    const { method = 'GET', body, query, auth = true, headers = {}, signal, source } = opts;

    let url = `${API_BASE_URL}${path}`;
    if (query) {
        const qs = new URLSearchParams();
        for (const [k, v] of Object.entries(query)) {
            if (v === undefined || v === null) continue;
            qs.append(k, String(v));
        }
        const str = qs.toString();
        if (str) url += (url.includes('?') ? '&' : '?') + str;
    }

    const finalHeaders: Record<string, string> = { ...headers };
    if (body !== undefined && !(body instanceof FormData)) {
        finalHeaders['Content-Type'] = 'application/json';
    }
    if (source) finalHeaders['X-Request-Source'] = source;
    if (auth) {
        Object.assign(finalHeaders, await getAuthHeaders());
    }

    const res = await fetch(url, {
        method,
        headers: finalHeaders,
        credentials: 'include',
        body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body),
        signal,
    });

    if (res.status === 204) return undefined as T;

    const text = await res.text();
    let data: unknown;
    try {
        data = text ? JSON.parse(text) : null;
    } catch {
        data = text;
    }

    if (!res.ok) {
        const err: any = new Error(
            (data as any)?.error || (data as any)?.message || `HTTP ${res.status}`
        );
        err.status = res.status;
        err.body = data;
        throw err;
    }
    return data as T;
}

export { request };

// ---------- Core / health ----------
export const core = {
    health: () => request<{ status: string; timestamp: string }>('/api/health', { auth: false }),
    stats: () => request<any>('/api/stats'),
    getProfilePicture: () => request<{ profile_picture: string | null }>('/api/user/profile-picture'),
    setProfilePicture: (profile_picture: string) =>
        request<{ success: boolean }>('/api/user/profile-picture', { method: 'POST', body: { profile_picture } }),
    deleteProfilePicture: () => request<{ success: boolean }>('/api/user/profile-picture', { method: 'DELETE' }),
};

// ---------- Watchlist ----------
export const watchlist = {
    list: (limit?: number) =>
        request<StockItem[]>('/api/watchlist', { query: { limit } }),
    add: (payload: {
        symbol: string;
        category?: string;
        notes?: string;
        priority?: number;
        target_price?: number;
        stop_loss?: number;
        alert_enabled?: boolean;
        company_name?: string;
    }) => request<{ success: boolean; message: string; item: StockItem }>('/api/watchlist', { method: 'POST', body: payload }),
    remove: (symbol: string) =>
        request<{ message: string }>(`/api/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),
    update: (symbol: string, patch: Record<string, unknown>) =>
        request<{ message: string; item: StockItem }>(`/api/watchlist/${encodeURIComponent(symbol)}`, { method: 'PUT', body: patch }),
    updateNotes: (symbol: string, notes: string) =>
        request<{ message: string; notes: string }>(`/api/watchlist/${encodeURIComponent(symbol)}/notes`, { method: 'PUT', body: { notes } }),
    categories: () => request<{ categories: string[] }>('/api/watchlist/categories'),
    stats: () => request<any>('/api/watchlist/stats'),
    clear: () => request<{ message: string }>('/api/watchlist/clear', { method: 'DELETE' }),
    /** updates: { SYMBOL: { field: value } } */
    batch: (updates: Record<string, Record<string, unknown>>) =>
        request<{ message: string }>('/api/watchlist/batch', { method: 'PUT', body: { updates } }),
    details: (symbol: string) =>
        request<any>(`/api/watchlist/${encodeURIComponent(symbol)}/details`),
};

// ---------- Stock data / search ----------
export const stocks = {
    search: (symbol: string, source?: string) =>
        request<any>('/api/search', { method: 'POST', body: { symbol }, auth: false, source }),
    get: (symbol: string) => request<any>(`/api/stock/${encodeURIComponent(symbol)}`),
    searchStocks: (q: string) =>
        request<{ results: any[]; query: string; source?: string; message?: string }>(
            '/api/search/stocks',
            { query: { q }, auth: false }
        ),
    searchCEO: (q: string) =>
        request<Array<{ ceo_name: string; company_name: string; symbol: string }>>(
            '/api/search/ceo',
            { query: { q }, auth: false }
        ),
    searchCompanies: (q: string) =>
        request<{ results: Array<{ symbol: string; name: string; exchange: string; type: string; display_name: string }>; query: string; source?: string }>(
            '/api/search/companies',
            { query: { q }, auth: false }
        ),
    chart: (
        symbol: string,
        range: '1D' | '5D' | '1W' | '1M' | '3M' | '6M' | 'YTD' | '1Y' | '5Y' | 'ALL' = '1M'
    ) =>
        request<Array<{ date: string; open: number; high: number; low: number; close: number; volume: number }>>(
            `/api/chart/${encodeURIComponent(symbol)}`,
            { query: { range }, auth: false }
        ),
    company: (symbol: string) => request<any>(`/api/company/${encodeURIComponent(symbol)}`, { auth: false }),
    companyNetwork: (symbol: string) =>
        request<{ symbol: string; name: string; description: string; sector: string; industry: string; website: string; network: { center: any; nodes: any[] } }>(
            `/api/company/${encodeURIComponent(symbol)}/network`,
            { auth: false }
        ),
};

// ---------- Market ----------
export const market = {
    status: () => request<MarketStatus & { is_open?: boolean }>('/api/market-status', { auth: false }),
    analysis: () =>
        request<{ analysis: string | null; data: { topMovers: Mover[]; upcomingEvents: any[]; sectorPerformance: any[] }; generated_at: string; fallback: boolean }>(
            '/api/market/analysis',
            { auth: false }
        ),
    topPerformer: (date?: string, universe: 'watchlist' | 'sp500' = 'watchlist', limit?: number) =>
        request<any>('/api/market/top-performer', { query: { date, universe, limit } }),
    earnings: () =>
        request<Array<{ symbol: string; company_name: string; earnings_date: string; estimate: number; actual: number; surprise: number; quarter: string; year: number; hour: string }>>(
            '/api/market/earnings',
            { auth: false }
        ),
    insiderTrading: (symbol: string) =>
        request<Array<any>>(`/api/market/insider-trading/${encodeURIComponent(symbol)}`, { auth: false }),
    analystRatings: (symbol: string) =>
        request<any>(`/api/market/analyst-ratings/${encodeURIComponent(symbol)}`, { auth: false }),
    sectorsBatch: (symbols: string[]) =>
        request<Record<string, string>>('/api/sectors/batch', { method: 'POST', body: { symbols } }),
    screener: (type: 'upcoming-earnings' | 'daily-price-jumps' | 'daily-price-dips' | 'analyst-picks' | 'highest-implied-volatility') =>
        request<{ screener: string; results: ScreenerRow[] }>(`/api/screener/${type}`, { auth: false }),
    correlation: (symbols: string[]) =>
        request<{ symbols: string[]; matrix: number[][]; period: string }>('/api/stocks/correlation', {
            method: 'POST',
            body: { symbols: symbols.slice(0, 20) },
        }),
};

// ---------- News & social ----------
export const news = {
    market: (opts: { limit?: number; page?: number; q?: string } = {}) =>
        request<{ articles: NewsArticle[]; page: number; limit: number }>('/api/news/market', { query: opts, auth: false }),
    company: (symbol: string, opts: { page?: number; limit?: number } = {}) =>
        request<{ articles: NewsArticle[]; page: number; limit: number; hasMore: boolean }>(
            `/api/news/company/${encodeURIComponent(symbol)}`,
            { query: opts, auth: false }
        ),
};

export const stocktwits = {
    messages: (symbol: string, opts: { limit?: number; max?: string | number } = {}) =>
        request<{ symbol: string; messages: any[]; count: number; cursor: any; has_more: boolean }>(
            `/api/stocktwits/${encodeURIComponent(symbol)}`,
            { query: opts, auth: false }
        ),
    sentiment: (symbol: string) =>
        request<{ symbol: string; sentiment: { bullish: number; bearish: number; neutral: number } | null }>(
            `/api/stocktwits/${encodeURIComponent(symbol)}/sentiment`,
            { auth: false }
        ),
    trending: (limit?: number) =>
        request<{ trending: Array<string | { symbol: string; title?: string; watchlist_count?: number }>; count: number }>('/api/stocktwits/trending', { query: { limit }, auth: false }),
};

// ---------- Alerts ----------
export const alerts = {
    list: (symbol?: string) =>
        request<Array<{ alert_id: string; symbol: string; target_price: number; alert_type: 'above' | 'below'; created_at: string }>>(
            '/api/alerts',
            { query: { symbol } }
        ),
    create: (payload: { symbol: string; target_price: number; alert_type: 'above' | 'below' }) =>
        request<{ message: string; alert_id: string }>('/api/alerts', { method: 'POST', body: payload }),
    remove: (alert_id: string) =>
        request<{ message: string }>(`/api/alerts/${encodeURIComponent(alert_id)}`, { method: 'DELETE' }),
};

// ---------- Chat / AI ----------
export const chat = {
    send: (message: string, thread_id?: string) =>
        request<{ success: boolean; response: string; timestamp: string; usage: { used: number; limit: number; tier: string } }>(
            '/api/chat',
            { method: 'POST', body: { message, thread_id } }
        ),
    // SSE streaming — call sites consume via EventSource; this returns the URL and body.
    streamUrl: () => `${API_BASE_URL}/api/chat/stream`,
    listThreads: () =>
        request<{ success: boolean; threads: Array<{ id: string; title: string; created_at: string }> }>('/api/chat/threads'),
    createThread: (title?: string) =>
        request<{ success: boolean; thread: { id: string; title: string; created_at: string } }>(
            '/api/chat/threads',
            { method: 'POST', body: { title } }
        ),
    deleteThread: (id: string) =>
        request<{ success: boolean }>(`/api/chat/threads/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    renameThread: (id: string, title: string) =>
        request<{ success: boolean }>(`/api/chat/threads/${encodeURIComponent(id)}`, { method: 'PATCH', body: { title } }),
    threadHistory: (id: string, limit?: number) =>
        request<{ success: boolean; history: any[] }>(
            `/api/chat/threads/${encodeURIComponent(id)}/history`,
            { query: { limit } }
        ),
    history: (limit?: number) =>
        request<{ success: boolean; history: any[] }>('/api/chat/history', { query: { limit } }),
    clear: () => request<{ success: boolean; message: string }>('/api/chat/clear', { method: 'DELETE' }),
    status: () =>
        request<{ success: boolean; status: 'available' | 'unavailable'; rate_limit: { can_send: boolean; used_today: number; daily_limit: number; tier: string; upgrade_required?: boolean } }>(
            '/api/chat/status'
        ),
    stockAnalysis: (symbol: string) =>
        request<{ success: boolean; symbol: string; analysis: string; cached: boolean; generated_at: string }>(
            `/api/stock/${encodeURIComponent(symbol)}/ai-analysis`
        ),
    stockInsight: (symbol: string, period: '7d' | '1mo' | '6mo' | '1y' = '1mo') =>
        request<{ symbol: string; change_percent: number; period_high: number; period_low: number; start_price: number; current_price: number; period: string; ai_insight: string }>(
            `/api/stock/${encodeURIComponent(symbol)}/ai-insight`,
            { query: { period } }
        ),
};

// ---------- AI Suite (sub-gated) ----------
export const ai = {
    morningBrief: (refresh = false) =>
        request<any>('/api/ai/morning-brief', { query: { refresh: refresh ? 1 : 0 } }),
    thesis: (symbol: string) =>
        request<any>('/api/ai/thesis', { method: 'POST', body: { symbol } }),
    healthScore: (refresh = false) =>
        request<any>('/api/ai/health-score', { query: { refresh: refresh ? 1 : 0 } }),
    sectorRotation: (refresh = false) =>
        request<any>('/api/ai/sector-rotation', { query: { refresh: refresh ? 1 : 0 } }),
    earningsBreakdown: (symbol: string) =>
        request<any>('/api/ai/earnings-breakdown', { query: { symbol } }),
    portfolioGuidance: (refresh = false) =>
        request<any>('/api/ai/portfolio-guidance', { query: { refresh: refresh ? 1 : 0 } }),
};

// ---------- Paper trading ----------
export const paperTrading = {
    portfolio: () => request<any>('/api/paper-trading/portfolio'),
    placeOrder: (payload: {
        symbol: string;
        side: 'buy' | 'sell';
        quantity: number;
        order_type: 'market' | 'limit';
        limit_price?: number;
    }) =>
        request<{ success: boolean; order_id: string; message: string; order: any }>(
            '/api/paper-trading/orders',
            { method: 'POST', body: payload }
        ),
    orders: (opts: { status?: 'pending' | 'filled' | 'canceled'; limit?: number } = {}) =>
        request<any[]>('/api/paper-trading/orders', { query: opts }),
    cancelOrder: (order_id: string) =>
        request<{ success: boolean; message: string }>(`/api/paper-trading/orders/${encodeURIComponent(order_id)}`, { method: 'DELETE' }),
    trades: (limit?: number) => request<any[]>('/api/paper-trading/trades', { query: { limit } }),
    analytics: () => request<any>('/api/paper-trading/analytics'),
    history: (limit?: number) => request<any[]>('/api/paper-trading/history', { query: { limit } }),
    reset: () => request<any>('/api/paper-trading/reset', { method: 'POST' }),
};

// ---------- Billing ----------
export const billing = {
    subscription: () => request<SubscriptionInfo>('/api/billing/subscription'),
    createCheckout: (price_id: string) =>
        request<{ checkout_url: string }>('/api/billing/create-checkout', { method: 'POST', body: { price_id } }),
    portal: () => request<{ portal_url: string }>('/api/billing/portal', { method: 'POST' }),
};

// ---------- Stock notes ----------
export const stockNotes = {
    get: (symbol: string) =>
        request<{ symbol: string; note: string; updated_at: string }>(`/api/stock-notes/${encodeURIComponent(symbol)}`),
    set: (symbol: string, note: string) =>
        request<{ symbol: string; note: string; updated_at: string }>(
            `/api/stock-notes/${encodeURIComponent(symbol)}`,
            { method: 'PUT', body: { note } }
        ),
    remove: (symbol: string) =>
        request<{ message: string }>(`/api/stock-notes/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),
};

// ---------- Misc ----------
export const map = {
    locations: () =>
        request<{ companies: Array<{ symbol: string; name: string; city: string; sector: string; industry: string; marketCap: number; website: string; lat: number; lng: number }>; count: number; timestamp: string }>(
            '/api/companies/locations',
            { auth: false }
        ),
};

export const youtube = {
    search: (q: string, max_results = 6) =>
        request<{ videos: Array<{ id: string; title: string; description: string; thumbnail: string; channel: string; published_at: string; url: string }>; search_url: string; query: string }>(
            '/api/youtube/search',
            { query: { q, max_results }, auth: false }
        ),
};

// Convenience export
export const api = {
    core,
    watchlist,
    stocks,
    market,
    news,
    stocktwits,
    alerts,
    chat,
    ai,
    paperTrading,
    billing,
    stockNotes,
    map,
    youtube,
    request,
};

export type Api = typeof api;
export type { IndexQuote };
