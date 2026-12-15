// App frame for every signed-in (or guest) screen: ticker tape, top
// navigation, search, alerts bell, account menu and the phone tab bar.

import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useAuth, signOut } from '../../lib/auth';
import { api } from '../../lib/api';
import { events, EVT } from '../../lib/events';
import { useWatchlist } from '../../lib/watchlist';
import { useAlerts, isTriggered } from '../../lib/alerts';
import { useSubscription, tierLabel } from '../../lib/subscription';
import { useIndices } from '../../lib/indices';
import { usePrefs } from '../../lib/prefs';
import { arrow, fmt, itemChange, itemPrice } from '../../lib/format';
import { Icon, Logo } from '../ui/Icon';
import { SearchPalette } from './SearchPalette';
import { ErrorBoundary } from './ErrorBoundary';

export const NAV: { to: string; label: string; match: string[] }[] = [
    { to: '/app/overview', label: 'Home', match: ['overview'] },
    { to: '/app/watchlist', label: 'Watchlist', match: ['watchlist'] },
    { to: '/app/news', label: 'Markets', match: ['news', 'screener', 'intelligence', 'sectors', 'map', 'markets'] },
    { to: '/app/research', label: 'Research', match: ['research'] },
    { to: '/app/assistant', label: 'Sage AI', match: ['assistant'] },
    { to: '/app/paper', label: 'Paper trading', match: ['paper'] },
    { to: '/app/learn', label: 'Learn', match: ['learn', 'whatswhat'] },
];

function useMarketStatus() {
    const [s, setS] = useState<{ open: boolean; text: string } | null>(null);
    useEffect(() => {
        let live = true;
        const load = () => api.market.status().then((r: any) => live && setS({ open: !!(r.isOpen ?? r.is_open), text: r.status })).catch(() => {});
        load();
        const t = setInterval(load, 5 * 60_000);
        return () => { live = false; clearInterval(t); };
    }, []);
    return s;
}

function closesIn(): string {
    // Minutes until 4:00 pm New York time.
    const ny = new Date(new Date().toLocaleString('en-US', { timeZone: 'America/New_York' }));
    const close = new Date(ny); close.setHours(16, 0, 0, 0);
    const m = Math.max(0, Math.round((close.getTime() - ny.getTime()) / 60000));
    return `${Math.floor(m / 60)}h ${m % 60}m left`;
}

function Tape() {
    const { items } = useWatchlist();
    const idx = useIndices();
    const navigate = useNavigate();
    const entries = [
        ...idx.filter((i) => i.price != null).map((i) => ({ key: i.symbol, sym: i.name, price: i.price!, pct: i.pct ?? 0 })),
        ...items.map((s) => ({ key: s.symbol, sym: s.symbol, price: itemPrice(s) ?? 0, pct: itemChange(s) ?? 0 })),
    ];
    if (!entries.length) return <div className="tape" aria-hidden="true" />;
    const run = (copy: number) => entries.map((e) => (
        <button key={`${copy}-${e.key}`} type="button" tabIndex={copy ? -1 : 0} onClick={() => navigate(`/stock/${encodeURIComponent(e.key)}`)}>
            <b>{e.sym}</b> {fmt(e.price)} {arrow(e.pct)}{fmt(Math.abs(e.pct))}%
        </button>
    ));
    return (
        <div className="tape" aria-label="Prices">
            <div className="tape-in" style={{ animationDuration: `${Math.max(30, entries.length * 6)}s` }}>{run(0)}{run(1)}</div>
        </div>
    );
}

