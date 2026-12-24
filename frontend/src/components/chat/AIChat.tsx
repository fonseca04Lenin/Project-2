// Sage AI chat: threads (create, switch, rename, delete), history, daily
// usage limits with upgrade prompts, suggested prompts, and replies that are
// revealed word by word. Ticker symbols in replies link to stock pages.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../../lib/api';
import { useAuth } from '../../lib/auth';
import { useWatchlist } from '../../lib/watchlist';
import { events, EVT } from '../../lib/events';
import { notify } from '../../lib/notifications';
import { Prose } from '../ui/Prose';
import { Icon } from '../ui/Icon';

interface Msg { id: number; role: 'user' | 'ai' | 'error'; text: string; at: Date; reveal?: boolean; }
interface Thread { thread_id: string; title?: string; preview?: string; last_updated?: string; }
interface Usage { used: number; limit: number | null; tier: string; canSend: boolean; }

const SUGGESTIONS = [
    { text: 'How is my watchlist doing?', message: 'Analyze my watchlist performance and show me which stocks are doing best and worst today.' },
    { text: 'Is my list too concentrated?', message: 'Is my watchlist too concentrated in one sector? What would diversify it?' },
    { text: 'Compare AAPL, MSFT, GOOGL', message: 'Compare Apple, Microsoft and Google on growth, valuation and risk.' },
    { text: 'Biggest movers on my list', message: 'Which stocks in my watchlist had the biggest price changes today, and why?' },
    { text: 'Stocks under $100 to research', message: 'What are some quality stocks under $100 worth researching?' },
    { text: 'News on my stocks', message: 'Summarise the latest news about the stocks in my watchlist.' },
];

const reduce = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

function threadDate(iso?: string) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const days = Math.floor((Date.now() - d.getTime()) / 86400000);
    if (days === 0) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    if (days === 1) return 'Yesterday';
    if (days < 7) return d.toLocaleDateString([], { weekday: 'short' });
    return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

/** Reveals text a few words at a time, then hands over to full formatting. */
function Reveal({ text, symbols, onTick }: { text: string; symbols: Set<string>; onTick: () => void }) {
    const words = useMemo(() => text.split(/(\s+)/), [text]);
    const [n, setN] = useState(reduce ? words.length : 0);
    useEffect(() => {
        if (n >= words.length) return;
        const t = setTimeout(() => { setN((x) => Math.min(words.length, x + 4)); onTick(); }, 28);
        return () => clearTimeout(t);
    }, [n, words.length, onTick]);
    return <Prose text={words.slice(0, n).join('')} symbols={symbols} />;
}

