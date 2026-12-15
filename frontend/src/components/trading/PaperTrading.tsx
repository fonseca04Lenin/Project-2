// Paper trading: $100k virtual account. Value band with history chart,
// order ticket (market or limit, with a live quote and cost preview),
// positions with one-click sell, pending orders you can cancel, trade
// ledger, performance analytics and account reset.

import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../../lib/api';
import { useAuth } from '../../lib/auth';
import { events, EVT } from '../../lib/events';
import { notify } from '../../lib/notifications';
import { fmt, num, pct, shortDate, timeAgo, usd } from '../../lib/format';
import { Ticker } from '../ui/Ticker';
import { Seg } from '../ui/Seg';

function HistoryChart({ points }: { points: { v: number; t: string }[] }) {
    const ref = useRef<SVGSVGElement>(null);
    const [w, setW] = useState(600);
    useEffect(() => {
        const el = ref.current;
        if (!el) return;
        const ro = new ResizeObserver(() => setW(el.clientWidth || 600));
        ro.observe(el);
        return () => ro.disconnect();
    }, []);
    const H = 160;
    if (points.length < 2) return <svg ref={ref} className="chart" height={H}><text x="0" y={H / 2} fill="#07120b" fontSize="13" fontFamily="JetBrains Mono, monospace">Your value history appears after your first trades.</text></svg>;
    const vs = points.map((p) => p.v);
    const mn = Math.min(...vs), mx = Math.max(...vs), r = mx - mn || 1;
    const d = points.map((p, i) => `${i ? 'L' : 'M'}${((i / (points.length - 1)) * (w - 2) + 1).toFixed(1)},${(8 + (1 - (p.v - mn) / r) * (H - 16)).toFixed(1)}`).join('');
    return <svg ref={ref} className="chart" height={H} role="img" aria-label="Account value over time"><path d={d} fill="none" stroke="#07120b" strokeWidth="2.5" strokeLinejoin="round" /></svg>;
}

