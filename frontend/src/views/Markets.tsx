// Markets: news, screeners, earnings calendar, sector performance and the
// company headquarters map, each on its own tab (and URL).

import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { cached } from '../lib/cache';
import { useWatchlist } from '../lib/watchlist';
import { compact, fmt, pct, timeAgo, usd } from '../lib/format';
import { Seg } from '../components/ui/Seg';
import { Icon } from '../components/ui/Icon';
import { Prose } from '../components/ui/Prose';
import { Skeleton } from './Overview';
import type { MarketTab } from '../components/Dashboard';
import type { ScreenerRow } from '../types/models';

const CompanyMap = lazy(() => import('./CompanyMap'));

/* ---------------- News ---------------- */
const PAGE = 12;
function NewsTab() {
    const [rows, setRows] = useState<any[] | null>(null);
    const [q, setQ] = useState('');
    const [active, setActive] = useState('');
    const [more, setMore] = useState(true);
    const [busy, setBusy] = useState(false);
    const page = useRef(1);
    const sentinel = useRef<HTMLDivElement>(null);

    const load = async (p: number, query: string) => {
        setBusy(true);
        try {
            const r = await api.news.market({ limit: PAGE, page: p, q: query || undefined });
            const a = (r.articles as any[]) || [];
            setRows((prev) => (p === 1 ? a : [...(prev || []), ...a]));
            setMore(a.length >= PAGE);
            page.current = p;
        } catch { if (p === 1) setRows([]); setMore(false); }
        setBusy(false);
    };
    useEffect(() => { load(1, ''); }, []);

    // endless scroll
    useEffect(() => {
        const el = sentinel.current;
        if (!el) return;
        const io = new IntersectionObserver((e) => { if (e[0].isIntersecting && more && !busy && rows?.length) load(page.current + 1, active); }, { rootMargin: '400px' });
        io.observe(el);
        return () => io.disconnect();
    });

    const img = (a: any) => (a.image_url && a.image_url !== 'null' ? a.image_url : a.urlToImage || a.image || null);
    const lead = rows?.[0];
    return (
        <div>
            <form className="row mt16" onSubmit={(e) => { e.preventDefault(); setActive(q.trim()); setRows(null); load(1, q.trim()); }}>
                <input className="input" style={{ maxWidth: 360 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the news, e.g. Fed, NVIDIA, oil" aria-label="Search news" />
                <button className="btn sm">{q.trim() ? 'Search' : 'Refresh'}</button>
                {active && <button type="button" className="link" onClick={() => { setQ(''); setActive(''); setRows(null); load(1, ''); }}>Clear “{active}”</button>}
            </form>
            {rows === null ? <Skeleton rows={6} /> : rows.length === 0 ? <p className="empty">No articles found.</p> : (
                <>
                    {lead && (
                        <a className="lead rise" href={lead.url || lead.link} target="_blank" rel="noopener noreferrer">
                            <div>
                                <span className="m xs ai">{(lead.source || 'Market news').toUpperCase()}</span>
                                <h2>{lead.title}</h2>
                                {(lead.description || lead.summary) && <p className="muted" style={{ fontSize: 16 }}>{lead.description || lead.summary}</p>}
                                <p className="faint m xs mt8">{timeAgo(lead.published_at || lead.publishedAt)}</p>
                            </div>
                            {img(lead) ? <img src={img(lead)} alt="" onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }} /> : <span />}
                        </a>
                    )}
                    {rows.slice(1).map((a, i) => (
                        <a key={i} className="nrow" href={a.url || a.link} target="_blank" rel="noopener noreferrer">
                            <small>{timeAgo(a.published_at || a.publishedAt)}<br />{a.source}</small>
                            <span><span className="t">{a.title}</span>{(a.description || a.summary) && <p>{String(a.description || a.summary).slice(0, 220)}</p>}</span>
                            {img(a) ? <img src={img(a)} alt="" loading="lazy" onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }} /> : <span />}
                        </a>
                    ))}
                    <div ref={sentinel} />
                    <div className="mt24">{busy ? <span className="spin" /> : more ? <button className="btn sm" onClick={() => load(page.current + 1, active)}>Load more</button> : <span className="faint m xs">That’s everything for now.</span>}</div>
                </>
            )}
        </div>
    );
}

