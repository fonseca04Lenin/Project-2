// Public landing page with sign in, sign up, password reset, Google sign-in
// (with a username step for new Google users) and guest mode.

import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { firebase, firebaseAuth } from '../lib/firebase';
import { serverLogin, serverRegister, serverSetUsername, useAuth } from '../lib/auth';
import { useIndices } from '../lib/indices';
import { arrow, fmt, pct } from '../lib/format';
import { Logo } from '../components/ui/Icon';
import { Ticker } from '../components/ui/Ticker';

type Mode = 'signin' | 'signup' | 'forgot' | 'username';

function authMessage(err: any): string {
    switch (err?.code) {
        case 'auth/invalid-login-credentials':
        case 'auth/invalid-credential': return 'Wrong email or password. If you signed up with Google, use “Continue with Google”.';
        case 'auth/user-not-found': return 'No account with this email. Create one instead.';
        case 'auth/wrong-password': return 'Incorrect password.';
        case 'auth/invalid-email': return 'Enter a valid email address.';
        case 'auth/email-already-in-use': return 'This email is already registered. Sign in instead.';
        case 'auth/weak-password': return 'Choose a stronger password (at least 6 characters).';
        case 'auth/too-many-requests': return 'Too many attempts. Try again in a few minutes.';
        case 'auth/popup-closed-by-user': return 'Sign-in was cancelled.';
        case 'auth/popup-blocked': return 'Your browser blocked the sign-in window. Allow pop-ups and try again.';
        case 'auth/account-exists-with-different-credential': return 'An account already exists with this email using a different sign-in method.';
        default: return err?.message || 'Something went wrong. Please try again.';
    }
}

