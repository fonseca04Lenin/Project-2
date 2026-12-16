// Home: full-width market band (index picker, big rolling price, scrubbable
// chart that turns the band green or vermilion), then the AI morning read,
// research tools, watchlist, movers, earnings and news.

import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { cached } from '../lib/cache';
import { useAuth } from '../lib/auth';
import { useWatchlist } from '../lib/watchlist';
import { useSubscription } from '../lib/subscription';
import { useIndices } from '../lib/indices';
import { usePrefs } from '../lib/prefs';
import { useMoney } from '../lib/money';
import { events, EVT } from '../lib/events';
import { arrow, fmt, itemChange, itemPrice, pct, timeAgo } from '../lib/format';
import { PriceChart, Bar, Range, RANGE_LABEL, hoverLabel } from '../components/chart/PriceChart';
import { Ticker } from '../components/ui/Ticker';
import { Spark } from '../components/ui/Spark';
import { Seg, Ranges } from '../components/ui/Seg';
import { Prose } from '../components/ui/Prose';
import type { Mover, NewsArticle } from '../types/models';

export const AI_TOOLS = [
    { tab: 'brief', label: 'Morning brief', desc: 'Your watchlist, summarised daily' },
    { tab: 'thesis', label: 'Thesis builder', desc: 'Bull and bear case for any symbol' },
    { tab: 'health', label: 'Health score', desc: 'A grade for your watchlist' },
    { tab: 'rotation', label: 'Sector rotation', desc: 'Where money is moving' },
    { tab: 'earnings', label: 'Earnings breakdown', desc: 'AI reads the earnings report' },
    { tab: 'portfolio', label: 'Portfolio guidance', desc: 'Exposure and risk' },
];

const HOME_RANGES: Range[] = ['1D', '5D', '1M', '3M', '1Y', '5Y'];

function greeting() {
    const h = new Date().getHours();
    return h < 12 ? 'Good morning.' : h < 18 ? 'Good afternoon.' : 'Good evening.';
}

function Band() {
    const idx = useIndices();
    const { items } = useWatchlist();
    const [sel, setSel] = useState(0);
    const [range, setRange] = useState<Range>('1D');
    const [bars, setBars] = useState<Bar[]>([]);
    const [hover, setHover] = useState<Bar | null>(null);
    const q = idx[sel];

    const base = range === '1D' && q.price != null && q.change != null ? q.price - q.change : bars[0]?.close ?? null;
    const last = range === '1D' && q.price != null ? q.price : bars[bars.length - 1]?.close ?? q.price;
    const shown = hover ? hover.close : last;
    const chg = shown != null && base ? shown - base : null;
    const chgPct = chg != null && base ? (chg / base) * 100 : null;
    const down = (chgPct ?? 0) < 0;

    const wl = useMemo(() => {
        const ch = items.map(itemChange).filter((v): v is number => v != null);
        return ch.length ? ch.reduce((a, b) => a + b, 0) / ch.length : null;
    }, [items]);
    const leader = useMemo(() => [...items].sort((a, b) => (itemChange(b) ?? -99) - (itemChange(a) ?? -99))[0], [items]);

    return (
        <section className={`band ${down ? 'dn' : ''}`} aria-label="Markets">
            <div className="wrap">
                <div className="greet">
                    <h1>{greeting()}</h1>
                    <p>
                        {items.length && wl != null
                            ? <>Your watchlist is <b>{wl >= 0 ? 'up' : 'down'} {fmt(Math.abs(wl))}%</b> today on average{leader ? <>, led by <b>{leader.symbol}</b></> : null}.</>
                            : 'Pick an index below, or search any stock with ⌘K.'}
                    </p>
                </div>
                <div className="idx">
                    {idx.map((x, i) => (
                        <button key={x.symbol} className={i === sel ? 'on' : ''} onClick={() => { setSel(i); setHover(null); }} aria-pressed={i === sel}>
                            <span className="nm">{x.name}</span>
                            <span className="px num">{x.price != null ? <Ticker value={fmt(x.price)} /> : '—'}</span>
                            <span className="nm">{x.pct != null ? `${arrow(x.pct)} ${pct(x.pct)}` : ' '}</span>
                        </button>
                    ))}
                </div>
                <div className="bandgrid">
                    <div>
                        <div className="huge num">{shown != null ? <Ticker value={fmt(shown)} /> : '—'}</div>
                        <div className="chg" style={{ marginTop: 10 }}>
                            {chg != null ? `${arrow(chg)} ${fmt(Math.abs(chg))} (${pct(chgPct)}) ` : ''}
                            <span style={{ opacity: .65 }}>{hover ? hoverLabel(hover, range) : RANGE_LABEL[range]}</span>
                        </div>
                    </div>
                    <PriceChart
                        symbol={q.symbol}
                        range={range}
                        height={240}
                        ink="#07120b"
                        base={base}
                        onBars={(b) => setBars(b)}
                        onHover={(b) => setHover(b)}
                        ariaLabel={`${q.name} chart`}
                    />
                </div>
                <div className="bandfoot">
                    <Ranges options={HOME_RANGES} value={range} onChange={(r) => { setRange(r); setHover(null); }} />
                    <Link to={`/stock/${encodeURIComponent(q.symbol)}`} style={{ color: 'inherit' }}>Open {q.name} →</Link>
                </div>
            </div>
        </section>
    );
}

