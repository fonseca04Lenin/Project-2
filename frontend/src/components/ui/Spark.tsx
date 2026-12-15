// Small SVG sparkline. Pass `data`, or a `symbol` to fetch today's 1D closes.
// Fetches are cached per symbol for a few minutes so lists don't refetch.

import { useEffect, useState } from 'react';
import { api } from '../../lib/api';

const cache = new Map<string, { at: number; data: number[] | null; p?: Promise<number[] | null> }>();
const TTL = 5 * 60 * 1000;

function load(symbol: string): Promise<number[] | null> {
    const hit = cache.get(symbol);
    if (hit && Date.now() - hit.at < TTL) return hit.p || Promise.resolve(hit.data);
    const p = api.stocks.chart(symbol, '1D')
        .then((rows) => {
            const d = Array.isArray(rows) ? rows.map((r: any) => +r.close).filter((n) => Number.isFinite(n)) : [];
            const out = d.length > 1 ? d : null;
            cache.set(symbol, { at: Date.now(), data: out });
            return out;
        })
        .catch(() => { cache.set(symbol, { at: Date.now(), data: null }); return null; });
    cache.set(symbol, { at: Date.now(), data: null, p });
    return p;
}

export function Spark({ symbol, data, w = 84, h = 28, up }: { symbol?: string; data?: number[]; w?: number; h?: number; up?: boolean }) {
    const [d, setD] = useState<number[] | null>(data || null);

    useEffect(() => {
        if (data) { setD(data); return; }
        if (!symbol) return;
        let live = true;
        load(symbol).then((x) => { if (live) setD(x); });
        return () => { live = false; };
    }, [symbol, data]);

    if (!d || d.length < 2) return <svg width={w} height={h} aria-hidden="true"><line x1="0" x2={w} y1={h / 2} y2={h / 2} stroke="var(--line2)" strokeDasharray="2 4" /></svg>;
    const mn = Math.min(...d), mx = Math.max(...d), r = mx - mn || 1;
    const isUp = up ?? d[d.length - 1] >= d[0];
    const pts = d.map((v, i) => `${((i / (d.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - mn) / r) * (h - 4)).toFixed(1)}`).join(' ');
    return (
        <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
            <polyline points={pts} fill="none" stroke={isUp ? 'var(--go)' : 'var(--stop)'} strokeWidth="1.8" strokeLinejoin="round" />
        </svg>
    );
}
