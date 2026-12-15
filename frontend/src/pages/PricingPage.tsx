// Public pricing page: plans, monthly or annual billing, Stripe checkout or
// billing portal, and FAQ.

import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../lib/auth';
import { billing } from '../lib/api';
import { PLANS, Plan, startCheckout } from '../lib/plans';
import { Seg } from '../components/ui/Seg';
import { Logo } from '../components/ui/Icon';

const FAQS = [
    { q: 'Can I cancel anytime?', a: 'Yes. Cancel from the billing portal in one click. You keep access until the end of the billing period.' },
    { q: 'What happens after the 7-day trial?', a: 'Your card is charged when the trial ends. We send a reminder 24 hours before. Cancel before then and you won’t be charged.' },
    { q: 'Do the daily AI message limits reset?', a: 'Every day at midnight UTC. Free gets 5 messages, Pro gets 50, and Elite has no limit.' },
    { q: 'Is my payment secure?', a: 'Payments are processed by Stripe, which is PCI-DSS Level 1 certified. We never see or store your card details.' },
    { q: 'Can I switch plans?', a: 'Yes, upgrade or downgrade at any time. Prorated credit is applied automatically.' },
];

export default function PricingPage() {
    const { currentUser } = useAuth();
    const navigate = useNavigate();
    const [cycle, setCycle] = useState<'monthly' | 'yearly'>('yearly');
    const [tier, setTier] = useState<string | undefined>();
    const [busy, setBusy] = useState<string | null>(null);
    const [error, setError] = useState('');
    const [open, setOpen] = useState<number | null>(0);

    useEffect(() => {
        if (!currentUser) return;
        const success = window.location.search.includes('checkout=success');
        if (success) window.history.replaceState({}, document.title, window.location.pathname);
        (success ? currentUser.getIdToken(true) : Promise.resolve(''))
            .then(() => billing.subscription())
            .then((d) => setTier(d.tier || 'free'))
            .catch(() => {});
    }, [currentUser]);

    const choose = async (p: Plan) => {
        if (!currentUser) { navigate(p.id === 'free' ? '/?auth=signup' : '/?auth=signup&redirect=pricing'); return; }
        if (p.id === 'free' && (tier === 'free' || !tier)) { navigate('/app/overview'); return; }
        setBusy(p.id); setError('');
        const err = await startCheckout(p, cycle, tier);
        if (err) setError(err);
        setBusy(null);
    };

    return (
        <div>
            <div className="wrap">
                <header className="lhead">
                    <Link className="brand" to="/"><Logo /><span>STOCK<i>SAGE</i></span></Link>
                    <div className="r">{currentUser ? <Link className="btn sm go" to="/app/overview">Open the app</Link> : <Link className="btn sm" to="/?auth=signin">Sign in</Link>}</div>
                </header>
                <div className="page-head rise">
                    <h1 style={{ fontSize: 'clamp(40px, 7vw, 92px)', fontWeight: 900 }}>Research that<br />pays for itself.</h1>
                </div>
                <div className="row" style={{ justifyContent: 'space-between' }}>
                    <p className="muted" style={{ fontSize: 17, maxWidth: 560 }}>Live market data, AI analysis and portfolio tools. Start free; try Pro for 7 days.</p>
                    <Seg label="Billing cycle" value={cycle} onChange={setCycle} options={[{ value: 'monthly', label: 'Monthly' }, { value: 'yearly', label: 'Annual · save 31%' }]} />
                </div>
                {error && <p className="err mt16">{error}</p>}
                <div className="pgrid mt24" style={{ borderTop: '1.5px solid var(--ink)', borderBottom: '1px solid var(--line)' }}>
                    {PLANS.map((p) => {
                        const isCur = tier === p.id;
                        const price = cycle === 'yearly' && p.yearly ? (p.yearly / 12).toFixed(2) : String(p.monthly);
                        return (
                            <div key={p.id} className={`pcard ${p.id === 'pro' ? 'rec' : ''}`}>
                                <div className="row" style={{ justifyContent: 'space-between' }}><h2>{p.label}</h2>{isCur && <span className="m xs" style={{ fontWeight: 700 }}>CURRENT</span>}{!isCur && p.id === 'pro' && <span className="m xs" style={{ fontWeight: 700 }}>RECOMMENDED</span>}</div>
                                <div className="price num">${price}<span style={{ font: '400 14px var(--f)', opacity: .7 }}>{p.monthly ? ' / mo' : ' forever'}</span></div>
                                <small className="faint">{cycle === 'yearly' && p.yearly ? `$${p.yearly} billed yearly` : p.tagline}</small>
                                <ul>{p.features.map((f) => <li key={f.text} className={f.included ? '' : 'x'}>{f.text}</li>)}</ul>
                                <button className={`btn ${p.id === 'elite' ? 'go' : ''}`} style={{ marginTop: 'auto' }} disabled={busy !== null} onClick={() => choose(p)}>
                                    {busy === p.id ? <span className="spin" /> : isCur && p.id !== 'free' ? 'Manage subscription' : p.id === 'free' ? 'Get started' : p.id === 'pro' ? 'Start 7-day free trial' : 'Go Elite'}
                                </button>
                            </div>
                        );
                    })}
                </div>
                <div className="two mt32">
                    <h2 style={{ fontSize: 36, fontWeight: 900 }}>Questions</h2>
                    <div>
                        {FAQS.map((f, i) => (
                            <div key={f.q} className="faq">
                                <button onClick={() => setOpen(open === i ? null : i)} aria-expanded={open === i}>{f.q}<span className="m">{open === i ? '–' : '+'}</span></button>
                                {open === i && <p className="rise">{f.a}</p>}
                            </div>
                        ))}
                    </div>
                </div>
                <p className="faint xs m" style={{ padding: '48px 0' }}>Prices in USD. General information, not personalised financial advice.</p>
            </div>
        </div>
    );
}