function MorningRead() {
    const { currentUser } = useAuth();
    const { sub } = useSubscription();
    const { items } = useWatchlist();
    const [text, setText] = useState<string | null>(null);
    const [kind, setKind] = useState<'brief' | 'market' | null>(null);
    const [stamp, setStamp] = useState<string>('');
    const [err, setErr] = useState(false);
    const symbols = useMemo(() => new Set(items.map((i) => i.symbol)), [items]);
    const paid = sub?.tier === 'pro' || sub?.tier === 'elite';

    useEffect(() => {
        let live = true;
        (async () => {
            if (currentUser && paid && items.length) {
                try {
                    const r: any = await api.ai.morningBrief();
                    const b = r.brief || r;
                    if (live && b?.narrative) { setText(b.narrative); setKind('brief'); setStamp(b.date_label || ''); return; }
                } catch { /* fall back to the market read */ }
            }
            try {
                const r = await cached('analysis', 300_000, () => api.market.analysis());
                if (live) { setText(r.analysis || null); setErr(!r.analysis); setKind('market'); setStamp(r.generated_at ? timeAgo(r.generated_at) : ''); }
            } catch { if (live) setErr(true); }
        })();
        return () => { live = false; };
    }, [currentUser, paid, items.length]);

    return (
        <div>
            <div className="sh">
                <h2>{kind === 'brief' ? 'Morning brief' : 'Market read'}</h2>
                <span className="sage">Sage</span>
                <span className="r faint m xs">{stamp}</span>
            </div>
            <div className="brief">
                {text ? <Prose text={text} symbols={symbols} /> : err ? <p className="muted">The market read is unavailable right now.</p> : (
                    <><div className="skel" style={{ height: 18, width: '92%' }} /><div className="skel mt8" style={{ height: 18, width: '80%' }} /><div className="skel mt8" style={{ height: 18, width: '64%' }} /></>
                )}
                <div className="row mt16">
                    <Link className="btn sm" to="/app/research?tool=brief">{paid ? 'Open the full brief' : 'Get the personal brief'}</Link>
                    <Link className="link" to="/app/assistant">Ask a follow-up</Link>
                    <Link className="link" to="/app/hot">What’s hot</Link>
                </div>
            </div>
        </div>
    );
}

function Movers() {
    const navigate = useNavigate();
    const prefs = usePrefs();
    const { money } = useMoney();
    const [movers, setMovers] = useState<Mover[] | null>(null);
    const [tab, setTab] = useState<'up' | 'down'>('up');
    useEffect(() => {
        cached('analysis', 300_000, () => api.market.analysis()).then((r) => {
            const m = (r.data?.topMovers || []) as Mover[];
            setMovers(m);
            if (m.length && !m.some((x) => x.change >= 0)) setTab('down');
        }).catch(() => setMovers([]));
    }, []);
    const list = (movers || []).filter((m) => (tab === 'up' ? m.change >= 0 : m.change < 0)).sort((a, b) => (tab === 'up' ? b.change - a.change : a.change - b.change)).slice(0, 6);
    return (
        <div>
            <div className="sh"><h2>Movers</h2><Link className="faint m xs" to="/app/hot">Last 5 days</Link><div className="r"><Seg value={tab} onChange={setTab} label="Movers" options={[{ value: 'up', label: 'Gainers' }, { value: 'down', label: 'Losers' }]} /></div></div>
            {movers === null ? <Skeleton rows={5} /> : list.length === 0 ? <p className="empty">No {tab === 'up' ? 'gainers' : 'losers'} right now.</p> : list.map((m, i) => (
                <button key={m.symbol} className="lrow rise" style={{ animationDelay: `${i * 40}ms` }} onClick={() => navigate(`/stock/${m.symbol}`)}>
                    <span><span className="sym">{m.symbol}</span><span className="co" title={(m as any).ai_reason || ''}>{(m as any).ai_reason || m.name || m.sector || ''}</span></span>
                    <span>{prefs.showSparklines && <Spark symbol={m.symbol} up={m.change >= 0} />}</span>
                    <span className="pr">{money(m.price)}<small className={m.change >= 0 ? 'up' : 'down'}>{pct(m.change)}</small></span>
                </button>
            ))}
        </div>
    );
}

