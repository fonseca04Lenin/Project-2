// Stock page: big price with scrub-to-read chart, Sage insight, analyst
// ratings, key stats, company profile, insider trades, news, StockTwits,
// YouTube and the company network; side column for the watchlist position,
// price alerts and notes.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { api } from '../lib/api';
import { cached } from '../lib/cache';
import { useAuth } from '../lib/auth';
import { useWatchlist } from '../lib/watchlist';
import { useAlerts, isTriggered } from '../lib/alerts';
import { usePrefs } from '../lib/prefs';
import { useMoney } from '../lib/money';
import { events, EVT } from '../lib/events';
import { notify } from '../lib/notifications';
import { trackStockView, untrackStockView } from '../lib/socket';
import { arrow, cleanCEO, compact, dash, fmt, itemPrice, num, pct, shortDate, timeAgo, usd } from '../lib/format';
import { PriceChart, Bar, Range, RANGES, RANGE_LABEL, hoverLabel, Indicators } from '../components/chart/PriceChart';
import { Ticker } from '../components/ui/Ticker';
import { Seg, Ranges } from '../components/ui/Seg';
import { Prose } from '../components/ui/Prose';
import { Icon } from '../components/ui/Icon';
import { CEODialog } from '../components/modals/CEODialog';
import { NetworkGraph } from './CompanyNetworkPage';

type Tab = 'ov' | 'news' | 'social' | 'videos' | 'network';
type Period = '7d' | '1mo' | '6mo' | '1y';

interface Stock {
    symbol?: string; name?: string; price?: number; priceChange?: number; priceChangePercent?: number; percentageChange?: number;
    marketCap?: number | string; peRatio?: number | string; dividendYield?: number | string; high52Week?: number; low52Week?: number;
    volume?: number; description?: string; ceo?: string; headquarters?: string; website?: string; sector?: string; industry?: string;
}

/* ---------------- Sage insight ---------------- */
function Insight({ symbol }: { symbol: string }) {
    const { currentUser, authReady } = useAuth();
    const [period, setPeriod] = useState<Period>('1mo');
    const [data, setData] = useState<any>(null);
    const [state, setState] = useState<'loading' | 'ok' | 'locked' | 'signin' | 'error'>('loading');
    useEffect(() => {
        if (!authReady) return;
        let live = true;
        setState('loading');
        api.chat.stockInsight(symbol, period)
            .then((d) => { if (live) { setData(d); setState('ok'); } })
            .catch((e) => { if (live) setState(e?.status === 403 ? 'locked' : e?.status === 401 ? 'signin' : 'error'); });
        return () => { live = false; };
    }, [symbol, period, authReady, currentUser]);

    const text: string = data?.ai_insight || '';
    const first = text.split(/(?<=[.!?])\s+/)[0] || '';
    const rest = text.slice(first.length).trim();
    return (
        <div className="insight">
            <div className="row"><span className="sage">Sage insight</span>
                <div style={{ marginLeft: 'auto' }}>
                    <Seg label="Insight period" value={period} onChange={setPeriod} options={[{ value: '7d', label: '7D' }, { value: '1mo', label: '1M' }, { value: '6mo', label: '6M' }, { value: '1y', label: '1Y' }]} />
                </div>
            </div>
            {state === 'loading' && <><div className="skel mt16" style={{ height: 26, width: '80%' }} /><div className="skel mt8" style={{ height: 16, width: '95%' }} /><div className="skel mt8" style={{ height: 16, width: '70%' }} /></>}
            {state === 'locked' && (
                <div className="lock mt16"><b>AI insight is part of Pro and Elite.</b><p>Get a plain-language read of how {symbol} has moved and why, for any period.</p>
                    <button className="btn sm go" onClick={() => events.emit(EVT.UPGRADE_SHOW, { reason: 'Unlock AI insight on every stock page.' })}>See plans</button></div>
            )}
            {state === 'error' && <p className="muted mt16">The insight isn’t available right now.</p>}
            {state === 'signin' && <div className="lock mt16"><b>Sign in for Sage’s read on {symbol}.</b><p>AI insight is part of Pro and Elite, with a 7-day free trial.</p><Link className="btn sm go" to="/?auth=signup">Create an account</Link></div>}
            {state === 'ok' && (
                <div className="rise">
                    <h2><mark>{first}</mark></h2>
                    {data?.change_percent != null && (
                        <p className="m small faint" style={{ marginBottom: 8 }}>
                            {data.period || period}: <span className={data.change_percent >= 0 ? 'up' : 'down'}>{pct(+data.change_percent)}</span>
                            {data.period_low != null && <> · range ${fmt(+data.period_low)}–${fmt(+data.period_high)}</>}
                        </p>
                    )}
                    {rest && <Prose text={rest} className="muted" />}
                </div>
            )}
            <div className="row mt16">
                <Link className="btn sm" to={`/app/research?tool=thesis&symbol=${symbol}`}>Build full thesis</Link>
                <Link className="link" to={`/app/research?tool=earnings&symbol=${symbol}`}>Earnings breakdown</Link>
                <span className="faint m xs" style={{ marginLeft: 'auto' }}>General information, not financial advice</span>
            </div>
        </div>
    );
}

