// Plans sheet. Opens on the `upgrade:show` event (from any locked feature or
// the account menu) and starts Stripe checkout without leaving the app.

import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { events, EVT } from '../../lib/events';
import { useAuth } from '../../lib/auth';
import { useSubscription } from '../../lib/subscription';
import { PLANS, startCheckout } from '../../lib/plans';
import { Seg } from '../ui/Seg';

export function UpgradeModal() {
    const navigate = useNavigate();
    const { currentUser } = useAuth();
    const { sub } = useSubscription();
    const [open, setOpen] = useState(false);
    const [reason, setReason] = useState('');
    const [cycle, setCycle] = useState<'monthly' | 'yearly'>('yearly');
    const [busy, setBusy] = useState<string | null>(null);
    const [error, setError] = useState('');

    useEffect(() => {
        const a = events.on<{ reason?: string }>(EVT.UPGRADE_SHOW, (p) => { setReason(p?.reason || ''); setError(''); setOpen(true); });
        const b = events.on(EVT.UPGRADE_HIDE, () => setOpen(false));
        return () => { a(); b(); };
    }, []);

    useEffect(() => {
        if (!open) return;
        const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
        window.addEventListener('keydown', k);
        return () => window.removeEventListener('keydown', k);
    }, [open]);

    if (!open) return null;
    const tier = sub?.tier || 'free';

    const choose = async (id: string) => {
        const plan = PLANS.find((p) => p.id === id)!;
        if (!currentUser) { setOpen(false); navigate('/?auth=signup'); return; }
        setBusy(id);
        setError('');
        const err = await startCheckout(plan, cycle, tier);
        if (err) setError(err);
        setBusy(null);
    };

    return (
        <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
            <div className="sheet ai" role="dialog" aria-label="Plans" style={{ maxWidth: 980 }}>
                <div className="hd">
                    <h2>Plans</h2>
                    <Seg label="Billing cycle" value={cycle} onChange={setCycle} options={[{ value: 'monthly', label: 'Monthly' }, { value: 'yearly', label: 'Annual · save 31%' }]} />
                    <button className="btn sm" style={{ marginLeft: 'auto' }} onClick={() => setOpen(false)}>Close</button>
                </div>
                {reason && <p style={{ padding: '14px 24px 0' }}><mark>{reason}</mark></p>}
                {error && <p className="err" style={{ padding: '10px 24px 0' }}>{error}</p>}
                <div className="pgrid">
                    {PLANS.map((p) => {
                        const isCur = tier === p.id;
                        const price = cycle === 'yearly' && p.yearly ? (p.yearly / 12).toFixed(2) : String(p.monthly);
                        return (
                            <div key={p.id} className={`pcard ${p.id === 'pro' ? 'rec' : ''}`}>
                                <div className="row" style={{ justifyContent: 'space-between' }}>
                                    <h2>{p.label}</h2>
                                    {isCur && <span className="m xs" style={{ fontWeight: 700 }}>{sub?.status === 'trialing' ? 'YOUR TRIAL' : 'CURRENT'}</span>}
                                </div>
                                <div className="price num">${price}<span style={{ font: '400 14px var(--f)', opacity: .7 }}> / mo</span></div>
                                <small className="faint">{cycle === 'yearly' && p.yearly ? `$${p.yearly} billed yearly` : p.tagline}</small>
                                <ul>{p.features.map((f) => <li key={f.text} className={f.included ? '' : 'x'}>{f.text}</li>)}</ul>
                                <button className={`btn sm ${p.id === 'elite' ? 'go' : ''}`} style={{ marginTop: 'auto' }} disabled={busy !== null} onClick={() => choose(p.id)}>
                                    {busy === p.id ? <span className="spin" /> : isCur ? (p.id === 'free' ? 'Current plan' : 'Manage billing') : p.id === 'free' ? (tier === 'free' ? 'Current plan' : 'Downgrade in billing') : p.id === 'pro' ? 'Start 7-day trial' : 'Upgrade to Elite'}
                                </button>
                            </div>
                        );
                    })}
                </div>
            </div>
        </div>
    );
}