function AuthSheet({ mode, setMode, onClose, onDone }: { mode: Mode; setMode: (m: Mode) => void; onClose: () => void; onDone: () => void }) {
    const [f, setF] = useState({ name: '', email: '', password: '', username: '' });
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [info, setInfo] = useState('');
    const [pendingToken, setPendingToken] = useState<string | null>(null);

    useEffect(() => { setError(''); setInfo(''); }, [mode]);
    useEffect(() => {
        const k = (e: KeyboardEvent) => { if (e.key === 'Escape' && mode !== 'username') onClose(); };
        window.addEventListener('keydown', k);
        return () => window.removeEventListener('keydown', k);
    }, [mode, onClose]);

    const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => { setF({ ...f, [k]: e.target.value }); setError(''); };

    const submit = async (e: FormEvent) => {
        e.preventDefault();
        if (!firebaseAuth) { setError('Sign-in is unavailable. Refresh the page.'); return; }
        setBusy(true); setError('');
        try {
            if (mode === 'signup') {
                if (!f.name.trim()) throw new Error('Enter your name');
                if (f.password.length < 6) throw new Error('Password must be at least 6 characters');
                const cred = await firebaseAuth.createUserWithEmailAndPassword(f.email.trim(), f.password);
                await cred.user?.updateProfile({ displayName: f.name.trim() });
                const token = await cred.user!.getIdToken();
                const r = await serverRegister(f.name.trim(), f.email.trim(), token);
                if (!r.ok) throw new Error(r.error || 'Registration failed');
                onDone();
            } else if (mode === 'signin') {
                const cred = await firebaseAuth.signInWithEmailAndPassword(f.email.trim(), f.password);
                const r = await serverLogin(await cred.user!.getIdToken(), false);
                if (!r.ok) throw new Error(r.error || 'Sign-in failed');
                onDone();
            } else if (mode === 'forgot') {
                await firebaseAuth.sendPasswordResetEmail(f.email.trim());
                setInfo(`If an account exists for ${f.email.trim()}, a reset link is on its way. Check your inbox.`);
            } else if (mode === 'username') {
                const u = f.username.trim();
                if (u.length < 3 || u.length > 20) throw new Error('Usernames are 3 to 20 characters');
                const r = await serverSetUsername(pendingToken!, u);
                if (!r.ok) throw new Error(r.error || 'Could not set username');
                onDone();
            }
        } catch (err: any) { setError(authMessage(err)); }
        setBusy(false);
    };

    const google = async () => {
        if (!firebaseAuth) { setError('Sign-in is unavailable. Refresh the page.'); return; }
        setBusy(true); setError('');
        try {
            const provider = new firebase.auth.GoogleAuthProvider();
            provider.addScope('email'); provider.addScope('profile');
            const res = await firebaseAuth.signInWithPopup(provider);
            const token = await res.user!.getIdToken();
            const r = await serverLogin(token, true);
            if (!r.ok) throw new Error(r.error || 'Google sign-in failed');
            if (r.needsUsername) { setPendingToken(token); setMode('username'); setBusy(false); return; }
            onDone();
        } catch (err: any) { setError(authMessage(err)); }
        setBusy(false);
    };

    const titles: Record<Mode, string> = { signin: 'Sign in', signup: 'Create account', forgot: 'Reset password', username: 'Pick a username' };

    return (
        <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget && mode !== 'username') onClose(); }}>
            <div className="sheet" role="dialog" aria-label={titles[mode]} style={{ maxWidth: 460 }}>
                <div className="hd">
                    <h2>{titles[mode]}</h2>
                    {mode !== 'username' && <button className="btn sm" style={{ marginLeft: 'auto' }} onClick={onClose}>Close</button>}
                </div>
                <form className="bd" onSubmit={submit} style={{ display: 'grid', gap: 16 }}>
                    {(mode === 'signin' || mode === 'signup') && (
                        <div className="row" style={{ gap: 18 }}>
                            <button type="button" className={`link ${mode === 'signin' ? '' : 'faint'}`} style={{ textDecoration: mode === 'signin' ? undefined : 'none' }} onClick={() => setMode('signin')}>Sign in</button>
                            <button type="button" className={`link ${mode === 'signup' ? '' : 'faint'}`} style={{ textDecoration: mode === 'signup' ? undefined : 'none' }} onClick={() => setMode('signup')}>Create account</button>
                        </div>
                    )}
                    {mode === 'username' && <p className="muted">Welcome! Choose a username to finish setting up your account.</p>}
                    {mode === 'forgot' && <p className="muted">Enter the email you signed up with and we’ll send a reset link.</p>}
                    {mode === 'signup' && <label className="f">Full name<input className="input" name="name" autoComplete="name" value={f.name} onChange={set('name')} required /></label>}
                    {mode !== 'username' && <label className="f">Email<input className="input" type="email" name="email" autoComplete="email" value={f.email} onChange={set('email')} required /></label>}
                    {(mode === 'signin' || mode === 'signup') && (
                        <label className="f">Password<input className="input" type="password" name="password" autoComplete={mode === 'signup' ? 'new-password' : 'current-password'} minLength={6} value={f.password} onChange={set('password')} required /></label>
                    )}
                    {mode === 'username' && <label className="f">Username<input className="input" name="username" value={f.username} onChange={set('username')} minLength={3} maxLength={20} required autoFocus /></label>}
                    {error && <p className="err" role="alert">{error}</p>}
                    {info && <p className="up" role="status">{info}</p>}
                    <button className="btn go full" disabled={busy}>{busy ? <span className="spin" /> : mode === 'forgot' ? 'Send reset link' : mode === 'username' ? 'Finish' : titles[mode]}</button>
                    {mode === 'signin' && <button type="button" className="link" style={{ justifySelf: 'start' }} onClick={() => setMode('forgot')}>Forgot your password?</button>}
                    {mode === 'forgot' && <button type="button" className="link" style={{ justifySelf: 'start' }} onClick={() => setMode('signin')}>Back to sign in</button>}
                    {(mode === 'signin' || mode === 'signup') && (
                        <>
                            <div className="faint m xs" style={{ textAlign: 'center' }}>OR</div>
                            <button type="button" className="btn full" onClick={google} disabled={busy}>
                                <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" /><path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" /><path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" /><path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" /></svg>
                                Continue with Google
                            </button>
                        </>
                    )}
                </form>
            </div>
        </div>
    );
}