/* ---------------- Analyst ratings (new) ---------------- */
function Ratings({ symbol }: { symbol: string }) {
    const [rows, setRows] = useState<any[] | null>(null);
    useEffect(() => {
        api.market.analystRatings(symbol).then((r: any) => setRows(r?.analysts || (Array.isArray(r) ? r : []))).catch(() => setRows([]));
    }, [symbol]);
    if (!rows || !rows.length) return null;
    const order = ['STRONG BUY', 'BUY', 'HOLD', 'SELL', 'STRONG SELL'];
    const counts = order.map((k) => ({ k, n: rows.filter((r) => String(r.rating).toUpperCase() === k).reduce((a, r) => a + (parseInt(r.firm) || 1), 0) })).filter((x) => x.n);
    const total = counts.reduce((a, b) => a + b.n, 0) || 1;
    const color = (k: string) => (k.includes('BUY') ? 'var(--go)' : k.includes('SELL') ? 'var(--stop)' : 'var(--ink3)');
    const targets = rows.map((r) => num(r.price_target)).filter((v): v is number => v != null);
    return (
        <>
            <div className="sh"><h2>Analyst ratings</h2><span className="r faint m xs">{total} analysts · {shortDate(rows[0]?.date)}</span></div>
            <div className="bars">
                {counts.map((c) => (
                    <div className="bar" key={c.k}>
                        <span className="m small">{c.k.toLowerCase().replace(/^\w/, (x) => x.toUpperCase())}</span>
                        <span className="tr"><i style={{ width: `${(c.n / total) * 100}%`, background: color(c.k) }} /></span>
                        <span className="v">{c.n}</span>
                    </div>
                ))}
            </div>
            {targets.length > 0 && <p className="faint small mt8">Average price target ${fmt(targets.reduce((a, b) => a + b, 0) / targets.length)}</p>}
        </>
    );
}