function Bell() {
    const { alerts, remove } = useAlerts();
    const { items } = useWatchlist();
    const [open, setOpen] = useState(false);
    const ref = useRef<HTMLDivElement>(null);
    const navigate = useNavigate();
    const priceOf = (sym: string) => { const s = items.find((i) => i.symbol === sym); return s ? itemPrice(s) : null; };
    const triggered = alerts.filter((a) => isTriggered(a, priceOf(a.symbol)));

    useEffect(() => {
        if (!open) return;
        const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
        document.addEventListener('mousedown', close);
        return () => document.removeEventListener('mousedown', close);
    }, [open]);

    return (
        <div ref={ref} style={{ position: 'relative' }}>
            <button className="ib" aria-label={`Price alerts${triggered.length ? `, ${triggered.length} triggered` : ''}`} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
                <Icon name="bell" />
                {triggered.length > 0 && <span className="badge">{triggered.length}</span>}
            </button>
            {open && (
                <div className="pop" role="dialog" aria-label="Price alerts">
                    <div className="row xs m faint" style={{ padding: '6px 0' }}>
                        <span>{alerts.length ? `${alerts.length} alert${alerts.length > 1 ? 's' : ''}` : 'No price alerts yet'}</span>
                    </div>
                    {alerts.length === 0 && <p className="small muted" style={{ paddingBottom: 10 }}>Open any stock and use “Set alert” to be told when it crosses a price.</p>}
                    {alerts.map((a) => {
                        const p = priceOf(a.symbol);
                        const hit = isTriggered(a, p);
                        return (
                            <div key={a.alert_id} className="alertrow">
                                <span className={`blk ${hit ? (a.alert_type === 'above' ? 'up' : 'down') : 'flat'}`} style={{ minWidth: 0 }}>{a.alert_type === 'above' ? '▲' : '▼'}</span>
                                <button type="button" style={{ textAlign: 'left' }} onClick={() => { setOpen(false); navigate(`/stock/${a.symbol}`); }}>
                                    <b>{a.symbol}</b> {a.alert_type} ${fmt(a.target_price)}
                                    <br /><small className="faint m">{hit ? 'Triggered' : p != null ? `Now $${fmt(p)}` : 'Watching'}</small>
                                </button>
                                <button className="rm" style={{ marginLeft: 'auto' }} aria-label={`Delete ${a.symbol} alert`} onClick={() => remove(a.alert_id)}><Icon name="x" size={14} /></button>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}

function Account() {
    const { currentUser } = useAuth();
    const { sub } = useSubscription();
    const [open, setOpen] = useState(false);
    const [pic, setPic] = useState<string | null>(null);
    const ref = useRef<HTMLDivElement>(null);
    const navigate = useNavigate();

    useEffect(() => {
        if (!currentUser) { setPic(null); return; }
        api.core.getProfilePicture().then((r) => setPic(r.profile_picture)).catch(() => {});
        return events.on<string | null>('profile:picture', (p) => setPic(p ?? null));
    }, [currentUser]);

    useEffect(() => {
        if (!open) return;
        const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
        document.addEventListener('mousedown', close);
        return () => document.removeEventListener('mousedown', close);
    }, [open]);

    const initials = (currentUser?.displayName || currentUser?.email || '?').split(/[\s@.]/).filter(Boolean).slice(0, 2).map((s) => s[0]?.toUpperCase()).join('');

    return (
        <div ref={ref} style={{ position: 'relative' }}>
            <button className="avatar" aria-label="Account menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
                {pic ? <img src={pic} alt="" /> : currentUser ? initials : <Icon name="user" />}
            </button>
            {open && (
                <div className="menu" role="menu">
                    <div className="mh">
                        {currentUser ? <><b>{currentUser.displayName || 'Signed in'}</b><br /><span className="faint">{currentUser.email}</span><br /><span className="m xs ai">{tierLabel(sub?.tier)} plan{sub?.status === 'trialing' ? ' · trial' : ''}</span></> : <span className="muted">Browsing as a guest</span>}
                    </div>
                    {currentUser && <Link className="mi" role="menuitem" to="/app/settings" onClick={() => setOpen(false)}>Settings</Link>}
                    <button className="mi" role="menuitem" onClick={() => { setOpen(false); events.emit(EVT.UPGRADE_SHOW, {}); }}>Plans and billing</button>
                    <Link className="mi" role="menuitem" to="/app/paper" onClick={() => setOpen(false)}>Paper trading</Link>
                    <Link className="mi" role="menuitem" to="/app/learn" onClick={() => setOpen(false)}>Learn the terms</Link>
                    <button className="mi" role="menuitem" onClick={async () => {
                        setOpen(false);
                        try { sessionStorage.removeItem('guestMode'); } catch { /* ignore */ }
                        if (currentUser) await signOut();
                        navigate(currentUser ? '/' : '/?auth=signin');
                    }}>{currentUser ? 'Sign out' : 'Sign in'}</button>
                </div>
            )}
        </div>
    );
}

export default function Shell() {
    const { currentUser, authReady } = useAuth();
    const location = useLocation();
    const navigate = useNavigate();
    const prefs = usePrefs();
    const status = useMarketStatus();
    const [searchOpen, setSearchOpen] = useState(false);
    const view = location.pathname.startsWith('/app/') ? location.pathname.split('/')[2] : location.pathname.startsWith('/stock/') ? 'stock' : '';

    // Guard the /app area: signed in or guest mode.
    useEffect(() => {
        if (!authReady || !location.pathname.startsWith('/app')) return;
        let guest = false;
        try { guest = sessionStorage.getItem('guestMode') === '1'; } catch { /* ignore */ }
        if (!currentUser && !guest) navigate('/', { replace: true });
    }, [authReady, currentUser, location.pathname, navigate]);

    useEffect(() => {
        const k = (e: KeyboardEvent) => {
            const t = e.target as HTMLElement;
            const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
            if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setSearchOpen(true); }
            else if (e.key === '/' && !typing) { e.preventDefault(); setSearchOpen(true); }
        };
        window.addEventListener('keydown', k);
        return () => window.removeEventListener('keydown', k);
    }, []);

    useEffect(() => { window.scrollTo(0, 0); }, [location.pathname]);

    const isOn = (m: string[]) => m.includes(view) || (view === 'stock' && m.includes('watchlist'));

    return (
        <>
            {prefs.showTape && <Tape />}
            <header className="top">
                <div className="wrap">
                    <Link className="brand" to="/app/overview" aria-label="AI Stock Sage home"><Logo /><span>STOCK<i>SAGE</i></span></Link>
                    <nav className="navs" aria-label="Main">
                        {NAV.map((n) => <NavLink key={n.to} to={n.to} className={() => `nav ${isOn(n.match) ? 'on' : ''}`}>{n.label}</NavLink>)}
                    </nav>
                    <div className="tright">
                        <button className="searchbtn" onClick={() => setSearchOpen(true)} aria-label="Search stocks, CEOs and companies">
                            <Icon name="search" size={16} /><span>Search stocks, CEOs, companies</span><kbd>⌘K</kbd>
                        </button>
                        {status && <span className="mkt"><span className={`dot ${status.open ? '' : 'off'}`} />{status.open ? `OPEN · ${closesIn()}` : 'MARKET CLOSED'}</span>}
                        <Bell />
                        <Account />
                    </div>
                </div>
            </header>
            <main className="main" id="main">
                <ErrorBoundary key={location.pathname}><Outlet /></ErrorBoundary>
            </main>
            <nav className="mtabs" aria-label="Main">
                {[NAV[0], NAV[1], NAV[2], NAV[4], NAV[3]].map((n) => (
                    <NavLink key={n.to} to={n.to} className={() => (isOn(n.match) ? 'on' : '')}>{n.label === 'Sage AI' ? 'Sage' : n.label}</NavLink>
                ))}
            </nav>
            <SearchPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
        </>
    );
}