export default function AIChat() {
    const { currentUser } = useAuth();
    const { items } = useWatchlist();
    const [params, setParams] = useSearchParams();
    const symbols = useMemo(() => new Set(items.map((i) => i.symbol)), [items]);

    const [msgs, setMsgs] = useState<Msg[]>([]);
    const [input, setInput] = useState('');
    const [typing, setTyping] = useState(false);
    const [usage, setUsage] = useState<Usage | null>(null);
    const [online, setOnline] = useState(true);
    const [threads, setThreads] = useState<Thread[]>([]);
    const [cur, setCur] = useState<string | null>(null);
    const [renaming, setRenaming] = useState<string | null>(null);
    const [renameVal, setRenameVal] = useState('');
    const [loadingHistory, setLoadingHistory] = useState(false);
    const [threadsOpen, setThreadsOpen] = useState(false);
    const boxRef = useRef<HTMLDivElement>(null);
    const inputRef = useRef<HTMLTextAreaElement>(null);

    const scroll = useCallback(() => { const b = boxRef.current; if (b) b.scrollTop = b.scrollHeight; }, []);
    useEffect(() => { scroll(); }, [msgs, typing, scroll]);

    // prefill from ?q=
    useEffect(() => {
        const q = params.get('q');
        if (q) { setInput(q); params.delete('q'); setParams(params, { replace: true }); setTimeout(() => inputRef.current?.focus(), 50); }
    }, []); // eslint-disable-line react-hooks/exhaustive-deps

    useEffect(() => {
        const t = inputRef.current;
        if (t) { t.style.height = 'auto'; t.style.height = `${Math.min(t.scrollHeight, 150)}px`; }
    }, [input]);

    const loadStatus = useCallback(async () => {
        try {
            const d: any = await api.chat.status();
            const rl = d.rate_limit || {};
            setUsage({ used: rl.used_today || 0, limit: rl.daily_limit ?? null, tier: rl.tier || 'free', canSend: rl.can_send !== false });
            setOnline(d.success && d.status === 'available');
        } catch { setOnline(false); }
    }, []);

    const switchThread = useCallback(async (id: string) => {
        setCur(id);
        setThreadsOpen(false);
        setLoadingHistory(true);
        try {
            const d: any = await api.chat.threadHistory(id);
            setMsgs((d.history || []).map((m: any, i: number) => ({ id: i, role: m.role === 'user' ? 'user' : 'ai', text: m.content, at: m.timestamp ? new Date(m.timestamp) : new Date() })));
        } catch { setMsgs([]); }
        setLoadingHistory(false);
    }, []);

    const createThread = useCallback(async () => {
        try {
            const d: any = await api.chat.createThread('New Chat');
            if (d.success) { setThreads((p) => [d.thread, ...p]); setCur(d.thread.thread_id); setMsgs([]); setThreadsOpen(false); inputRef.current?.focus(); }
        } catch { /* ignore */ }
    }, []);

    useEffect(() => {
        if (!currentUser) { setMsgs([]); setThreads([]); setCur(null); return; }
        loadStatus();
        (async () => {
            try {
                const d: any = await api.chat.listThreads();
                const list: Thread[] = d.threads || [];
                setThreads(list);
                if (list.length) await switchThread(list[0].thread_id); else await createThread();
            } catch { /* ignore */ }
        })();
    }, [currentUser, loadStatus, switchThread, createThread]);

    const deleteThread = async (id: string) => {
        try { await api.chat.deleteThread(id); } catch { notify('Could not delete that chat', 'error'); return; }
        const rest = threads.filter((t) => t.thread_id !== id);
        setThreads(rest);
        if (cur === id) { if (rest.length) switchThread(rest[0].thread_id); else createThread(); }
    };

    const commitRename = async (id: string) => {
        const title = renameVal.trim();
        setRenaming(null);
        if (!title) return;
        const old = threads.find((t) => t.thread_id === id)?.title;
        if (title === old) return;
        const apply = (v?: string) => setThreads((p) => p.map((t) => (t.thread_id === id ? { ...t, title: v } : t)));
        apply(title);
        try { await api.chat.renameThread(id, title); } catch { apply(old); notify('Could not rename that chat', 'error'); }
    };

    const fail = (text: string) => setMsgs((p) => [...p, { id: Date.now(), role: 'error', text, at: new Date() }]);

    const send = async (raw?: string) => {
        const message = (raw ?? input).trim();
        if (!message || typing) return;
        if (!currentUser) { setInput(''); setMsgs((p) => [...p, { id: Date.now(), role: 'user', text: message, at: new Date() }, { id: Date.now() + 1, role: 'ai', text: 'Sign in to chat with Sage. It can read your watchlist and notes to answer.', at: new Date() }]); return; }
        if (usage && !usage.canSend) {
            const reason = `You've used all ${usage.limit} AI messages for today. Upgrade for more.`;
            events.emit(EVT.UPGRADE_SHOW, { reason });
            fail(reason);
            return;
        }
        const first = msgs.length === 0;
        setInput('');
        setMsgs((p) => [...p, { id: Date.now(), role: 'user', text: message, at: new Date() }]);
        setTyping(true);
        try {
            const d: any = await api.request('/api/chat', { method: 'POST', body: { message, thread_id: cur } });
            setTyping(false);
            if (d.success) {
                setMsgs((p) => [...p, { id: Date.now() + 1, role: 'ai', text: d.response, at: new Date(), reveal: true }]);
                setThreads((p) => p.map((t) => (t.thread_id === cur
                    ? { ...t, title: first && (t.title === 'New Chat' || !t.title) ? (message.length > 40 ? `${message.slice(0, 40)}…` : message) : t.title, preview: message.slice(0, 80), last_updated: new Date().toISOString() }
                    : t)));
                if (d.usage) setUsage({ used: d.usage.used, limit: d.usage.limit, tier: d.usage.tier, canSend: d.usage.limit == null || d.usage.used < d.usage.limit });
                const lower = String(d.response).toLowerCase();
                if (lower.includes('watchlist') && (lower.includes('added') || lower.includes('removed'))) setTimeout(() => events.emit(EVT.WATCHLIST_REFRESH), 500);
            } else {
                fail(d.response || d.error || 'Sage could not answer that.');
            }
        } catch (e: any) {
            setTyping(false);
            const body = e?.body || {};
            if (body.error === 'hourly_limit_reached') {
                fail(body.message);
            } else if (e?.status === 429 || body.error === 'daily_limit_reached') {
                const reason = body.message || 'You’ve used all your AI messages for today. Upgrade for more.';
                if (body.usage) setUsage({ used: body.usage.used, limit: body.usage.limit, tier: body.usage.tier, canSend: false });
                else setUsage((u) => (u ? { ...u, canSend: false } : u));
                events.emit(EVT.UPGRADE_SHOW, { reason });
                fail(reason);
            } else {
                fail(body.response || body.error || e?.message || 'Could not reach the AI service.');
            }
        }
    };

    const curThread = threads.find((t) => t.thread_id === cur);
    const left = usage && usage.limit != null ? Math.max(0, usage.limit - usage.used) : null;

    return (
        <div className="chat">
            <div className={`threads ${threadsOpen ? 'open' : ''}`}>
                <button className="btn sm go" onClick={createThread} disabled={!currentUser}><Icon name="plus" size={14} /> New chat</button>
                <div className="list">
                    {threads.length === 0 && <p className="faint small mt16">{currentUser ? 'No conversations yet.' : 'Sign in to save conversations.'}</p>}
                    {threads.map((t) => (
                        <div key={t.thread_id} className={`thread ${t.thread_id === cur ? 'on' : ''}`} onClick={() => switchThread(t.thread_id)} role="button" tabIndex={0}
                            onKeyDown={(e) => { if (e.key === 'Enter') switchThread(t.thread_id); }}>
                            {renaming === t.thread_id ? (
                                <input autoFocus className="input" style={{ height: 30, fontSize: 14 }} value={renameVal} maxLength={100} onChange={(e) => setRenameVal(e.target.value)} onClick={(e) => e.stopPropagation()}
                                    onBlur={() => commitRename(t.thread_id)} onKeyDown={(e) => { if (e.key === 'Enter') commitRename(t.thread_id); if (e.key === 'Escape') setRenaming(null); }} aria-label="Conversation name" />
                            ) : (
                                <span style={{ minWidth: 0 }}><span className="tt" style={{ display: 'block' }}>{t.title || 'New Chat'}</span><small>{threadDate(t.last_updated)}</small></span>
                            )}
                            <span className="acts">
                                <button aria-label="Rename" onClick={(e) => { e.stopPropagation(); setRenaming(t.thread_id); setRenameVal(t.title || ''); }}><Icon name="edit" size={13} /></button>
                                <button aria-label="Delete" onClick={(e) => { e.stopPropagation(); deleteThread(t.thread_id); }}><Icon name="trash" size={13} /></button>
                            </span>
                        </div>
                    ))}
                </div>
                {usage && (
                    <div className="faint m xs" style={{ paddingTop: 16 }}>
                        {usage.limit == null ? 'Unlimited messages · Elite' : `${usage.used} / ${usage.limit} messages today`}
                        {usage.limit != null && <div className="meter"><i style={{ width: `${Math.min(100, (usage.used / usage.limit) * 100)}%` }} /></div>}
                        {usage.tier === 'free' && <button className="link mt8" onClick={() => events.emit(EVT.UPGRADE_SHOW, { reason: 'Get 50 AI messages a day with Pro.' })}>Get more messages</button>}
                    </div>
                )}
            </div>

            <div className="convo">
                <div className="chead">
                    <button className="ib only-m" aria-label="Conversations" onClick={() => setThreadsOpen((o) => !o)}><Icon name="menu" /></button>
                    <h2>{curThread?.title && curThread.title !== 'New Chat' ? curThread.title : 'Sage'}</h2>
                    <span className="faint small">{online ? 'Knows your watchlist and notes' : 'AI service is unavailable right now'}</span>
                    {cur && msgs.length > 0 && <button className="link" style={{ marginLeft: 'auto' }} onClick={() => deleteThread(cur)}>Delete chat</button>}
                </div>

                <div className="msgs" ref={boxRef} aria-live="polite">
                    {loadingHistory ? <div><span className="spin" /></div> : msgs.length === 0 ? (
                        <div className="welcome rise">
                            <span className="sage">SAGE</span>
                            <h2 className="mt8">Ask about any stock, your watchlist, or a term you don’t know.</h2>
                            <p className="muted">Answers use live prices and your own list. Sage gives general information, not personalised financial advice.</p>
                            {!currentUser && <p className="mt16"><Link className="btn go" to="/?auth=signup">Create a free account</Link></p>}
                        </div>
                    ) : msgs.map((m) => (
                        <div key={m.id} className={`msg ${m.role === 'user' ? 'u' : m.role === 'error' ? 'e' : 'a'}`}>
                            <span className={`who ${m.role === 'user' ? '' : 'sage'}`}>{m.role === 'user' ? 'YOU' : m.role === 'error' ? 'NOTICE' : 'SAGE'}</span>
                            {m.role === 'user' || m.role === 'error' ? <div className="t">{m.text}</div>
                                : m.reveal ? <Reveal text={m.text} symbols={symbols} onTick={scroll} />
                                    : <Prose text={m.text} symbols={symbols} />}
                        </div>
                    ))}
                    {typing && <div className="msg a"><span className="who sage">SAGE</span><span className="typing" aria-label="Sage is typing"><i /><i /><i /></span></div>}
                </div>

                {msgs.length === 0 && (
                    <div className="sugg">
                        {SUGGESTIONS.map((s) => <button key={s.text} className="tag" onClick={() => send(s.message)} disabled={typing}>{s.text}</button>)}
                    </div>
                )}
                <div className="composer">
                    <form onSubmit={(e) => { e.preventDefault(); send(); }}>
                        <textarea ref={inputRef} rows={1} maxLength={4000} value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about a stock, your watchlist or a term" aria-label="Message"
                            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } }} />
                        <button className="btn go" disabled={!input.trim() || typing} aria-label="Send">Send ↵</button>
                    </form>
                    <small>
                        <span>{left != null ? `${left} message${left === 1 ? '' : 's'} left today · ${usage?.tier === 'pro' ? 'Pro' : usage?.tier === 'elite' ? 'Elite' : 'Free'}` : usage ? 'Unlimited · Elite' : ' '}</span>
                        <span>Shift+Enter for a new line · general information, not advice</span>
                    </small>
                </div>
            </div>
        </div>
    );
}