/* ---------------- Insider trades (new) ---------------- */
function Insiders({ symbol }: { symbol: string }) {
    const [rows, setRows] = useState<any[] | null>(null);
    const [all, setAll] = useState(false);
    useEffect(() => { api.market.insiderTrading(symbol).then((r) => setRows(Array.isArray(r) ? r : [])).catch(() => setRows([])); }, [symbol]);
    if (!rows || !rows.length) return null;
    return (
        <>
            <div className="sh"><h2>Insider trades</h2><span className="r faint m xs">SEC Form 4</span></div>
            <div className="scroll">
                <table>
                    <thead><tr><th>Date</th><th>Insider</th><th>Type</th><th className="n">Shares</th><th className="n">Price</th><th className="n">Value</th></tr></thead>
                    <tbody>
                        {rows.slice(0, all ? 40 : 6).map((r, i) => {
                            const sell = /sell|sale/i.test(r.transaction_type);
                            return (
                                <tr key={i}>
                                    <td className="m small">{r.date}</td>
                                    <td>{r.filer_name}{r.title ? <span className="faint small"> · {r.title}</span> : null}</td>
                                    <td><span className={`m xs ${sell ? 'down' : 'up'}`}>{String(r.transaction_type || '').toUpperCase()}</span></td>
                                    <td className="n num">{num(r.shares)?.toLocaleString() ?? '—'}</td>
                                    <td className="n num">{usd(num(r.price))}</td>
                                    <td className="n num">{compact(r.value, '$')}</td>
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>
            {rows.length > 6 && <button className="link mt8" onClick={() => setAll((a) => !a)}>{all ? 'Show fewer' : `Show all ${Math.min(rows.length, 40)}`}</button>}
        </>
    );
}

/* ---------------- News ---------------- */
function CompanyNews({ symbol }: { symbol: string }) {
    const [rows, setRows] = useState<any[] | null>(null);
    const [page, setPage] = useState(1);
    const [more, setMore] = useState(false);
    const [busy, setBusy] = useState(false);
    const load = useCallback(async (p: number) => {
        setBusy(true);
        try {
            const r = await api.news.company(symbol, { page: p, limit: 8 });
            setRows((prev) => (p === 1 ? r.articles : [...(prev || []), ...r.articles]) as any[]);
            setMore(!!r.hasMore && (r.articles || []).length > 0);
            setPage(p);
        } catch { if (p === 1) setRows([]); }
        setBusy(false);
    }, [symbol]);
    useEffect(() => { setRows(null); load(1); }, [load]);
    if (rows === null) return <div className="mt16">{[0, 1, 2, 3].map((i) => <div key={i} className="skel" style={{ height: 22, margin: '18px 0' }} />)}</div>;
    if (!rows.length) return <p className="empty">No recent news for {symbol}. <button className="link" onClick={() => load(1)}>Try again</button></p>;
    return (
        <div>
            {rows.map((a, i) => (
                <a key={i} className="nrow rise" style={{ animationDelay: `${(i % 8) * 30}ms` }} href={a.link || a.url} target="_blank" rel="noopener noreferrer">
                    <small>{timeAgo(a.published_at || a.publishedAt)}<br />{a.source}</small>
                    <span className="t">{a.title}</span>
                    {a.image_url || a.urlToImage ? <img src={a.image_url || a.urlToImage} alt="" loading="lazy" onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }} /> : <span />}
                </a>
            ))}
            {more && <button className="btn sm mt16" onClick={() => load(page + 1)} disabled={busy}>{busy ? <span className="spin" /> : 'Load more news'}</button>}
        </div>
    );
}

/* ---------------- Social ---------------- */
function Social({ symbol }: { symbol: string }) {
    const [msgs, setMsgs] = useState<any[] | null>(null);
    const [cursor, setCursor] = useState<string | null>(null);
    const [more, setMore] = useState(false);
    const [busy, setBusy] = useState(false);
    const [sent, setSent] = useState<{ bullish: number; bearish: number } | null>(null);
    const [shown, setShown] = useState(false);

    useEffect(() => {
        let live = true;
        setMsgs(null);
        api.stocktwits.messages(symbol, { limit: 20 }).then((d) => {
            if (!live) return;
            setMsgs(d.messages || []); setCursor((d.cursor as string) || null); setMore(d.has_more !== false);
        }).catch(() => live && setMsgs([]));
        api.stocktwits.sentiment(symbol).then((d) => live && d.sentiment && setSent(d.sentiment)).catch(() => {});
        return () => { live = false; };
    }, [symbol]);

    useEffect(() => { const t = setTimeout(() => setShown(true), 60); return () => clearTimeout(t); }, []);

    const computed = useMemo(() => {
        if (sent) {
            const t = (sent.bullish || 0) + (sent.bearish || 0) || 1;
            return { bull: Math.round(((sent.bullish || 0) / t) * 100), n: null as number | null };
        }
        const tagged = (msgs || []).filter((m) => m.sentiment === 'Bullish' || m.sentiment === 'Bearish');
        if (!tagged.length) return null;
        return { bull: Math.round((tagged.filter((m) => m.sentiment === 'Bullish').length / tagged.length) * 100), n: tagged.length };
    }, [sent, msgs]);

    const loadMore = async () => {
        setBusy(true);
        try {
            const d = await api.stocktwits.messages(symbol, { limit: 20, max: cursor || undefined });
            setMsgs((p) => [...(p || []), ...(d.messages || [])]);
            setCursor((d.cursor as string) || null);
            setMore(d.has_more !== false && (d.messages || []).length > 0);
        } catch { /* ignore */ }
        setBusy(false);
    };

    return (
        <div>
            {computed && (
                <div className="mt16">
                    <div className="row" style={{ justifyContent: 'space-between', font: '700 22px var(--d)' }}><span className="up">{computed.bull}% bullish</span><span className="down">{100 - computed.bull}% bearish</span></div>
                    <div className="sent"><i style={{ width: shown ? `${computed.bull}%` : '50%', background: 'var(--go)' }} /><i style={{ width: shown ? `${100 - computed.bull}%` : '50%', background: 'var(--stop)' }} /></div>
                    <div className="faint m xs">StockTwits{computed.n ? ` · from ${computed.n} tagged posts below` : ''}</div>
                </div>
            )}
            {msgs === null ? <div className="mt16">{[0, 1, 2].map((i) => <div key={i} className="skel" style={{ height: 40, margin: '18px 0' }} />)}</div>
                : msgs.length === 0 ? <p className="empty">No recent posts for {symbol}.</p>
                    : msgs.map((m, i) => (
                        <a key={m.id || i} className="post" href={`https://stocktwits.com/${m.user?.username || 'symbol'}/message/${m.id}`} target="_blank" rel="noopener noreferrer">
                            <header>
                                {m.user?.avatar_url && <img src={String(m.user.avatar_url).replace('http://', 'https://')} alt="" loading="lazy" onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }} />}
                                <b style={{ color: 'var(--ink)' }}>@{m.user?.username || 'anon'}</b>
                                {m.sentiment === 'Bullish' && <span className="up">BULLISH</span>}
                                {m.sentiment === 'Bearish' && <span className="down">BEARISH</span>}
                                <span>{m.time_ago}</span>
                                {(m.likes_count ?? 0) > 0 && <span>♥ {m.likes_count}</span>}
                            </header>
                            {m.body}
                        </a>
                    ))}
            {more && msgs && msgs.length > 0 && <button className="btn sm mt16" onClick={loadMore} disabled={busy}>{busy ? <span className="spin" /> : 'Load more posts'}</button>}
        </div>
    );
}

