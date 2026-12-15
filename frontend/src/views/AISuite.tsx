// Research: the six AI tools. Each result is shown as a readable report
// (narrative, key figures, lists, tables, bars) instead of raw JSON.

import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../lib/api';
import { useAuth } from '../lib/auth';
import { useSubscription } from '../lib/subscription';
import { events, EVT } from '../lib/events';
import { notify } from '../lib/notifications';
import { timeAgo } from '../lib/format';
import { Report } from '../components/ui/Report';
import { AI_TOOLS } from './Overview';

type Tool = 'brief' | 'thesis' | 'health' | 'rotation' | 'earnings' | 'portfolio';
const NEEDS_SYMBOL: Tool[] = ['thesis', 'earnings'];
const ABOUT: Record<Tool, string> = {
    brief: 'A short read on your watchlist and the market before the open: movers, index levels, earnings this week and the headline that matters.',
    thesis: 'Bull and bear cases for any company, with the numbers behind each point.',
    health: 'A letter grade for your watchlist based on sector spread, volatility and how closely your stocks move together.',
    rotation: 'Which sectors money is moving into and out of, and what that usually means.',
    earnings: 'Sage reads the latest earnings: growth, margins, guidance and what to watch next.',
    portfolio: 'How exposed your watchlist is, where the risk sits, and what you might rebalance.',
};

export default function AISuite() {
    const { currentUser, authReady } = useAuth();
    const { sub } = useSubscription();
    const [params, setParams] = useSearchParams();
    const tool = ((params.get('tool') as Tool) || 'brief') as Tool;
    const [symbol, setSymbol] = useState((params.get('symbol') || 'AAPL').toUpperCase());
    const [result, setResult] = useState<any>(null);
    const [state, setState] = useState<'idle' | 'loading' | 'ok' | 'locked' | 'error'>('idle');
    const [err, setErr] = useState('');
    const [ranAt, setRanAt] = useState<Date | null>(null);

    const run = async (t: Tool, sym: string, refresh = false) => {
        if (!currentUser) { setState('locked'); return; }
        setState('loading'); setResult(null); setErr('');
        try {
            let d;
            switch (t) {
                case 'brief': d = await api.ai.morningBrief(refresh); break;
                case 'thesis': d = await api.ai.thesis(sym); break;
                case 'health': d = await api.ai.healthScore(refresh); break;
                case 'rotation': d = await api.ai.sectorRotation(refresh); break;
                case 'earnings': d = await api.ai.earningsBreakdown(sym); break;
                case 'portfolio': d = await api.ai.portfolioGuidance(refresh); break;
            }
            setResult(d); setState('ok'); setRanAt(new Date());
        } catch (e: any) {
            if (e?.status === 403) { setState('locked'); }
            else { setErr(e?.body?.error || e?.message || 'Request failed'); setState('error'); }
        }
    };

    useEffect(() => {
        if (!authReady) return;
        const s = params.get('symbol');
        if (s) setSymbol(s.toUpperCase());
        if (!NEEDS_SYMBOL.includes(tool) || s) run(tool, (s || symbol).toUpperCase());
        else { setState('idle'); setResult(null); }
    }, [tool, currentUser, authReady]); // eslint-disable-line react-hooks/exhaustive-deps

    const pick = (t: Tool) => setParams(NEEDS_SYMBOL.includes(t) ? { tool: t, symbol } : { tool: t });
    const label = AI_TOOLS.find((t) => t.tab === tool)?.label || 'Research';
    const paid = sub?.tier === 'pro' || sub?.tier === 'elite';

    return (
        <div className="view">
            <div className="wrap">
                <div className="page-head rise">
                    <div><h1>Research</h1><div className="sub">SIX AI TOOLS · {paid ? `${sub?.tier?.toUpperCase()} PLAN` : 'PRO AND ELITE'}</div></div>
                </div>
                <div className="research">
                    <nav aria-label="Research tools">
                        <div className="tools">
                            {AI_TOOLS.map((t, i) => (
                                <button key={t.tab} className={`tool ${tool === t.tab ? 'on' : ''}`} onClick={() => pick(t.tab as Tool)} aria-current={tool === t.tab}>
                                    <span className="n">0{i + 1}</span><span><b>{t.label}</b><span className="d">{t.desc}</span></span><span className="arr">→</span>
                                </button>
                            ))}
                        </div>
                    </nav>
                    <section>
                        <div className="sh" style={{ paddingTop: 0 }}>
                            <h2 style={{ fontSize: 30, fontWeight: 900 }}>{label}</h2><span className="sage">Sage</span>
                            <span className="r faint m xs">{ranAt && state === 'ok' ? `Run ${timeAgo(ranAt.toISOString())}` : ''}</span>
                        </div>
                        <p className="muted mt16" style={{ maxWidth: 720 }}>{ABOUT[tool]}</p>
                        <form className="row mt16" onSubmit={(e) => { e.preventDefault(); setParams(NEEDS_SYMBOL.includes(tool) ? { tool, symbol } : { tool }); run(tool, symbol, true); }}>
                            {NEEDS_SYMBOL.includes(tool) && (
                                <label className="f" style={{ width: 160 }}>Symbol<input className="input" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} placeholder="AAPL" /></label>
                            )}
                            <button className="btn go" disabled={state === 'loading' || (NEEDS_SYMBOL.includes(tool) && !symbol.trim())}>
                                {state === 'loading' ? <><span className="spin" /> Working…</> : state === 'ok' ? 'Run again' : `Run ${label.toLowerCase()}`}
                            </button>
                            {state === 'ok' && result && (
                                <button type="button" className="link" onClick={() => { navigator.clipboard?.writeText(JSON.stringify(result, null, 2)).then(() => notify('Copied the raw result', 'success')).catch(() => {}); }}>Copy data</button>
                            )}
                        </form>

                        {state === 'loading' && <div className="mt24"><div className="skel" style={{ height: 22, width: '88%' }} /><div className="skel mt8" style={{ height: 22, width: '72%' }} /><div className="skel mt24" style={{ height: 140 }} /></div>}
                        {state === 'locked' && (
                            <div className="lock mt24">
                                <b>{currentUser ? 'Research tools are part of Pro and Elite.' : 'Sign in to use the research tools.'}</b>
                                <p>{currentUser ? 'Start a 7-day free trial to unlock the morning brief, thesis builder, health score, sector rotation, earnings breakdowns and portfolio guidance.' : 'Create a free account, then try Pro free for 7 days.'}</p>
                                {currentUser
                                    ? <button className="btn go" onClick={() => events.emit(EVT.UPGRADE_SHOW, { reason: 'Unlock all six research tools.' })}>See plans</button>
                                    : <Link className="btn go" to="/?auth=signup">Create an account</Link>}
                            </div>
                        )}
                        {state === 'error' && <p className="err mt24">{err}{/watchlist is empty/i.test(err) && <> <Link className="link" to="/app/watchlist">Add stocks</Link></>}</p>}
                        {state === 'idle' && NEEDS_SYMBOL.includes(tool) && <p className="faint mt24">Enter a symbol and run.</p>}
                        {state === 'ok' && <div className="rise"><Report data={result} /></div>}
                        <p className="faint m xs mt32">General information, not personalised financial advice.</p>
                    </section>
                </div>
            </div>
        </div>
    );
}