const FEATURES = [
    { n: '01', t: 'A watchlist that keeps up', d: 'Live prices, change since you added each stock, categories, notes and price alerts, all on one ledger.' },
    { n: '02', t: 'Research in plain language', d: 'Morning brief, thesis builder, earnings breakdowns, sector rotation and a health score for your list.' },
    { n: '03', t: 'Ask Sage anything', d: 'An AI assistant that knows your watchlist and notes, and links the stocks you follow.' },
    { n: '04', t: 'Everything about a stock on one page', d: 'Charts with candles and moving averages, analyst ratings, insider trades, news, StockTwits, videos and the company network.' },
    { n: '05', t: 'Practise before you commit', d: 'Paper trading with $100,000 of virtual cash, market and limit orders, and performance analytics.' },
];

export default function LandingPage() {
    const navigate = useNavigate();
    const { currentUser, authReady } = useAuth();
    const [params, setParams] = useSearchParams();
    const [mode, setMode] = useState<Mode | null>(null);
    const idx = useIndices();

    useEffect(() => {
        const a = params.get('auth');
        if (a === 'signin' || a === 'signup') setMode(a);
    }, [params]);

    const done = () => {
        setMode(null);
        const redirect = params.get('redirect');
        navigate(redirect === 'pricing' ? '/pricing' : '/app/overview');
    };
    const close = () => { setMode(null); if (params.get('auth')) { params.delete('auth'); setParams(params, { replace: true }); } };

    return (
        <div>
            <div className="wrap">
                <header className="lhead">
                    <Link className="brand" to="/"><Logo /><span>STOCK<i>SAGE</i></span></Link>
                    <div className="r">
                        <Link className="link" to="/pricing" style={{ alignSelf: 'center' }}>Pricing</Link>
                        {authReady && currentUser
                            ? <Link className="btn sm go" to="/app/overview">Open the app</Link>
                            : <button className="btn sm" onClick={() => setMode('signin')}>Sign in</button>}
                    </div>
                </header>
            </div>
            <section className="hero">
                <div className="wrap">
                    <h1 className="rise">Research<br />stocks like<br />you mean it.</h1>
                    <p className="rise" style={{ animationDelay: '80ms' }}>AI Stock Sage is a watchlist and research desk in one. Live prices, AI analysis in plain language, and an assistant that knows your watchlist.</p>
                    <div className="row rise" style={{ animationDelay: '140ms' }}>
                        {currentUser ? <Link className="btn solid" to="/app/overview">Open the app</Link> : <button className="btn solid" onClick={() => setMode('signup')}>Get started free</button>}
                        {!currentUser && <button className="btn" onClick={() => setMode('signin')}>Sign in</button>}
                        {!currentUser && <button className="btn" onClick={() => { try { sessionStorage.setItem('guestMode', '1'); } catch { /* ignore */ } navigate('/app/overview'); }}>Look around as a guest</button>}
                    </div>
                    <div className="idx mt32">
                        {idx.map((x) => (
                            <button key={x.symbol} className="on" tabIndex={-1}>
                                <span className="nm">{x.name}</span>
                                <span className="px num">{x.price != null ? <Ticker value={fmt(x.price)} /> : '—'}</span>
                                <span className="nm">{x.pct != null ? `${arrow(x.pct)} ${pct(x.pct)}` : ' '}</span>
                            </button>
                        ))}
                    </div>
                </div>
            </section>
            <div className="wrap">
                <div className="two" style={{ paddingTop: 40 }}>
                    <div>
                        <h2 style={{ fontSize: 'clamp(30px, 4vw, 48px)', fontWeight: 900, lineHeight: 1 }}>What you get</h2>
                        <p className="muted mt16" style={{ fontSize: 17, maxWidth: 420 }}>Every feature is built to give you a clear, well-researched answer before you commit money.</p>
                        <p className="mt24"><Link className="btn go" to="/pricing">See plans</Link></p>
                    </div>
                    <div>
                        {FEATURES.map((f) => <div key={f.n} className="feat"><span className="n">{f.n}</span><div><h3>{f.t}</h3><p>{f.d}</p></div></div>)}
                    </div>
                </div>
                <p className="faint xs m" style={{ padding: '48px 0' }}>General information, not personalised financial advice. © {new Date().getFullYear()} AI Stock Sage.</p>
            </div>
            {mode && <AuthSheet mode={mode} setMode={setMode} onClose={close} onDone={done} />}
        </div>
    );
}