/* ---------------- Videos (new) ---------------- */
function Videos({ symbol, name }: { symbol: string; name?: string }) {
    const [data, setData] = useState<{ videos: any[]; search_url: string } | null>(null);
    const [err, setErr] = useState(false);
    useEffect(() => {
        setData(null); setErr(false);
        cached(`yt:${symbol}`, 30 * 60_000, () => api.youtube.search(`${symbol} ${name && name !== symbol ? name : ''} stock`.trim(), 6)).then(setData).catch(() => setErr(true));
    }, [symbol, name]);
    if (err) return <p className="empty">Videos aren’t available right now.</p>;
    if (!data) return <div className="vids">{[0, 1, 2].map((i) => <div key={i} className="skel" style={{ aspectRatio: '16/9' }} />)}</div>;
    if (!data.videos?.length) return <p className="empty">No recent videos. <a className="link" href={data.search_url} target="_blank" rel="noopener noreferrer">Search YouTube</a></p>;
    return (
        <>
            <div className="vids">
                {data.videos.map((v, i) => (
                    <a key={v.id} className="vid rise" style={{ animationDelay: `${i * 50}ms` }} href={v.url || `https://www.youtube.com/watch?v=${v.id}`} target="_blank" rel="noopener noreferrer">
                        <div className="th"><img src={v.thumbnail} alt="" loading="lazy" /></div>
                        <b>{decodeEntities(v.title)}</b>
                        <small>{v.channel} · {timeAgo(v.published_at)}</small>
                    </a>
                ))}
            </div>
            <a className="link mt16" style={{ display: 'inline-block' }} href={data.search_url} target="_blank" rel="noopener noreferrer">More on YouTube</a>
        </>
    );
}

function decodeEntities(s: string): string {
    const t = document.createElement('textarea');
    t.innerHTML = s;
    return t.value;
}

/* ---------------- Notes ---------------- */
function Notes({ symbol, inWatchlist, initial }: { symbol: string; inWatchlist: boolean; initial?: string }) {
    const { currentUser } = useAuth();
    const { patchLocal } = useWatchlist();
    const [text, setText] = useState(initial || '');
    const [status, setStatus] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
    const timer = useRef<number>();
    const lastSaved = useRef(initial || '');

    useEffect(() => {
        if (inWatchlist) { setText(initial || ''); lastSaved.current = initial || ''; return; }
        if (!currentUser) return;
        api.stockNotes.get(symbol).then((r) => { setText(r.note || ''); lastSaved.current = r.note || ''; }).catch(() => {});
    }, [symbol, inWatchlist, initial, currentUser]);

    const save = async (v: string) => {
        if (v === lastSaved.current) return;
        setStatus('saving');
        try {
            if (inWatchlist) { await api.watchlist.updateNotes(symbol, v); patchLocal(symbol, { notes: v }); }
            else if (v.trim()) await api.stockNotes.set(symbol, v);
            else await api.stockNotes.remove(symbol);
            lastSaved.current = v;
            setStatus('saved');
        } catch { setStatus('error'); }
    };

    if (!currentUser) return <p className="small muted">Sign in to keep notes on {symbol}.</p>;
    return (
        <>
            <textarea className="note" value={text} maxLength={inWatchlist ? 1000 : 5000} placeholder={`Why are you watching ${symbol}? What would change your mind?`} aria-label={`Notes on ${symbol}`}
                onChange={(e) => { const v = e.target.value; setText(v); setStatus('idle'); clearTimeout(timer.current); timer.current = window.setTimeout(() => save(v), 1200); }}
                onBlur={() => { clearTimeout(timer.current); save(text); }}
                onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { clearTimeout(timer.current); save(text); } }} />
            <div className="faint m xs mt8">{status === 'saving' ? 'Saving…' : status === 'saved' ? 'Saved' : status === 'error' ? <span className="down">Couldn’t save. Try again.</span> : 'Saves as you type'}</div>
        </>
    );
}

