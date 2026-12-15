// S&P 500, Nasdaq and Dow quotes, refreshed every minute and shared by
// whoever is listening (tape, home band).

import { useEffect, useState } from 'react';
import { api } from './api';

export interface IndexQ { symbol: string; fallback: string; name: string; price: number | null; change: number | null; pct: number | null; }

const BASE: IndexQ[] = [
    { symbol: '^GSPC', fallback: 'SPY', name: 'S&P 500', price: null, change: null, pct: null },
    { symbol: '^IXIC', fallback: 'QQQ', name: 'Nasdaq', price: null, change: null, pct: null },
    { symbol: '^DJI', fallback: 'DIA', name: 'Dow Jones', price: null, change: null, pct: null },
];

let snapshot: IndexQ[] = BASE;
const subs = new Set<(q: IndexQ[]) => void>();
let timer: number | null = null;

async function one(q: IndexQ): Promise<IndexQ> {
    for (const s of [q.symbol, q.fallback]) {
        try {
            const d: any = await api.stocks.company(s);
            const price = +(d.price ?? d.currentPrice ?? d.regularMarketPrice);
            if (Number.isFinite(price)) {
                return { ...q, price, change: +(d.priceChange ?? d.change ?? 0), pct: +(d.priceChangePercent ?? d.changePercent ?? d.percentageChange ?? 0) };
            }
        } catch { /* try fallback */ }
    }
    return q;
}

async function refresh() {
    snapshot = await Promise.all(snapshot.map(one));
    subs.forEach((f) => f(snapshot));
}

export function useIndices(): IndexQ[] {
    const [q, setQ] = useState(snapshot);
    useEffect(() => {
        subs.add(setQ);
        if (subs.size === 1) {
            refresh();
            timer = window.setInterval(refresh, 60_000);
        }
        return () => {
            subs.delete(setQ);
            if (!subs.size && timer) { clearInterval(timer); timer = null; }
        };
    }, []);
    return q;
}
