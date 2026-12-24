// Watchlist ledger: live prices, day change blocks, change since added,
// categories (filter, re-assign, bulk edit), notes, sorting, a correlation
// heatmap and clearing the list.

import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { useAuth } from '../lib/auth';
import { useWatchlist, WatchItem } from '../lib/watchlist';
import { useAlerts } from '../lib/alerts';
import { usePrefs } from '../lib/prefs';
import { useMoney } from '../lib/money';
import { notify } from '../lib/notifications';
import { arrow, fmt, itemChange, itemPrice, num, pct } from '../lib/format';
import { Ticker } from '../components/ui/Ticker';
import { Spark } from '../components/ui/Spark';
import { Seg } from '../components/ui/Seg';
import { Icon } from '../components/ui/Icon';

type SortKey = 'symbol' | 'price' | 'day' | 'since' | 'category';

function since(s: WatchItem): number | null {
    const o = num(s.original_price);
    const p = itemPrice(s);
    return o && p ? ((p - o) / o) * 100 : null;
}

function Row({ s, i, edit, draft, setDraft, onRemove, hasAlert, sparks, showDay, categories }: {
    s: WatchItem; i: number; edit: boolean; draft?: string; setDraft: (v: string) => void;
    onRemove: () => void; hasAlert: boolean; sparks: boolean; showDay: boolean; categories: string[];
}) {
    const navigate = useNavigate();
    const { money } = useMoney();
    const ref = useRef<HTMLTableRowElement>(null);
    const p = itemPrice(s);
    const c = itemChange(s);
    const sa = since(s);
    const prev = useRef(p);

    useEffect(() => {
        const el = ref.current;
        if (el && prev.current != null && p != null && p !== prev.current) {
            el.classList.remove('in', 'rowflash-up', 'rowflash-down');
            void el.offsetWidth;
            el.classList.add(p > prev.current ? 'rowflash-up' : 'rowflash-down');
        }
        prev.current = p;
    }, [p]);

    return (
        <tr ref={ref} className="in" style={{ animationDelay: `${Math.min(i, 12) * 35}ms` }}
            onClick={() => !edit && navigate(`/stock/${encodeURIComponent(s.symbol)}`, { state: { isFromWatchlist: true } })}>
            <td><div className="cell2"><span className="sym">{s.symbol}</span>{hasAlert && <span className="ai m xs" title="Has a price alert"> ◆</span>}<small>{s.company_name || s.name}</small></div></td>
            <td className="hide-s">{sparks && <Spark symbol={s.symbol} w={110} h={30} />}</td>
            <td className="n px">{p != null ? <Ticker value={money(p)} /> : '—'}</td>
            {showDay && <td className="n"><span className={`blk ${c == null ? 'flat' : c >= 0 ? 'up' : 'down'}`}>{c == null ? '—' : `${arrow(c)} ${fmt(Math.abs(c))}%`}</span></td>}
            <td className={`n num ${sa == null ? 'faint' : sa >= 0 ? 'up' : 'down'}`}>{pct(sa)}</td>
            <td className="hide-s" onClick={(e) => edit && e.stopPropagation()}>
                {edit ? (
                    <input className="input" style={{ height: 32, fontSize: 14, width: 140 }} list="wl-cats" value={draft ?? s.category ?? 'General'} onChange={(e) => setDraft(e.target.value)} aria-label={`Category for ${s.symbol}`} />
                ) : <span className="m xs muted">{s.category || 'General'}</span>}
                <datalist id="wl-cats">{categories.map((c2) => <option key={c2} value={c2} />)}</datalist>
            </td>
            <td className="hide-s faint small" style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.notes || '—'}</td>
            <td onClick={(e) => e.stopPropagation()}><button className="rm" aria-label={`Remove ${s.symbol}`} onClick={onRemove}><Icon name="x" size={14} stroke={2.5} /></button></td>
        </tr>
    );
}