/* ---------------- Alerts for this symbol ---------------- */
function SymbolAlerts({ symbol, price }: { symbol: string; price: number | null }) {
    const { alerts, create, remove } = useAlerts();
    const mine = alerts.filter((a) => a.symbol === symbol);
    const [type, setType] = useState<'above' | 'below'>('above');
    const [val, setVal] = useState('');
    const [busy, setBusy] = useState(false);
    useEffect(() => { if (price) setVal(fmt(price * 1.05).replace(/,/g, '')); }, [symbol]); // eslint-disable-line react-hooks/exhaustive-deps
    return (
        <>
            {mine.length === 0 && <p className="small muted">No alerts on {symbol} yet.</p>}
            {mine.map((a) => (
                <div key={a.alert_id} className="alertrow">
                    <span>Price {a.alert_type} <b className="num">${fmt(a.target_price)}</b></span>
                    {isTriggered(a, price) && <span className="pill ai">HIT</span>}
                    <button className="rm" style={{ marginLeft: 'auto' }} aria-label="Delete alert" onClick={() => remove(a.alert_id)}><Icon name="x" size={14} /></button>
                </div>
            ))}
            <form style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr) auto', gap: 12, marginTop: 12, alignItems: 'end' }}
                onSubmit={async (e) => { e.preventDefault(); const v = parseFloat(val); if (!(v > 0)) return; setBusy(true); await create(symbol, v, type); setBusy(false); }}>
                <label className="f">When price<select className="input" style={{ fontSize: 15 }} value={type} onChange={(e) => setType(e.target.value as 'above' | 'below')}><option value="above">goes above</option><option value="below">goes below</option></select></label>
                <label className="f">Target ($)<input id="alert-target" className="input num" inputMode="decimal" value={val} onChange={(e) => setVal(e.target.value)} /></label>
                <button className="btn sm go" disabled={busy}>{busy ? <span className="spin" /> : 'Add'}</button>
            </form>
        </>
    );
}