export default function PaperTrading() {
    const { currentUser } = useAuth();
    const [params, setParams] = useSearchParams();
    const [pf, setPf] = useState<any>(null);
    const [orders, setOrders] = useState<any[]>([]);
    const [trades, setTrades] = useState<any[]>([]);
    const [stats, setStats] = useState<any>(null);
    const [history, setHistory] = useState<any[]>([]);
    const [loading, setLoading] = useState(true);
    const [tab, setTab] = useState<'positions' | 'orders' | 'trades'>('positions');
    const [form, setForm] = useState({ symbol: (params.get('symbol') || '').toUpperCase(), side: 'buy' as 'buy' | 'sell', qty: '1', type: 'market' as 'market' | 'limit', limit: '' });
    const [quote, setQuote] = useState<{ sym: string; price: number | null; name?: string } | null>(null);
    const [busy, setBusy] = useState(false);
    const [confirmReset, setConfirmReset] = useState(false);
    const symRef = useRef<HTMLInputElement>(null);

    const refresh = useCallback(async () => {
        try {
            const [p, o, t, a, h] = await Promise.allSettled([
                api.paperTrading.portfolio(), api.paperTrading.orders({ limit: 50 }), api.paperTrading.trades(50), api.paperTrading.analytics(), api.paperTrading.history(120),
            ]);
            if (p.status === 'fulfilled') setPf(p.value);
            if (o.status === 'fulfilled') setOrders(Array.isArray(o.value) ? o.value : []);
            if (t.status === 'fulfilled') setTrades(Array.isArray(t.value) ? t.value : []);
            if (a.status === 'fulfilled') setStats(a.value);
            if (h.status === 'fulfilled') setHistory(Array.isArray(h.value) ? h.value : []);
        } finally { setLoading(false); }
    }, []);

    useEffect(() => { if (currentUser) refresh(); else setLoading(false); }, [currentUser, refresh]);

    // prefill from other screens
    useEffect(() => events.on<{ symbol?: string; side?: 'buy' | 'sell' }>(EVT.PT_PREFILL, (p) => {
        if (p?.symbol) setForm((f) => ({ ...f, symbol: p.symbol!.toUpperCase(), side: p.side || f.side }));
    }), []);
    useEffect(() => { if (params.get('symbol')) { params.delete('symbol'); setParams(params, { replace: true }); } }, []); // eslint-disable-line react-hooks/exhaustive-deps

    // live quote for the ticket
    useEffect(() => {
        const s = form.symbol.trim();
        if (!s) { setQuote(null); return; }
        const t = setTimeout(() => {
            api.stocks.company(s).then((d: any) => setQuote({ sym: s, price: num(d.price), name: d.name })).catch(() => setQuote({ sym: s, price: null }));
        }, 350);
        return () => clearTimeout(t);
    }, [form.symbol]);

    const points = useMemo(() => history
        .map((h) => ({ v: num(h.total_value) ?? NaN, t: String(h.date || h.timestamp || '') }))
        .filter((p) => Number.isFinite(p.v))
        .sort((a, b) => a.t.localeCompare(b.t)), [history]);

    if (!currentUser) {
        return <div className="view"><div className="wrap"><div className="page-head"><h1>Paper trading</h1></div>
            <p className="empty"><b>Practise with $100,000 of virtual cash</b>Sign in to place market and limit orders, track positions and see how your strategy would have done. <Link className="link" to="/?auth=signup">Create a free account</Link></p></div></div>;
    }

    const qty = parseFloat(form.qty) || 0;
    const px = form.type === 'limit' ? parseFloat(form.limit) || null : quote?.price ?? null;
    const est = px != null ? qty * px : null;
    const held = (pf?.positions || []).find((p: any) => p.symbol === form.symbol.trim().toUpperCase());
    const total = num(pf?.total_value);
    const ret = num(pf?.total_return);
    const retPct = num(pf?.total_return_pct);
    const pending = orders.filter((o) => o.status === 'pending');

    const place = async (e: FormEvent) => {
        e.preventDefault();
        if (!form.symbol.trim() || !(qty > 0)) return;
        if (form.type === 'limit' && !(parseFloat(form.limit) > 0)) { notify('Enter a limit price', 'error'); return; }
        setBusy(true);
        try {
            const r = await api.paperTrading.placeOrder({ symbol: form.symbol.trim().toUpperCase(), side: form.side, quantity: qty, order_type: form.type, limit_price: form.type === 'limit' ? parseFloat(form.limit) : undefined });
            notify(r.message || 'Order placed', 'success');
            await refresh();
        } catch (err: any) { notify(err?.message || 'Order failed', 'error'); }
        setBusy(false);
    };

    const cancel = async (id: string) => {
        try { const r = await api.paperTrading.cancelOrder(id); notify(r.message || 'Order cancelled', 'success'); refresh(); }
        catch (e: any) { notify(e?.message || 'Could not cancel', 'error'); }
    };

    const reset = async () => {
        setBusy(true);
        try { await api.paperTrading.reset(); notify('Account reset to $100,000', 'success'); await refresh(); }
        catch (e: any) { notify(e?.message || 'Reset failed', 'error'); }
        setBusy(false); setConfirmReset(false);
    };

    const sellAll = (p: any) => { setForm((f) => ({ ...f, symbol: p.symbol, side: 'sell', qty: String(p.shares), type: 'market' })); symRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }); };

    return (
        <div className="view">
            <section className={`band ${(ret ?? 0) < 0 ? 'dn' : ''}`}>
                <div className="wrap">
                    <div className="greet"><h1>Paper trading</h1><p>Virtual money, real prices. Started with {usd(num(pf?.initial_balance) ?? 100000, 0)}.</p></div>
                    <div className="bandgrid">
                        <div>
                            <div className="huge num">{loading ? '—' : <Ticker value={usd(total)} />}</div>
                            <div className="chg mt8">{ret != null ? `${ret >= 0 ? '▲' : '▼'} ${usd(Math.abs(ret))} (${pct(retPct)}) all time` : ''}</div>
                        </div>
                        <HistoryChart points={points} />
                    </div>
                    <div className="idx mt16">
                        <button className="on" tabIndex={-1}><span className="nm">Cash</span><span className="px num">{usd(num(pf?.cash_balance))}</span></button>
                        <button className="on" tabIndex={-1}><span className="nm">Invested</span><span className="px num">{usd(num(pf?.positions_value))}</span></button>
                        <button className="on" tabIndex={-1}><span className="nm">Open P/L</span><span className="px num">{usd(num(pf?.unrealized_pnl))}</span></button>
                    </div>
                </div>
            </section>

            <div className="wrap">
                <div className="two">
                    <div>
                        <div className="tabsline mt24"><Seg big label="Account" value={tab} onChange={setTab} options={[
                            { value: 'positions', label: <>Positions<sup>{pf?.positions?.length || 0}</sup></> },
                            { value: 'orders', label: <>Orders<sup>{pending.length || orders.length}</sup></> },
                            { value: 'trades', label: <>Trades<sup>{trades.length}</sup></> },
                        ]} /></div>
                        {tab === 'positions' && (pf?.positions?.length ? (
                            <div className="scroll"><table>
                                <thead><tr><th>Name</th><th className="n">Shares</th><th className="n hide-s">Avg cost</th><th className="n">Price</th><th className="n">Value</th><th className="n">P/L</th><th /></tr></thead>
                                <tbody>{pf.positions.map((p: any) => (
                                    <tr key={p.symbol}>
                                        <td><Link to={`/stock/${p.symbol}`} style={{ textDecoration: 'none' }}><div className="cell2"><span className="sym">{p.symbol}</span><small>{p.company_name}</small></div></Link></td>
                                        <td className="n num">{fmt(+p.shares, +p.shares % 1 ? 2 : 0)}</td>
                                        <td className="n num hide-s">{usd(num(p.avg_cost))}</td>
                                        <td className="n num">{usd(num(p.current_price))}</td>
                                        <td className="n num">{usd(num(p.market_value))}</td>
                                        <td className="n"><span className={`blk ${(p.unrealized_pnl ?? 0) >= 0 ? 'up' : 'down'}`}>{pct(num(p.unrealized_pnl_pct))}</span><br /><small className="m faint">{usd(num(p.unrealized_pnl))}</small></td>
                                        <td><button className="btn xs" onClick={() => sellAll(p)}>Sell</button></td>
                                    </tr>
                                ))}</tbody>
                            </table></div>
                        ) : <p className="empty">{loading ? <span className="spin" /> : <><b>No positions yet</b>Use the order ticket to buy your first stock.</>}</p>)}
                        {tab === 'orders' && (orders.length ? (
                            <div className="scroll"><table>
                                <thead><tr><th>When</th><th>Order</th><th className="n">Qty</th><th className="n">Price</th><th>Status</th><th /></tr></thead>
                                <tbody>{orders.map((o: any) => (
                                    <tr key={o.id || o.order_id}>
                                        <td className="m small">{timeAgo(o.created_at)}</td>
                                        <td><b className={o.side === 'buy' ? 'up' : 'down'}>{String(o.side).toUpperCase()}</b> <span className="sym">{o.symbol}</span> <span className="faint small">{o.order_type}</span></td>
                                        <td className="n num">{o.quantity}</td>
                                        <td className="n num">{usd(num(o.fill_price ?? o.limit_price))}</td>
                                        <td><span className={`m xs ${o.status === 'filled' ? 'up' : o.status === 'pending' ? 'ai' : 'faint'}`}>{String(o.status).toUpperCase()}</span></td>
                                        <td>{o.status === 'pending' && <button className="btn xs danger" onClick={() => cancel(o.id || o.order_id)}>Cancel</button>}</td>
                                    </tr>
                                ))}</tbody>
                            </table></div>
                        ) : <p className="empty">No orders yet.</p>)}
                        {tab === 'trades' && (trades.length ? (
                            <div className="scroll"><table>
                                <thead><tr><th>Date</th><th>Trade</th><th className="n">Qty</th><th className="n">Price</th><th className="n">Total</th><th className="n">Realised</th></tr></thead>
                                <tbody>{trades.map((t: any, i: number) => (
                                    <tr key={t.id || i}>
                                        <td className="m small">{shortDate(t.timestamp)}</td>
                                        <td><b className={t.side === 'buy' ? 'up' : 'down'}>{String(t.side).toUpperCase()}</b> <span className="sym">{t.symbol}</span></td>
                                        <td className="n num">{t.quantity}</td>
                                        <td className="n num">{usd(num(t.price))}</td>
                                        <td className="n num">{usd(num(t.total_value))}</td>
                                        <td className={`n num ${(t.realized_pnl ?? 0) >= 0 ? 'up' : 'down'}`}>{t.side === 'sell' ? usd(num(t.realized_pnl)) : '—'}</td>
                                    </tr>
                                ))}</tbody>
                            </table></div>
                        ) : <p className="empty">No trades yet.</p>)}

                        {stats && (
                            <>
                                <div className="sh mt24"><h2>Performance</h2></div>
                                <div className="ledger">
                                    <div><span>Trades</span><i /><b>{stats.total_trades ?? 0}</b></div>
                                    <div><span>Win rate</span><i /><b>{stats.total_sells ? `${fmt(+stats.win_rate, 0)}%` : '—'}</b></div>
                                    <div><span>Realised P/L</span><i /><b className={(stats.realized_pnl ?? 0) >= 0 ? 'up' : 'down'}>{usd(num(stats.realized_pnl))}</b></div>
                                    <div><span>Average win</span><i /><b className="up">{usd(num(stats.avg_win))}</b></div>
                                    <div><span>Average loss</span><i /><b className="down">{usd(num(stats.avg_loss))}</b></div>
                                    <div><span>Best trade</span><i /><b>{stats.best_trade ? `${stats.best_trade.symbol} ${usd(num(stats.best_trade.realized_pnl))}` : '—'}</b></div>
                                </div>
                            </>
                        )}
                        <button className="link mt24" onClick={() => setConfirmReset(true)}>Reset account to $100,000</button>
                    </div>

                    <div>
                        <div className="sh mt24"><h2>Order ticket</h2><span className="r faint m xs">{quote?.price != null ? `${quote.sym} ${usd(quote.price)}` : ''}</span></div>
                        <form className="ticket mt16" onSubmit={place}>
                            <div className="sidepick" role="group" aria-label="Side">
                                <button type="button" className={`buy ${form.side === 'buy' ? 'on' : ''}`} aria-pressed={form.side === 'buy'} onClick={() => setForm({ ...form, side: 'buy' })}>Buy</button>
                                <button type="button" className={`sell ${form.side === 'sell' ? 'on' : ''}`} aria-pressed={form.side === 'sell'} onClick={() => setForm({ ...form, side: 'sell' })}>Sell</button>
                            </div>
                            <label className="f">Symbol<input ref={symRef} className="input" value={form.symbol} onChange={(e) => setForm({ ...form, symbol: e.target.value.toUpperCase() })} placeholder="AAPL" autoComplete="off" /></label>
                            {quote?.name && <span className="faint small" style={{ marginTop: -8 }}>{quote.name}{held ? ` · you hold ${fmt(+held.shares, +held.shares % 1 ? 2 : 0)}` : ''}</span>}
                            <div className="halves" style={{ gap: '0 16px' }}>
                                <label className="f">Shares<input className="input num" type="number" min="0" step="any" value={form.qty} onChange={(e) => setForm({ ...form, qty: e.target.value })} /></label>
                                <label className="f">Order type<select className="input" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value as 'market' | 'limit' })}><option value="market">Market</option><option value="limit">Limit</option></select></label>
                            </div>
                            {form.type === 'limit' && <label className="f">Limit price ($)<input className="input num" type="number" min="0" step="0.01" value={form.limit} onChange={(e) => setForm({ ...form, limit: e.target.value })} placeholder={quote?.price != null ? fmt(quote.price) : ''} /></label>}
                            <div className="ledger one">
                                <div><span>Estimated {form.side === 'buy' ? 'cost' : 'proceeds'}</span><i /><b>{usd(est)}</b></div>
                                <div><span>Cash after</span><i /><b>{est != null && pf ? usd((num(pf.cash_balance) ?? 0) + (form.side === 'buy' ? -est : est)) : '—'}</b></div>
                            </div>
                            <button className={`btn full ${form.side === 'buy' ? 'go' : 'danger'}`} disabled={busy || !form.symbol.trim() || !(qty > 0)}>
                                {busy ? <span className="spin" /> : `${form.side === 'buy' ? 'Buy' : 'Sell'} ${qty || ''} ${form.symbol || ''}`.trim()}
                            </button>
                            <p className="faint xs">Market orders fill at the current price. Limit orders wait until the price reaches your limit.</p>
                        </form>
                    </div>
                </div>
            </div>

            {confirmReset && (
                <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget) setConfirmReset(false); }}>
                    <div className="sheet stop" role="alertdialog" aria-label="Reset paper account" style={{ maxWidth: 480 }}>
                        <div className="hd"><h2>Reset your paper account?</h2></div>
                        <div className="bd">
                            <p className="muted">All positions, orders, trades and history are deleted and you start again with $100,000. This can’t be undone.</p>
                            <div className="row mt24"><button className="btn danger" onClick={reset} disabled={busy}>{busy ? <span className="spin" /> : 'Reset account'}</button><button className="link" onClick={() => setConfirmReset(false)}>Keep my account</button></div>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