function Correlation({ symbols }: { symbols: string[] }) {
    const [data, setData] = useState<{ symbols: string[]; matrix: number[][]; period: string } | null>(null);
    const [err, setErr] = useState('');
    useEffect(() => {
        if (symbols.length < 2) return;
        setData(null); setErr('');
        api.market.correlation(symbols.slice(0, 12)).then(setData).catch((e) => setErr(e?.message || 'Could not compute correlation'));
    }, [symbols.join(',')]); // eslint-disable-line react-hooks/exhaustive-deps

    if (symbols.length < 2) return <p className="empty">Add at least two stocks to compare how they move together.</p>;
    if (err) return <p className="err mt16">{err}</p>;
    if (!data) return <div className="mt16"><span className="spin" /> <span className="faint small">Computing…</span></div>;
    const col = (v: number) => (v >= 0 ? `rgba(43,212,109,${0.1 + v * 0.9})` : `rgba(255,91,58,${0.25 + -v * 0.75})`);
    const tpl = { gridTemplateColumns: `64px repeat(${data.symbols.length}, minmax(0, 1fr))` };
    return (
        <>
            <div className="scroll">
                <div className="corr" style={{ minWidth: 80 + data.symbols.length * 52, maxWidth: 64 + data.symbols.length * 96 }}>
                    <div style={tpl}><span />{data.symbols.map((s) => <span key={s} className="h">{s}</span>)}</div>
                    {data.symbols.map((a, i) => (
                        <div key={a} style={tpl}>
                            <span className="h" style={{ justifyContent: 'start' }}>{a}</span>
                            {data.matrix[i].map((v, j) => (
                                <span key={j} title={`${a} / ${data.symbols[j]}: ${v.toFixed(2)}`} style={{ background: col(v), color: v > 0.55 ? 'var(--dark)' : 'var(--ink)', animation: `rise .4s ${(i + j) * 20}ms both` }}>{v.toFixed(2)}</span>
                            ))}
                        </div>
                    ))}
                </div>
            </div>
            <p className="faint small mt16">Correlation of daily returns over {data.period || 'the last 90 days'}. Green: the two tend to move together. Vermilion: they move apart. Lots of deep green means less diversification.</p>
        </>
    );
}