/* ---------------- Page ---------------- */
export default function StockDetailsPage() {
    const { symbol: rawSym = '' } = useParams();
    const symbol = decodeURIComponent(rawSym).toUpperCase();
    const navigate = useNavigate();
    const { currentUser } = useAuth();
    const wl = useWatchlist();
    const prefs = usePrefs();
    const { money, currency } = useMoney();
    const location = useLocation();
    const [ceoOpen, setCeoOpen] = useState(!!(location.state as any)?.ceo);
    const item = wl.items.find((i) => i.symbol === symbol);
    const inWatchlist = !!item;
    const isIndex = symbol.startsWith('^');

    const [stock, setStock] = useState<Stock | null>(null);
    const [details, setDetails] = useState<any>(null);
    const [error, setError] = useState<string | null>(null);
    const [range, setRange] = useState<Range>((RANGES as string[]).includes(prefs.defaultRange) ? (prefs.defaultRange as Range) : '1D');
    const [mode, setMode] = useState<'line' | 'candle'>('line');
    const [ind, setInd] = useState<Indicators>({ vol: true });
    const [bars, setBars] = useState<Bar[]>([]);
    const [hover, setHover] = useState<Bar | null>(null);
    const [tab, setTab] = useState<Tab>('ov');
    const [fullDesc, setFullDesc] = useState(false);
    const [trending, setTrending] = useState<string[]>([]);
    const [busyWatch, setBusyWatch] = useState(false);

    useEffect(() => {
        if (!currentUser || !symbol) return;
        trackStockView(symbol);
        return () => untrackStockView(symbol);
    }, [symbol, currentUser]);

    useEffect(() => {
        let live = true;
        setStock(null); setDetails(null); setError(null); setTab('ov'); setHover(null); setFullDesc(false); setCeoOpen(!!(location.state as any)?.ceo);
        api.stocks.company(symbol).then((d) => {
            if (!live) return;
            // The company endpoint often returns the ticker as the name; the description opens with the real one.
            const real = (!d?.name || d.name === symbol) && String(d?.description || '').match(/^(?:The )?[A-Z][\w&.,'’ -]{1,60}?(?:Incorporated|Inc\.|Corporation|Corp\.|Company|plc|Ltd\.|Limited|N\.V\.|S\.A\.|Group|& Co\.)(?=[\s,])/)?.[0];
            if (real) d = { ...d, name: real };
            setStock(d);
            // Otherwise look it up.
            if (!symbol.startsWith('^') && (!d?.name || d.name === symbol)) {
                api.stocks.searchStocks(symbol).then((r) => {
                    const hit = (r.results || []).find((x: any) => String(x.symbol).toUpperCase() === symbol);
                    if (live && hit?.name) setStock((s) => (s ? { ...s, name: hit.name } : s));
                }).catch(() => {});
            }
        }).catch((e) => live && setError(e?.message || 'Could not load this stock'));
        return () => { live = false; };
    }, [symbol]);

    // watchlist-only fields (entry price, date added)
    useEffect(() => {
        if (!inWatchlist) { setDetails(null); return; }
        api.watchlist.details(symbol).then(setDetails).catch(() => {});
    }, [symbol, inWatchlist]);

    useEffect(() => { cached('trending', 10 * 60_000, () => api.stocktwits.trending(12)).then((r) => setTrending(((r.trending || []) as any[]).map((t) => (typeof t === 'string' ? t : t?.symbol)).filter(Boolean))).catch(() => {}); }, []);

    const livePrice = (item && itemPrice(item)) ?? num(stock?.price);
    const dayChg = num(stock?.priceChange);
    const prevClose = livePrice != null && dayChg != null && num(stock?.price) != null ? num(stock!.price)! - dayChg : null;
    const base = range === '1D' ? (prevClose ?? bars[0]?.close ?? null) : bars[0]?.close ?? null;
    const last = range === '1D' ? livePrice : bars[bars.length - 1]?.close ?? livePrice;
    const shown = hover ? hover.close : last;
    const chg = shown != null && base ? shown - base : null;
    const chgPct = chg != null && base ? (chg / base) * 100 : null;

    const toggleWatch = async () => {
        setBusyWatch(true);
        if (inWatchlist) await wl.remove(symbol); else await wl.add(symbol);
        setBusyWatch(false);
    };

    const setCategory = async (c: string) => {
        if (!c.trim()) return;
        try { await api.watchlist.update(symbol, { category: c.trim() }); wl.patchLocal(symbol, { category: c.trim() }); notify(`Moved to ${c.trim()}`, 'success'); }
        catch (e: any) { notify(e?.message || 'Could not change category', 'error'); }
    };

    if (error) {
        return (
            <div className="view"><div className="wrap">
                <div className="crumb"><button onClick={() => navigate(-1)}>Back</button></div>
                <div className="page-head"><h1>{symbol}</h1></div>
                <p className="empty"><b>We couldn’t load {symbol}</b>{error}. <button className="link" onClick={() => window.location.reload()}>Try again</button></p>
            </div></div>
        );
    }

    const name = stock?.name || item?.company_name || symbol;
    const entry = num(details?.original_price ?? item?.original_price);
    const sinceAdded = entry && livePrice ? ((livePrice - entry) / entry) * 100 : null;
    const lo = num(stock?.low52Week), hi = num(stock?.high52Week);
    const desc = stock?.description && stock.description !== '-' ? stock.description : isIndex ? 'A market index tracking major US equities.' : '';
    const div = stock?.dividendYield;
    const divText = div == null || div === '-' ? '—' : typeof div === 'number' ? `${(div < 1 ? div * 100 : div).toFixed(2)}%` : String(div);

    const tabs: { value: Tab; label: string }[] = [
        { value: 'ov', label: 'Overview' }, { value: 'news', label: 'News' },
        ...(!isIndex ? [{ value: 'social' as Tab, label: 'Social' }, { value: 'videos' as Tab, label: 'Videos' }, { value: 'network' as Tab, label: 'Network' }] : [{ value: 'videos' as Tab, label: 'Videos' }]),
    ];

    return (
        <div className="view">
            <div className="wrap">
                <div className="crumb">
                    <Link to={inWatchlist ? '/app/watchlist' : '/app/overview'}>{inWatchlist ? 'Watchlist' : 'Home'}</Link><span>/</span><span>{symbol}</span>
                    {stock?.sector && stock.sector !== '-' && <><span>·</span><span>{stock.sector}{stock.industry && stock.industry !== '-' ? ` · ${stock.industry}` : ''}</span></>}
                </div>
                <div className="shead">
                    <div>
                        <h1>{stock ? name : <span className="skel" style={{ display: 'inline-block', width: 280, height: 40 }} />}</h1>
                        <div className="row" style={{ alignItems: 'baseline', gap: 18, marginTop: 10 }}>
                            <span className="pricebig num">{shown != null ? <Ticker value={isIndex ? fmt(shown) : money(shown)} /> : '—'}</span>
                            <span className="chg" style={{ fontSize: 16 }}>
                                {chg != null && <span className={chg >= 0 ? 'up' : 'down'}>{arrow(chg)} {isIndex ? fmt(Math.abs(chg)) : money(Math.abs(chg))} ({pct(chgPct)})</span>}
                                {' '}<span className="faint">{hover ? hoverLabel(hover, range) : RANGE_LABEL[range]}</span>
                            </span>
                        </div>
                    </div>
                    {!isIndex && (
                        <div className="acts">
                            <button className={`btn ${inWatchlist ? '' : 'go'}`} onClick={toggleWatch} disabled={busyWatch || !currentUser} title={currentUser ? '' : 'Sign in to keep a watchlist'}>
                                {busyWatch ? <span className="spin" /> : inWatchlist ? <><Icon name="check" size={16} /> In watchlist</> : <><Icon name="plus" size={16} /> Add to watchlist</>}
                            </button>
                            <button className="btn" onClick={() => { document.getElementById('alerts')?.scrollIntoView({ behavior: 'smooth', block: 'center' }); setTimeout(() => document.getElementById('alert-target')?.focus(), 400); }}>Set alert</button>
                            <Link className="btn" to={`/app/paper?symbol=${symbol}`}>Paper trade</Link>
                            <Link className="btn go" to={`/app/assistant?q=${encodeURIComponent(`What should I know about ${symbol} right now?`)}`}>Ask Sage</Link>
                        </div>
                    )}
                </div>

                <div className={isIndex ? '' : 'sgrid'}>
                    <div>
                        <PriceChart symbol={symbol} range={range} mode={mode} ind={ind} height={340} base={base}
                            onBars={(b) => { setBars(b); setHover(null); }} onHover={(b) => setHover(b)} />
                        <div className="ctrls">
                            <Ranges options={RANGES} value={range} onChange={(r) => setRange(r)} />
                            <div className="toggles">
                                <Seg label="Chart type" value={mode} onChange={setMode} options={[{ value: 'line', label: 'Line' }, { value: 'candle', label: 'Candles' }]} />
                                <span className="faint">|</span>
                                {(['sma20', 'sma50', 'sma200', 'vol'] as const).map((k) => (
                                    <button key={k} className={`tag ${ind[k] ? 'on' : ''}`} aria-pressed={!!ind[k]} onClick={() => setInd((x) => ({ ...x, [k]: !x[k] }))}>
                                        {k === 'vol' ? 'Volume' : `SMA ${k.slice(3)}`}
                                    </button>
                                ))}
                            </div>
                        </div>

                        <div className="tabsline mt32"><Seg big label="Sections" value={tab} onChange={setTab} options={tabs} /></div>

                        {tab === 'ov' && (
                            <div className="rise">
                                {!isIndex && <Insight symbol={symbol} />}
                                {!isIndex && <Ratings symbol={symbol} />}
                                <div className="sh"><h2>Key statistics</h2>{currency !== 'USD' && !isIndex && <span className="r faint m xs">Prices converted to {currency}</span>}</div>
                                <div className="ledger">
                                    {!isIndex && <div><span>Market cap</span><i /><b>{compact(stock?.marketCap, '$')}</b></div>}
                                    {!isIndex && <div><span>P/E ratio</span><i /><b>{num(stock?.peRatio) != null ? fmt(num(stock?.peRatio)) : dash(stock?.peRatio)}</b></div>}
                                    {!isIndex && <div><span>Dividend yield</span><i /><b>{divText}</b></div>}
                                    <div><span>Volume</span><i /><b>{compact(stock?.volume)}</b></div>
                                    <div><span>52-week high</span><i /><b>{hi != null ? (isIndex ? fmt(hi) : money(hi)) : '—'}</b></div>
                                    <div><span>52-week low</span><i /><b>{lo != null ? (isIndex ? fmt(lo) : money(lo)) : '—'}</b></div>
                                </div>
                                {lo != null && hi != null && livePrice != null && hi > lo && (
                                    <div className="mt16 m xs faint">
                                        <div className="row" style={{ justifyContent: 'space-between' }}><span>52W LOW {isIndex ? fmt(lo) : money(lo)}</span><span>NOW {isIndex ? fmt(livePrice) : money(livePrice)}</span><span>HIGH {isIndex ? fmt(hi) : money(hi)}</span></div>
                                        <div className="rangebar"><i style={{ left: `${Math.max(0, Math.min(100, ((livePrice - lo) / (hi - lo)) * 100))}%` }} /></div>
                                    </div>
                                )}
                                <div className="sh mt16"><h2>About {isIndex ? 'this index' : name}</h2></div>
                                {desc && (
                                    <p className="desc">
                                        {fullDesc || desc.length < 300 ? desc : `${desc.slice(0, desc.lastIndexOf(' ', 280))}…`}
                                        {desc.length >= 300 && <> <button className="link" onClick={() => setFullDesc((f) => !f)}>{fullDesc ? 'Show less' : 'Read more'}</button></>}
                                    </p>
                                )}
                                {!isIndex && (
                                    <div className="ledger">
                                        <div><span>CEO</span><i /><b>{stock?.ceo && stock.ceo !== '-' ? <button className="link" onClick={() => setCeoOpen(true)}>{cleanCEO(stock.ceo)}</button> : '—'}</b></div>
                                        <div><span>Headquarters</span><i /><b>{dash(stock?.headquarters)}</b></div>
                                        <div><span>Sector</span><i /><b>{dash(stock?.sector)}</b></div>
                                        <div><span>Industry</span><i /><b>{dash(stock?.industry)}</b></div>
                                        <div><span>Website</span><i /><b>{stock?.website && stock.website !== '-' ? <a href={stock.website} target="_blank" rel="noopener noreferrer">{stock.website.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, '')}</a> : '—'}</b></div>
                                        <div><span>Company map</span><i /><b><button className="link" onClick={() => setTab('network')}>See network</button></b></div>
                                    </div>
                                )}
                                {!isIndex && <Insiders symbol={symbol} />}
                            </div>
                        )}
                        {tab === 'news' && <CompanyNews symbol={symbol} />}
                        {tab === 'social' && <Social symbol={symbol} />}
                        {tab === 'videos' && <Videos symbol={symbol} name={stock?.name} />}
                        {tab === 'network' && (
                            <div className="rise">
                                <NetworkGraph symbol={symbol} compact />
                                <Link className="link mt16" style={{ display: 'inline-block' }} to={`/stock/${symbol}/network`}>Open the full network page</Link>
                            </div>
                        )}
                    </div>

                    {!isIndex && (
                        <aside className="side">
                            {inWatchlist && (
                                <div className="sblock" style={{ paddingTop: 0 }}>
                                    <h3>Your position<small>{item?.category || 'General'}</small></h3>
                                    <div className="ledger one">
                                        <div><span>Added at</span><i /><b>{money(entry)}</b></div>
                                        <div><span>Since added</span><i /><b className={(sinceAdded ?? 0) >= 0 ? 'up' : 'down'}>{pct(sinceAdded)}</b></div>
                                        <div><span>Added on</span><i /><b>{shortDate(details?.date_added || item?.date_added)}</b></div>
                                        <div><span>Category</span><i /><b>
                                            <input className="input" style={{ height: 26, fontSize: 13, width: 130, textAlign: 'right' }} list="stock-cats" defaultValue={item?.category || 'General'} key={item?.category}
                                                onBlur={(e) => { if (e.target.value !== (item?.category || 'General')) setCategory(e.target.value); }}
                                                onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} aria-label="Category" />
                                            <datalist id="stock-cats">{wl.categories.map((c) => <option key={c} value={c} />)}</datalist>
                                        </b></div>
                                    </div>
                                </div>
                            )}
                            <div className="sblock" id="alerts">
                                <h3>Price alerts</h3>
                                {currentUser ? <SymbolAlerts symbol={symbol} price={livePrice} /> : <p className="small muted">Sign in to set price alerts.</p>}
                            </div>
                            <div className="sblock">
                                <h3>Notes</h3>
                                <Notes symbol={symbol} inWatchlist={inWatchlist} initial={item?.notes ?? details?.notes} />
                            </div>
                            {trending.length > 0 && (
                                <div className="sblock" style={{ border: 0 }}>
                                    <h3>Trending on StockTwits</h3>
                                    <div className="row" style={{ gap: 6 }}>{trending.map((t) => <Link key={t} className="tag" to={`/stock/${t}`}>{t}</Link>)}</div>
                                </div>
                            )}
                        </aside>
                    )}
                </div>
            </div>
            {ceoOpen && stock?.ceo && stock.ceo !== '-' && <CEODialog name={stock.ceo} company={name} symbol={symbol} onClose={() => setCeoOpen(false)} />}
        </div>
    );
}
