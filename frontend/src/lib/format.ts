// Number, date and price formatting shared across screens.

export function num(v: unknown): number | null {
    if (v === null || v === undefined || v === '' || v === '-') return null;
    const n = typeof v === 'number' ? v : parseFloat(String(v));
    return Number.isFinite(n) ? n : null;
}

export function fmt(v: number | null | undefined, digits = 2): string {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function usd(v: number | null | undefined, digits = 2): string {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    const s = fmt(Math.abs(v), digits);
    return (v < 0 ? '-$' : '$') + s;
}

export function pct(v: number | null | undefined, digits = 2): string {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    return (v >= 0 ? '+' : '') + fmt(v, digits) + '%';
}

export function arrow(v: number | null | undefined): string {
    return (v ?? 0) >= 0 ? '▲' : '▼';
}

export function compact(v: unknown, prefix = ''): string {
    const n = num(v);
    if (n === null) return typeof v === 'string' && v && v !== '-' ? v : '—';
    const a = Math.abs(n);
    if (a >= 1e12) return `${prefix}${(n / 1e12).toFixed(2)}T`;
    if (a >= 1e9) return `${prefix}${(n / 1e9).toFixed(2)}B`;
    if (a >= 1e6) return `${prefix}${(n / 1e6).toFixed(2)}M`;
    if (a >= 1e3) return `${prefix}${(n / 1e3).toFixed(1)}K`;
    return `${prefix}${n.toFixed(2)}`;
}

export function timeAgo(input?: string | number | null): string {
    if (input === null || input === undefined || input === '') return '';
    const d = typeof input === 'number' ? new Date(input < 1e12 ? input * 1000 : input) : new Date(input);
    if (isNaN(d.getTime())) return String(input);
    const diff = Date.now() - d.getTime();
    const m = Math.floor(diff / 60000);
    if (m < 1) return 'just now';
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h ago`;
    const days = Math.floor(h / 24);
    if (days < 7) return `${days}d ago`;
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

export function shortDate(input?: string | number | null): string {
    if (!input) return '—';
    const d = typeof input === 'number' ? new Date(input < 1e12 ? input * 1000 : input) : new Date(input);
    if (isNaN(d.getTime())) return String(input);
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

/** Price of a watchlist item, whichever field the backend filled in. */
export function itemPrice(s: { current_price?: number; price?: number }): number | null {
    return num(s.current_price) ?? num(s.price);
}

export function itemChange(s: { change_percent?: number; priceChangePercent?: number; price_change_percent?: number } & Record<string, any>): number | null {
    return num(s.change_percent) ?? num(s.priceChangePercent) ?? num(s.price_change_percent);
}

export function cleanCEO(name?: string): string {
    if (!name || name === '-') return '—';
    const cleaned = name.replace(/^(Mr\.?|Ms\.?|Mrs\.?|Miss\.?|Dr\.?|Prof\.?|Professor\.?)\s+/gi, '').replace(/,?\s+(Jr\.?|Sr\.?|II|III|IV|Ph\.?\s?D\.?|M\.?D\.?|CPA|CFA|MBA|Esq\.?)(?=,|\s|$)/gi, '').trim();
    const parts = cleaned.split(/\s+/).filter(Boolean);
    return parts.length > 2 ? `${parts[0]} ${parts[parts.length - 1]}` : cleaned;
}

export function dash(v: unknown): string {
    if (v === null || v === undefined || v === '' || v === '-') return '—';
    return String(v);
}
