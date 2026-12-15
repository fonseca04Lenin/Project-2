// ⌘K search across stocks, CEOs and companies.

import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../../lib/api';
import { useWatchlist } from '../../lib/watchlist';
import { fmt, itemPrice, itemChange, pct } from '../../lib/format';

type Kind = 'stocks' | 'people' | 'companies';
interface Hit { sym: string; title: string; sub: string; right?: string; rightClass?: string; ceo?: boolean; }

export function SearchPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
    const navigate = useNavigate();
    const { items } = useWatchlist();
    const [q, setQ] = useState('');
    const [kind, setKind] = useState<Kind>('stocks');
    const [hits, setHits] = useState<Hit[]>([]);
    const [sel, setSel] = useState(0);
    const [busy, setBusy] = useState(false);
    const inputRef = useRef<HTMLInputElement>(null);

    useEffect(() => { if (open) { setQ(''); setSel(0); setTimeout(() => inputRef.current?.focus(), 20); } }, [open]);

    useEffect(() => {
        if (!open) return;
        const term = q.trim();
        if (!term) {
            setHits(items.slice(0, 8).map((s) => {
                const c = itemChange(s);
                return { sym: s.symbol, title: s.symbol, sub: s.company_name || s.name || 'On your watchlist', right: `$${fmt(itemPrice(s))} ${pct(c)}`, rightClass: (c ?? 0) >= 0 ? 'up' : 'down' };
            }));
            return;
        }
        let live = true;
        setBusy(true);
        const t = setTimeout(async () => {
            try {
                let out: Hit[] = [];
                if (kind === 'stocks') {
                    const r = await api.stocks.searchStocks(term);
                    out = (r.results || []).map((x: any) => ({ sym: x.symbol, title: x.symbol, sub: x.name || x.display_name || '', right: x.exchange }));
                } else if (kind === 'people') {
                    const r = await api.stocks.searchCEO(term);
                    out = (Array.isArray(r) ? r : []).map((x) => ({ sym: x.symbol, title: x.ceo_name, sub: `CEO, ${x.company_name}`, right: x.symbol, ceo: true }));
                } else {
                    const r = await api.stocks.searchCompanies(term);
                    out = (r.results || []).map((x) => ({ sym: x.symbol, title: x.name || x.display_name, sub: x.exchange || x.type || '', right: x.symbol }));
                }
                if (/^[A-Za-z.^]{1,6}$/.test(term) && kind === 'stocks' && !out.some((h) => h.sym.toUpperCase() === term.toUpperCase())) {
                    out.unshift({ sym: term.toUpperCase(), title: term.toUpperCase(), sub: 'Open this symbol' });
                }
                if (live) { setHits(out.slice(0, 12)); setSel(0); }
            } catch {
                if (live) setHits([]);
            } finally {
                if (live) setBusy(false);
            }
        }, 220);
        return () => { live = false; clearTimeout(t); };
    }, [q, kind, open, items]);

    if (!open) return null;

    const go = (h: Hit) => { onClose(); navigate(`/stock/${encodeURIComponent(h.sym)}`, h.ceo ? { state: { ceo: true } } : undefined); };

    return (
        <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
            <div className="sheet pal" role="dialog" aria-label="Search">
                <input
                    ref={inputRef}
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder={kind === 'people' ? 'Search by CEO name' : kind === 'companies' ? 'Search by company name' : 'Symbol or company'}
                    aria-label="Search"
                    onKeyDown={(e) => {
                        if (e.key === 'ArrowDown') { e.preventDefault(); setSel((s) => Math.min(hits.length - 1, s + 1)); }
                        if (e.key === 'ArrowUp') { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
                        if (e.key === 'Enter' && hits[sel]) go(hits[sel]);
                        if (e.key === 'Escape') onClose();
                        if (e.key === 'Tab') { e.preventDefault(); setKind((k) => (k === 'stocks' ? 'people' : k === 'people' ? 'companies' : 'stocks')); }
                    }}
                />
                <div className="tabsr">
                    {(['stocks', 'people', 'companies'] as Kind[]).map((k) => (
                        <button key={k} type="button" className={`tag ${kind === k ? 'on' : ''}`} onClick={() => { setKind(k); inputRef.current?.focus(); }}>
                            {k === 'stocks' ? 'Stocks' : k === 'people' ? 'People' : 'Companies'}
                        </button>
                    ))}
                    <span className="faint xs m" style={{ marginLeft: 'auto', alignSelf: 'center' }}>{busy ? 'Searching…' : 'Tab switches · Enter opens'}</span>
                </div>
                <div className="res">
                    {!q.trim() && hits.length > 0 && <div className="faint xs m" style={{ padding: '10px 20px 4px' }}>Your watchlist</div>}
                    {hits.map((h, i) => (
                        <button key={`${h.sym}-${i}`} type="button" className={`ritem ${i === sel ? 'sel' : ''}`} onMouseEnter={() => setSel(i)} onClick={() => go(h)}>
                            <span><b className="sym">{h.title}</b><small>{h.sub}</small></span>
                            <span className={`m xs ${h.rightClass || ''}`}>{h.right}</span>
                        </button>
                    ))}
                    {q.trim() && !busy && hits.length === 0 && <p className="faint" style={{ padding: '16px 20px' }}>No matches.</p>}
                </div>
            </div>
        </div>
    );
}