export default function Watchlist() {
    const { currentUser } = useAuth();
    const { items, loaded, categories, add, remove, reload } = useWatchlist();
    const { alerts } = useAlerts();
    const prefs = usePrefs();
    const [cat, setCat] = useState('All');
    const [view, setView] = useState<'table' | 'corr'>('table');
    const [sort, setSort] = useState<{ k: SortKey; dir: 1 | -1 }>({ k: 'symbol', dir: 1 });
    const [edit, setEdit] = useState(false);
    const [drafts, setDrafts] = useState<Record<string, string>>({});
    const [sym, setSym] = useState('');
    const [newCat, setNewCat] = useState('');
    const [busy, setBusy] = useState(false);
    const [confirmClear, setConfirmClear] = useState(false);

    const counts = useMemo(() => {
        const m: Record<string, number> = {};
        items.forEach((s) => { const k = s.category || 'General'; m[k] = (m[k] || 0) + 1; });
        return m;
    }, [items]);

    useEffect(() => { if (cat !== 'All' && !counts[cat]) setCat('All'); }, [counts, cat]);

    const rows = useMemo(() => {
        const f = items.filter((s) => cat === 'All' || (s.category || 'General').toLowerCase() === cat.toLowerCase());
        const val = (s: WatchItem): number | string => {
            switch (sort.k) {
                case 'price': return itemPrice(s) ?? -Infinity;
                case 'day': return itemChange(s) ?? -Infinity;
                case 'since': return since(s) ?? -Infinity;
                case 'category': return s.category || 'General';
                default: return s.symbol;
            }
        };
        return [...f].sort((a, b) => { const x = val(a), y = val(b); return (x > y ? 1 : x < y ? -1 : 0) * sort.dir; });
    }, [items, cat, sort]);

    const stats = useMemo(() => {
        const withDay = items.filter((s) => itemChange(s) != null);
        const best = [...withDay].sort((a, b) => itemChange(b)! - itemChange(a)!)[0];
        const worst = [...withDay].sort((a, b) => itemChange(a)! - itemChange(b)!)[0];
        const sinces = items.map(since).filter((v): v is number => v != null);
        const avg = sinces.length ? sinces.reduce((a, b) => a + b, 0) / sinces.length : null;
        const top = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
        return { best, worst, avg, top };
    }, [items, counts]);

    const alertSyms = useMemo(() => new Set(alerts.map((a) => a.symbol)), [alerts]);

    const submit = async (e: FormEvent) => {
        e.preventDefault();
        if (!sym.trim()) return;
        setBusy(true);
        const ok = await add(sym, newCat.trim() || (cat !== 'All' ? cat : undefined));
        setBusy(false);
        if (ok) { setSym(''); }
    };

    const saveEdits = async () => {
        const updates = Object.entries(drafts)
            .filter(([s, c]) => c.trim() && c.trim() !== (items.find((i) => i.symbol === s)?.category || 'General'))
            .map(([symbol, category]) => ({ symbol, category: category.trim() }));
        if (!updates.length) { setEdit(false); return; }
        setBusy(true);
        try {
            await api.watchlist.batch(Object.fromEntries(updates.map((u) => [u.symbol, { category: u.category }])));
            notify(`Updated ${updates.length} categor${updates.length > 1 ? 'ies' : 'y'}`, 'success');
        } catch {
            // fall back to one-by-one updates
            try {
                await Promise.all(updates.map((u) => api.watchlist.update(u.symbol, { category: u.category })));
                notify('Categories updated', 'success');
            } catch (e: any) { notify(e?.message || 'Could not update categories', 'error'); }
        }
        setBusy(false);
        setEdit(false);
        setDrafts({});
        reload();
    };

    const clearAll = async () => {
        setBusy(true);
        try { await api.watchlist.clear(); notify('Watchlist cleared', 'success'); reload(); }
        catch (e: any) { notify(e?.message || 'Could not clear the watchlist', 'error'); }
        setBusy(false);
        setConfirmClear(false);
    };

    const th = (k: SortKey, label: string, n = false, cls = '') => (
        <th className={`${n ? 'n' : ''} ${cls}`} aria-sort={sort.k === k ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'}>
            <button type="button" onClick={() => setSort((s) => ({ k, dir: s.k === k ? (s.dir === 1 ? -1 : 1) : (k === 'symbol' || k === 'category' ? 1 : -1) }))}>
                {label}{sort.k === k ? (sort.dir === 1 ? ' ↑' : ' ↓') : ''}
            </button>
        </th>
    );

    if (!currentUser) {
        return (
            <div className="view"><div className="wrap">
                <div className="page-head"><h1>Watchlist</h1></div>
                <p className="empty"><b>Sign in to keep a watchlist</b>Track prices live, add notes and categories, and set alerts. <Link className="link" to="/?auth=signup">Create a free account</Link></p>
            </div></div>
        );
    }

    return (
        <div className="view">
            <div className="wrap">
                <div className="page-head rise">
                    <div><h1>Watchlist</h1><div className="sub">{items.length} STOCK{items.length === 1 ? '' : 'S'} · LIVE PRICES</div></div>
                    <form className="r" onSubmit={submit}>
                        <label className="f" style={{ width: 170 }}>Add a symbol<input className="input" value={sym} onChange={(e) => setSym(e.target.value.toUpperCase())} placeholder="MSFT" autoComplete="off" /></label>
                        <label className="f" style={{ width: 150 }}>Category<input className="input" list="wl-cats-add" value={newCat} onChange={(e) => setNewCat(e.target.value)} placeholder={cat !== 'All' ? cat : 'General'} /></label>
                        <datalist id="wl-cats-add">{categories.map((c) => <option key={c} value={c} />)}</datalist>
                        <button className="btn go" disabled={busy || !sym.trim()}>{busy ? <span className="spin" /> : 'Add'}</button>
                    </form>
                </div>

                <div className="strip rise" style={{ animationDelay: '60ms' }}>
                    <div><small>Best today</small><b>{stats.best ? <>{stats.best.symbol} <span className={`num ${itemChange(stats.best)! >= 0 ? 'up' : 'down'}`} style={{ fontSize: 16 }}>{pct(itemChange(stats.best))}</span></> : '—'}</b></div>
                    <div><small>Worst today</small><b>{stats.worst ? <>{stats.worst.symbol} <span className={`num ${itemChange(stats.worst)! >= 0 ? 'up' : 'down'}`} style={{ fontSize: 16 }}>{pct(itemChange(stats.worst))}</span></> : '—'}</b></div>
                    <div><small>Average since added</small><b className={`num ${(stats.avg ?? 0) >= 0 ? 'up' : 'down'}`}>{pct(stats.avg)}</b></div>
                    <div><small>Biggest category</small><b>{stats.top ? `${stats.top[0]} · ${stats.top[1]}` : '—'}</b></div>
                </div>

                <div className="wbar mt32">
                    <Seg big label="Category" value={cat} onChange={setCat}
                        options={[{ value: 'All', label: <>All<sup>{items.length}</sup></> }, ...categories.map((c) => ({ value: c, label: <>{c}<sup>{counts[c] || 0}</sup></> }))]} />
                    <div className="r">
                        <Seg label="View" value={view} onChange={setView} options={[{ value: 'table', label: 'Ledger' }, { value: 'corr', label: 'Correlation' }]} />
                        {view === 'table' && (edit
                            ? <><button className="btn sm go" onClick={saveEdits} disabled={busy}>Save</button><button className="link" onClick={() => { setEdit(false); setDrafts({}); }}>Cancel</button></>
                            : <button className="link" onClick={() => setEdit(true)} disabled={!items.length}>Edit categories</button>)}
                        {items.length > 0 && <button className="link" onClick={() => setConfirmClear(true)}>Clear list</button>}
                    </div>
                </div>

                {view === 'corr' ? <Correlation symbols={rows.map((r) => r.symbol)} /> : !loaded ? (
                    <div>{Array.from({ length: 6 }, (_, i) => <div key={i} className="skel" style={{ height: 28, margin: '18px 0' }} />)}</div>
                ) : items.length === 0 ? (
                    <p className="empty"><b>Your watchlist is empty</b>Add a symbol above, or search any stock with ⌘K and press “Add to watchlist”.</p>
                ) : (
                    <div className="scroll">
                        <table className="click">
                            <thead><tr>
                                {th('symbol', 'Name')}
                                <th className="hide-s">Today</th>
                                {th('price', 'Price', true)}
                                {prefs.showPercentChange && th('day', 'Day', true)}
                                {th('since', 'Since added', true)}
                                {th('category', 'Category', false, 'hide-s')}
                                <th className="hide-s">Note</th>
                                <th><span className="sr">Remove</span></th>
                            </tr></thead>
                            <tbody>
                                {rows.map((s, i) => (
                                    <Row key={s.symbol} s={s} i={i} edit={edit} draft={drafts[s.symbol]} categories={categories}
                                        setDraft={(v) => setDrafts((d) => ({ ...d, [s.symbol]: v }))}
                                        onRemove={() => remove(s.symbol)} hasAlert={alertSyms.has(s.symbol)} sparks={prefs.showSparklines} showDay={prefs.showPercentChange} />
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>

            {confirmClear && (
                <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget) setConfirmClear(false); }}>
                    <div className="sheet stop" role="alertdialog" aria-label="Clear watchlist" style={{ maxWidth: 460 }}>
                        <div className="hd"><h2>Clear your watchlist?</h2></div>
                        <div className="bd">
                            <p className="muted">This removes all {items.length} stocks, with their notes and categories. It can’t be undone.</p>
                            <div className="row mt24"><button className="btn danger" onClick={clearAll} disabled={busy}>{busy ? <span className="spin" /> : 'Clear everything'}</button><button className="link" onClick={() => setConfirmClear(false)}>Keep it</button></div>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
