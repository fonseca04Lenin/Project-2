// Settings: profile picture, plan and billing, display preferences, sign out.

import { ChangeEvent, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../lib/api';
import { useAuth, signOut } from '../lib/auth';
import { useSubscription, tierLabel } from '../lib/subscription';
import { usePrefs, writePrefs, Prefs, Currency } from '../lib/prefs';
import { events, EVT } from '../lib/events';
import { notify } from '../lib/notifications';
import { openPortal } from '../lib/plans';
import { shortDate } from '../lib/format';
import { RANGES } from '../components/chart/PriceChart';

function resize(file: File, size = 256): Promise<string> {
    return new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => {
            const c = document.createElement('canvas');
            c.width = size; c.height = size;
            const s = Math.min(img.width, img.height);
            c.getContext('2d')!.drawImage(img, (img.width - s) / 2, (img.height - s) / 2, s, s, 0, 0, size, size);
            resolve(c.toDataURL('image/jpeg', 0.85));
        };
        img.onerror = reject;
        img.src = URL.createObjectURL(file);
    });
}

function Toggle({ k, label, desc }: { k: keyof Prefs; label: string; desc: string }) {
    const prefs = usePrefs();
    const on = !!prefs[k];
    return (
        <div className="alertrow" style={{ padding: '14px 0' }}>
            <span><b>{label}</b><br /><span className="faint small">{desc}</span></span>
            <button className="sw" role="switch" aria-checked={on} aria-label={label} style={{ marginLeft: 'auto' }} onClick={() => writePrefs({ [k]: !on } as Partial<Prefs>)} />
        </div>
    );
}

export default function Settings() {
    const { currentUser } = useAuth();
    const { sub } = useSubscription();
    const prefs = usePrefs();
    const navigate = useNavigate();
    const [pic, setPic] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);

    useEffect(() => { if (currentUser) api.core.getProfilePicture().then((r) => setPic(r.profile_picture)).catch(() => {}); }, [currentUser]);

    const upload = async (e: ChangeEvent<HTMLInputElement>) => {
        const f = e.target.files?.[0];
        if (!f) return;
        setBusy(true);
        try {
            const data = await resize(f);
            await api.core.setProfilePicture(data);
            setPic(data); events.emit('profile:picture', data); notify('Profile picture updated', 'success');
        } catch { notify('Could not update the picture', 'error'); }
        setBusy(false);
        e.target.value = '';
    };

    const removePic = async () => {
        try { await api.core.deleteProfilePicture(); setPic(null); events.emit('profile:picture', null); notify('Picture removed', 'success'); }
        catch { notify('Could not remove the picture', 'error'); }
    };

    if (!currentUser) return <div className="view"><div className="wrap"><div className="page-head"><h1>Settings</h1></div><p className="empty">Sign in to manage your account.</p></div></div>;

    return (
        <div className="view">
            <div className="wrap" style={{ maxWidth: 900 }}>
                <div className="page-head rise"><div><h1>Settings</h1><div className="sub">{currentUser.email}</div></div></div>

                <div className="sh"><h2>Profile</h2></div>
                <div className="row mt16" style={{ gap: 20 }}>
                    <span className="avatar" style={{ width: 88, height: 88, fontSize: 24 }}>{pic ? <img src={pic} alt="Profile" /> : (currentUser.displayName || currentUser.email || '?')[0].toUpperCase()}</span>
                    <div>
                        <b style={{ fontSize: 18 }}>{currentUser.displayName || 'No name set'}</b>
                        <div className="row mt8">
                            <label className="btn sm" style={{ cursor: 'pointer' }}>{busy ? <span className="spin" /> : 'Upload picture'}<input type="file" accept="image/*" onChange={upload} className="sr" /></label>
                            {pic && <button className="link" onClick={removePic}>Remove</button>}
                        </div>
                    </div>
                </div>

                <div className="sh mt24"><h2>Plan and billing</h2></div>
                <div className="ledger one">
                    <div><span>Plan</span><i /><b>{tierLabel(sub?.tier)}{sub?.status === 'trialing' ? ' (trial)' : ''}</b></div>
                    {sub?.trial_end && <div><span>Trial ends</span><i /><b>{shortDate(sub.trial_end)}</b></div>}
                    {sub?.current_period_end && <div><span>Renews</span><i /><b>{shortDate(sub.current_period_end)}</b></div>}
                    <div><span>AI messages today</span><i /><b>{sub?.chat_daily_limit == null ? (sub?.tier === 'elite' ? 'Unlimited' : '—') : `${sub?.chat_used_today ?? 0} / ${sub.chat_daily_limit}`}</b></div>
                </div>
                <div className="row mt16">
                    <button className="btn go" onClick={() => events.emit(EVT.UPGRADE_SHOW, {})}>{sub?.tier === 'free' || !sub ? 'Upgrade' : 'Change plan'}</button>
                    {sub && sub.tier !== 'free' && <button className="btn" onClick={async () => { const e = await openPortal(); if (e) notify(e, 'error'); }}>Billing portal</button>}
                </div>

                <div className="sh mt24"><h2>Display</h2></div>
                <Toggle k="showTape" label="Ticker tape" desc="The scrolling price strip at the top of every page." />
                <Toggle k="showSparklines" label="Sparklines" desc="Small one-day charts in lists." />
                <Toggle k="showPercentChange" label="Percent change" desc="Daily change next to prices in your lists." />
                <Toggle k="compactNumbers" label="Compact prices" desc="Show prices over 1,000 as 1.25K." />
                <Toggle k="autoRefresh" label="Auto refresh" desc="Refresh watchlist prices every two minutes, on top of live updates." />
                <div className="alertrow" style={{ padding: '14px 0' }}>
                    <span><b>Currency</b><br /><span className="faint small">Converts stock prices at the current rate. Alerts, paper trading and company figures stay in US dollars.</span></span>
                    <select className="input" style={{ width: 110, marginLeft: 'auto' }} value={prefs.currency} onChange={(e) => writePrefs({ currency: e.target.value as Currency })} aria-label="Currency">
                        <option value="USD">USD $</option><option value="EUR">EUR €</option><option value="GBP">GBP £</option><option value="JPY">JPY ¥</option>
                    </select>
                </div>
                <div className="alertrow" style={{ padding: '14px 0' }}>
                    <span><b>Default chart range</b><br /><span className="faint small">What stock charts open on.</span></span>
                    <select className="input" style={{ width: 110, marginLeft: 'auto' }} value={prefs.defaultRange} onChange={(e) => writePrefs({ defaultRange: e.target.value })} aria-label="Default chart range">
                        {RANGES.map((r) => <option key={r} value={r}>{r}</option>)}
                    </select>
                </div>

                <div className="sh mt24"><h2>Account</h2></div>
                <div className="row mt16">
                    <button className="btn danger" onClick={async () => { await signOut(); try { sessionStorage.removeItem('guestMode'); } catch { /* ignore */ } navigate('/'); }}>Sign out</button>
                </div>
            </div>
        </div>
    );
}