function Earnings() {
    const { items } = useWatchlist();
    const [rows, setRows] = useState<any[] | null>(null);
    useEffect(() => { cached('earnings', 600_000, () => api.market.earnings()).then((r) => setRows(Array.isArray(r) ? r : [])).catch(() => setRows([])); }, []);
    const mine = new Set(items.map((i) => i.symbol));
    const today = new Date().toISOString().slice(0, 10);
    const list = (rows || []).filter((r) => !r.earnings_date || r.earnings_date >= today).sort((a, b) => (mine.has(b.symbol) ? 1 : 0) - (mine.has(a.symbol) ? 1 : 0) || String(a.earnings_date).localeCompare(String(b.earnings_date))).slice(0, 6);
    return (
        <div>
            <div className="sh"><h2>Earnings</h2><Link className="r link" to="/app/intelligence">Calendar</Link></div>
            {rows === null ? <Skeleton rows={5} /> : list.length === 0 ? <p className="empty">No upcoming earnings.</p> : list.map((e, i) => {
                const d = new Date(`${e.earnings_date}T12:00:00`);
                return (
                    <button key={`${e.symbol}-${i}`} className="earn" onClick={() => events.emit(EVT.STOCK_DETAILS_OPEN, { symbol: e.symbol })}>
                        <span className="cal" style={{ fontSize: 24 }}>{isNaN(d.getTime()) ? '—' : d.getDate()}<small>{isNaN(d.getTime()) ? '' : d.toLocaleDateString('en-US', { month: 'short', weekday: 'short' }).toUpperCase()}</small></span>
                        <span><span className="sym">{e.symbol}</span> <span className="muted small">{e.company_name !== e.symbol ? e.company_name : ''}{mine.has(e.symbol) ? ' · on your list' : ''}</span></span>
                        <span className="faint m xs">{e.hour === 'amc' ? 'After close' : e.hour === 'bmo' ? 'Before open' : e.estimate != null ? `Est. $${e.estimate}` : ''}</span>
                    </button>
                );
            })}
        </div>
    );
}

function HomeWatchlist() {
    const { items, loaded } = useWatchlist();
    const { currentUser } = useAuth();
    const prefs = usePrefs();
    const { money } = useMoney();
    const navigate = useNavigate();
    return (
        <div>
            <div className="sh"><h2>Watchlist</h2><Link className="r link" to="/app/watchlist">{items.length ? `All ${items.length}` : 'Open'}</Link></div>
            {!loaded ? <Skeleton rows={5} /> : !currentUser ? (
                <p className="empty"><b>Keep a watchlist</b><Link className="link" to="/?auth=signup">Create a free account</Link> to track stocks with live prices.</p>
            ) : items.length === 0 ? (
                <p className="empty"><b>Nothing here yet</b>Search any stock with ⌘K and add it.</p>
            ) : items.slice(0, 6).map((s) => {
                const c = itemChange(s);
                const p = itemPrice(s);
                return (
                    <button key={s.symbol} className="lrow" onClick={() => navigate(`/stock/${s.symbol}`, { state: { isFromWatchlist: true } })}>
                        <span><span className="sym">{s.symbol}</span><span className="co">{s.company_name || s.name}</span></span>
                        <span>{prefs.showSparklines && <Spark symbol={s.symbol} />}</span>
                        <span className="pr">{p != null ? <Ticker value={money(p)} /> : '—'}{prefs.showPercentChange && <small className={(c ?? 0) >= 0 ? 'up' : 'down'}>{pct(c)}</small>}</span>
                    </button>
                );
            })}
        </div>
    );
}

function News() {
    const [rows, setRows] = useState<NewsArticle[] | null>(null);
    useEffect(() => { api.news.market({ limit: 6 }).then((r) => setRows((r.articles as any[]) || [])).catch(() => setRows([])); }, []);
    const half = Math.ceil((rows?.length || 0) / 2);
    const row = (a: any, i: number) => (
        <a key={i} className="nrow" href={a.url || a.link} target="_blank" rel="noopener noreferrer">
            <small>{timeAgo(a.published_at || a.publishedAt || a.datetime)}<br />{a.source}</small>
            <span className="t">{a.title || a.headline}</span>
            <span />
        </a>
    );
    return (
        <>
            <div className="sh mt16"><h2>Market news</h2><Link className="r link" to="/app/news">More</Link></div>
            {rows === null ? <Skeleton rows={4} /> : rows.length === 0 ? <p className="empty">No news right now.</p> : (
                <div className="halves"><div>{rows.slice(0, half).map(row)}</div><div>{rows.slice(half).map(row)}</div></div>
            )}
        </>
    );
}

export function Skeleton({ rows = 4 }: { rows?: number }) {
    return <div>{Array.from({ length: rows }, (_, i) => <div key={i} className="skel" style={{ height: 20, margin: '16px 0', width: `${90 - (i % 3) * 12}%` }} />)}</div>;
}

export default function Overview() {
    return (
        <div className="view">
            <Band />
            <div className="wrap">
                <div className="two">
                    <MorningRead />
                    <div>
                        <div className="sh"><h2>Research tools</h2><span className="r faint m xs">AI suite</span></div>
                        {AI_TOOLS.map((t, i) => (
                            <Link key={t.tab} className="tool" to={`/app/research?tool=${t.tab}`} style={{ textDecoration: 'none' }}>
                                <span className="n">0{i + 1}</span>
                                <span><b>{t.label}</b><span className="d">{t.desc}</span></span>
                                <span className="arr">→</span>
                            </Link>
                        ))}
                    </div>
                </div>
                <div className="three">
                    <HomeWatchlist />
                    <Movers />
                    <Earnings />
                </div>
                <News />
            </div>
        </div>
    );
}