/* ---------------- Screener ---------------- */
const SCREENS = {
    'daily-price-jumps': { label: 'Price jumps', metric: 'change_pct', metricLabel: 'Day change' },
    'daily-price-dips': { label: 'Price dips', metric: 'change_pct', metricLabel: 'Day change' },
    'upcoming-earnings': { label: 'Upcoming earnings', metric: 'earnings_date', metricLabel: 'Earnings date' },
    'analyst-picks': { label: 'Analyst picks', metric: 'buy_score', metricLabel: 'Buy score' },
    'highest-implied-volatility': { label: 'Implied volatility', metric: 'implied_volatility', metricLabel: 'Est. IV' },
} as const;
type ScreenKey = keyof typeof SCREENS;

function ScreenerTab() {
    const navigate = useNavigate();
    const wl = useWatchlist();
    const [type, setType] = useState<ScreenKey>('daily-price-jumps');
    const [rows, setRows] = useState<ScreenerRow[] | null>(null);
    const [err, setErr] = useState('');
    useEffect(() => {
        setRows(null); setErr('');
        cached(`screen:${type}`, 5 * 60_000, () => api.market.screener(type)).then((d) => setRows(d.results || [])).catch(() => setErr('Could not load this screen. Try again shortly.'));
    }, [type]);
    const meta = SCREENS[type];
    const metric = (r: ScreenerRow) => {
        const v: any = (r as any)[meta.metric];
        if (v == null) return '—';
        if (meta.metric === 'change_pct') { const n = +v; return <span className={`blk ${n >= 0 ? 'up' : 'down'}`}>{pct(n)}</span>; }
        if (meta.metric === 'buy_score') return `${Math.round(+v * 100)}%`;
        if (meta.metric === 'implied_volatility') return `${v}%`;
        return String(v);
    };
    return (
        <div>
            <div className="row mt16" style={{ gap: 6 }}>
                {(Object.keys(SCREENS) as ScreenKey[]).map((k) => <button key={k} className={`tag ${k === type ? 'on' : ''}`} onClick={() => setType(k)}>{SCREENS[k].label}</button>)}
            </div>
            {err ? <p className="err mt16">{err}</p> : rows === null ? <Skeleton rows={8} /> : rows.length === 0 ? <p className="empty">Nothing matches this screen right now.</p> : (
                <div className="scroll mt16">
                    <table className="click">
                        <thead><tr><th>#</th><th>Name</th>{type !== 'upcoming-earnings' && <th className="n">Price</th>}<th className="n">{meta.metricLabel}</th>{type !== 'upcoming-earnings' && <th className="n hide-s">Volume</th>}<th><span className="sr">Watch</span></th></tr></thead>
                        <tbody>
                            {rows.map((r, i) => (
                                <tr key={`${r.symbol}-${i}`} className="in" style={{ animationDelay: `${Math.min(i, 15) * 25}ms` }} onClick={() => navigate(`/stock/${r.symbol}`)}>
                                    <td className="m faint">{i + 1}</td>
                                    <td><div className="cell2"><span className="sym">{r.symbol}</span><small>{r.name && r.name !== r.symbol ? r.name : ''}</small></div></td>
                                    {type !== 'upcoming-earnings' && <td className="n num">{usd(r.price != null ? +r.price : null)}</td>}
                                    <td className="n num">{metric(r)}</td>
                                    {type !== 'upcoming-earnings' && <td className="n num hide-s">{compact(r.volume)}</td>}
                                    <td onClick={(e) => e.stopPropagation()}>
                                        {wl.has(r.symbol) ? <span className="faint m xs">WATCHING</span> : <button className="btn xs" onClick={() => wl.add(r.symbol)}><Icon name="plus" size={12} /> Watch</button>}
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    );
}

/* ---------------- Earnings calendar ---------------- */
function CalendarTab() {
    const navigate = useNavigate();
    const { items } = useWatchlist();
    const [rows, setRows] = useState<any[] | null>(null);
    const [mineOnly, setMineOnly] = useState(false);
    useEffect(() => { cached('earnings', 600_000, () => api.market.earnings()).then((r) => setRows(Array.isArray(r) ? r : [])).catch(() => setRows([])); }, []);
    const mine = new Set(items.map((i) => i.symbol));
    const groups = useMemo(() => {
        const g = new Map<string, any[]>();
        (rows || []).filter((r) => !mineOnly || mine.has(r.symbol)).forEach((r) => { const k = r.earnings_date || '—'; g.set(k, [...(g.get(k) || []), r]); });
        return Array.from(g.entries()).sort((a, b) => a[0].localeCompare(b[0]));
    }, [rows, mineOnly]); // eslint-disable-line react-hooks/exhaustive-deps
    return (
        <div>
            <div className="row mt16"><button className={`tag ${!mineOnly ? 'on' : ''}`} onClick={() => setMineOnly(false)}>Everything</button><button className={`tag ${mineOnly ? 'on' : ''}`} onClick={() => setMineOnly(true)}>My watchlist</button></div>
            {rows === null ? <Skeleton rows={8} /> : !groups.length ? <p className="empty">No upcoming earnings{mineOnly ? ' for your watchlist' : ''}.</p> : groups.map(([date, list]) => {
                const d = new Date(`${date}T12:00:00`);
                return (
                    <div key={date}>
                        <div className="sh"><h2>{isNaN(d.getTime()) ? date : d.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })}</h2><span className="r faint m xs">{list.length} report{list.length > 1 ? 's' : ''}</span></div>
                        <div className="scroll">
                            <table className="click">
                                <thead><tr><th>Company</th><th>When</th><th className="n">EPS estimate</th><th className="n hide-s">Actual</th><th className="n hide-s">Quarter</th></tr></thead>
                                <tbody>
                                    {list.map((e: any, i: number) => (
                                        <tr key={i} onClick={() => navigate(`/stock/${e.symbol}`)}>
                                            <td><div className="cell2"><span className="sym">{e.symbol}</span>{mine.has(e.symbol) && <span className="ai m xs"> ◆ ON YOUR LIST</span>}<small>{e.company_name !== e.symbol ? e.company_name : ''}</small></div></td>
                                            <td className="m small">{e.hour === 'amc' ? 'After close' : e.hour === 'bmo' ? 'Before open' : e.hour || '—'}</td>
                                            <td className="n num">{e.estimate != null ? `$${fmt(+e.estimate)}` : '—'}</td>
                                            <td className="n num hide-s">{e.actual != null ? `$${fmt(+e.actual)}` : '—'}</td>
                                            <td className="n num hide-s">{e.quarter ? `Q${e.quarter} ${e.year || ''}` : '—'}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    </div>
                );
            })}
        </div>
    );
}

/* ---------------- Sectors ---------------- */
function SectorsTab() {
    const navigate = useNavigate();
    const [rows, setRows] = useState<any[] | null>(null);
    const [shown, setShown] = useState(false);
    useEffect(() => { cached('analysis', 300_000, () => api.market.analysis()).then((r) => setRows(r.data?.sectorPerformance || [])).catch(() => setRows([])); }, []);
    useEffect(() => { if (rows) { const t = setTimeout(() => setShown(true), 50); return () => clearTimeout(t); } }, [rows]);
    if (rows === null) return <Skeleton rows={8} />;
    if (!rows.length) return <p className="empty">Sector data is unavailable right now.</p>;
    const sorted = [...rows].sort((a, b) => b.change - a.change);
    const max = Math.max(...sorted.map((r) => Math.abs(r.change))) || 1;
    return (
        <div>
            <p className="muted mt16">How each sector moved over the last five trading days, measured by its SPDR sector ETF. Select one to open the ETF.</p>
            <div className="bars mt16" style={{ gap: 12 }}>
                {sorted.map((r) => (
                    <button key={r.name} className="bar" style={{ textAlign: 'left' }} onClick={() => r.symbol && navigate(`/stock/${r.symbol}`)}>
                        <span><b>{r.name}</b> <span className="faint m xs">{r.symbol}</span></span>
                        <span className="tr" style={{ height: 22 }}><i style={{ width: shown ? `${(Math.abs(r.change) / max) * 100}%` : '0%', background: r.change >= 0 ? 'var(--go)' : 'var(--stop)' }} /></span>
                        <span className={`v ${r.change >= 0 ? 'up' : 'down'}`}>{pct(r.change)}</span>
                    </button>
                ))}
            </div>
            <p className="mt24"><Link className="link" to="/app/research?tool=rotation">See Sage’s sector rotation analysis</Link></p>
        </div>
    );
}

/* ---------------- What's hot ---------------- */
function HotTab() {
    const navigate = useNavigate();
    const [d, setD] = useState<any>(null);
    const [err, setErr] = useState(false);
    const [busy, setBusy] = useState(false);
    const load = (fresh = false) => {
        setBusy(true); setErr(false);
        (fresh ? api.market.analysis() : cached('analysis', 300_000, () => api.market.analysis()))
            .then(setD).catch(() => setErr(true)).finally(() => setBusy(false));
    };
    useEffect(() => { load(); }, []);
    if (err && !d) return <p className="empty">The market read is unavailable right now. <button className="link" onClick={() => load(true)}>Try again</button></p>;
    if (!d) return <Skeleton rows={7} />;
    const movers: any[] = d.data?.topMovers || [];
    const symbols = new Set<string>(movers.map((m) => m.symbol));
    return (
        <div className="two">
            <div>
                <div className="sh"><h2>This week’s market</h2><span className="sage">Sage</span><div className="r"><button className="link" onClick={() => load(true)} disabled={busy}>{busy ? 'Refreshing…' : 'Refresh'}</button></div></div>
                <div className="brief">{d.analysis ? <Prose text={String(d.analysis).replace(/\bundefined\b/gi, '')} symbols={symbols} /> : <p className="muted">The market read is unavailable right now.</p>}</div>
            </div>
            <div>
                <div className="sh"><h2>Biggest moves</h2><span className="r faint m xs">Last 5 days</span></div>
                {!movers.length && <p className="empty">Movers are unavailable right now.</p>}
                {movers.map((m) => (
                    <button key={m.symbol} className="mover" onClick={() => navigate(`/stock/${m.symbol}`)}>
                        <span><span className="sym">{m.symbol}</span> <span className="faint small">{m.sector}</span></span>
                        <span className={`blk ${m.change >= 0 ? 'up' : 'down'}`}>{pct(m.change)}</span>
                        {m.ai_reason && <span className="why muted small">{m.ai_reason}</span>}
                    </button>
                ))}
                <p className="mt16"><Link className="link" to="/app/sectors">Sector performance</Link></p>
            </div>
        </div>
    );
}

const TABS: { value: MarketTab; label: string }[] = [
    { value: 'news', label: 'News' },
    { value: 'hot', label: 'What’s hot' },
    { value: 'screener', label: 'Screener' },
    { value: 'intelligence', label: 'Earnings' },
    { value: 'sectors', label: 'Sectors' },
    { value: 'map', label: 'Map' },
];

export default function Markets({ tab }: { tab: MarketTab }) {
    const navigate = useNavigate();
    return (
        <div className="view">
            <div className="wrap">
                <div className="page-head rise"><div><h1>Markets</h1><div className="sub">NEWS · WHAT’S HOT · SCREENERS · EARNINGS · SECTORS · MAP</div></div></div>
                <div className="tabsline"><Seg big label="Markets sections" value={tab} onChange={(v) => navigate(`/app/${v}`)} options={TABS} /></div>
                <div className="rise" key={tab}>
                    {tab === 'news' && <NewsTab />}
                    {tab === 'hot' && <HotTab />}
                    {tab === 'screener' && <ScreenerTab />}
                    {tab === 'intelligence' && <CalendarTab />}
                    {tab === 'sectors' && <SectorsTab />}
                    {tab === 'map' && <Suspense fallback={<Skeleton rows={8} />}><CompanyMap /></Suspense>}
                </div>
            </div>
        </div>
    );
}
