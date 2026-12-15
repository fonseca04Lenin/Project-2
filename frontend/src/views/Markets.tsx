// Markets: news, screeners, earnings calendar, sector performance and the
// company headquarters map, each on its own tab (and URL).

import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { cached } from '../lib/cache';
import { useWatchlist } from '../lib/watchlist';
import { compact, fmt, pct, timeAgo, usd } from '../lib/format';
import { Seg } from '../components/ui/Seg';
import { Icon } from '../components/ui/Icon';
import { Skeleton } from './Overview';
import type { MarketTab } from '../components/Dashboard';
import type { ScreenerRow } from '../types/models';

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
            <p className="muted mt16">Today’s move for each sector, measured by its SPDR sector ETF. Select one to open the ETF.</p>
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

/* ---------------- Map ---------------- */
interface Co { symbol: string; name: string; city: string; sector: string; industry: string; marketCap: number; website: string; lat: number; lng: number; }
const SECTOR_COLORS = ['#2bd46d', '#ffc93c', '#6fa8ff', '#ff5b3a', '#f3f2eb', '#22c463', '#c9b8ff', '#ff9e7a', '#9fe8c0', '#a8b0a6', '#ffe08a'];

function MapTab() {
    const navigate = useNavigate();
    const [cos, setCos] = useState<Co[] | null>(null);
    const [filter, setFilter] = useState('');
    const [hover, setHover] = useState<Co | null>(null);
    useEffect(() => { cached('locations', 60 * 60_000, () => api.map.locations()).then((d) => setCos(d.companies || [])).catch(() => setCos([])); }, []);
    const list = useMemo(() => {
        const f = filter.toLowerCase();
        return (cos || []).filter((c) => !f || `${c.name} ${c.symbol} ${c.sector} ${c.city}`.toLowerCase().includes(f));
    }, [cos, filter]);
    const sectors = useMemo(() => Array.from(new Set((cos || []).map((c) => c.sector || 'Other'))).sort(), [cos]);
    const color = (s: string) => SECTOR_COLORS[sectors.indexOf(s || 'Other') % SECTOR_COLORS.length];

    if (cos === null) return <Skeleton rows={8} />;
    // Continental US frame; anything outside is clamped to the edges.
    const W = 960, H = 520, lon0 = -125, lon1 = -66, lat0 = 24, lat1 = 50;
    const X = (lng: number) => Math.max(8, Math.min(W - 8, ((lng - lon0) / (lon1 - lon0)) * W));
    const Y = (lat: number) => Math.max(8, Math.min(H - 8, ((lat1 - lat) / (lat1 - lat0)) * H));
    const maxCap = Math.max(...list.map((c) => c.marketCap || 0)) || 1;
    return (
        <div>
            <div className="row mt16">
                <input className="input" style={{ maxWidth: 360 }} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by name, symbol, sector or city" aria-label="Filter companies" />
                <span className="faint m xs">{list.length} companies · dot size is market cap</span>
            </div>
            <div className="chartbox mt16" style={{ background: 'var(--bg2)', height: 'auto' }}>
                <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto', display: 'block' }} role="img" aria-label="Company headquarters across the United States">
                    {[30, 35, 40, 45].map((lat) => <line key={lat} x1={0} x2={W} y1={Y(lat)} y2={Y(lat)} stroke="var(--line)" strokeDasharray="2 6" />)}
                    {[-120, -110, -100, -90, -80, -70].map((lng) => <line key={lng} y1={0} y2={H} x1={X(lng)} x2={X(lng)} stroke="var(--line)" strokeDasharray="2 6" />)}
                    {list.filter((c) => Number.isFinite(c.lat) && Number.isFinite(c.lng)).map((c, i) => {
                        const r = 4 + Math.sqrt((c.marketCap || 0) / maxCap) * 18;
                        return (
                            <rect key={c.symbol} x={X(c.lng) - r / 2} y={Y(c.lat) - r / 2} width={r} height={r} fill={color(c.sector)} opacity={hover && hover.symbol !== c.symbol ? .35 : .9}
                                style={{ cursor: 'pointer', animation: `rise .4s ${Math.min(i, 60) * 8}ms both` }}
                                onMouseEnter={() => setHover(c)} onMouseLeave={() => setHover(null)} onClick={() => navigate(`/stock/${c.symbol}`)}>
                                <title>{`${c.symbol} · ${c.name} · ${c.city}`}</title>
                            </rect>
                        );
                    })}
                </svg>
                {hover && (
                    <div style={{ position: 'absolute', left: 16, bottom: 16, background: 'var(--bg)', border: '1.5px solid var(--ink)', padding: '10px 14px', boxShadow: '5px 5px 0 var(--go)' }}>
                        <b className="sym">{hover.symbol}</b> <span className="muted small">{hover.name}</span><br />
                        <span className="faint m xs">{hover.city} · {hover.sector} · {compact(hover.marketCap, '$')}</span>
                    </div>
                )}
            </div>
            <div className="row mt16" style={{ gap: 14 }}>
                {sectors.map((s) => <button key={s} className="row m xs" style={{ gap: 6 }} onClick={() => setFilter(s === filter ? '' : s)}><span style={{ width: 10, height: 10, background: color(s), display: 'inline-block' }} />{s}</button>)}
            </div>
            <div className="scroll mt24">
                <table className="click">
                    <thead><tr><th>Company</th><th>City</th><th className="hide-s">Sector</th><th className="n">Market cap</th></tr></thead>
                    <tbody>
                        {list.slice(0, 80).map((c) => (
                            <tr key={c.symbol} onClick={() => navigate(`/stock/${c.symbol}`)} onMouseEnter={() => setHover(c)} onMouseLeave={() => setHover(null)}>
                                <td><div className="cell2"><span className="sym">{c.symbol}</span><small>{c.name}</small></div></td>
                                <td className="small">{c.city}</td>
                                <td className="hide-s small muted">{c.sector}</td>
                                <td className="n num">{compact(c.marketCap, '$')}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
}

const TABS: { value: MarketTab; label: string }[] = [
    { value: 'news', label: 'News' },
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
                <div className="page-head rise"><div><h1>Markets</h1><div className="sub">NEWS · SCREENERS · EARNINGS · SECTORS · MAP</div></div></div>
                <div className="tabsline"><Seg big label="Markets sections" value={tab} onChange={(v) => navigate(`/app/${v}`)} options={TABS} /></div>
                <div className="rise" key={tab}>
                    {tab === 'news' && <NewsTab />}
                    {tab === 'screener' && <ScreenerTab />}
                    {tab === 'intelligence' && <CalendarTab />}
                    {tab === 'sectors' && <SectorsTab />}
                    {tab === 'map' && <MapTab />}
                </div>
            </div>
        </div>
    );
}
