// Per-browser display preferences, kept in localStorage.

import { useEffect, useState } from 'react';

export type Currency = 'USD' | 'EUR' | 'GBP' | 'JPY';

export interface Prefs {
    showSparklines: boolean;
    showTape: boolean;
    showPercentChange: boolean;
    compactNumbers: boolean;
    autoRefresh: boolean;
    defaultRange: string;
    currency: Currency;
}

const KEY = 'sage.prefs.v1';
const OLD_KEY = 'userPreferences'; // written by the previous site
const DEFAULTS: Prefs = {
    showSparklines: true, showTape: true, showPercentChange: true, compactNumbers: false,
    autoRefresh: true, defaultRange: '1D', currency: 'USD',
};
const EVENT = 'sage:prefs';

function oldPrefs(): Partial<Prefs> {
    const o = JSON.parse(localStorage.getItem(OLD_KEY) || '{}');
    const out: Partial<Prefs> = {};
    (['showSparklines', 'showPercentChange', 'compactNumbers', 'autoRefresh'] as const).forEach((k) => { if (typeof o[k] === 'boolean') out[k] = o[k]; });
    if (['USD', 'EUR', 'GBP', 'JPY'].includes(o.currency)) out.currency = o.currency;
    if (typeof o.defaultTimeRange === 'string') out.defaultRange = o.defaultTimeRange === '1W' ? '5D' : o.defaultTimeRange;
    return out;
}

export function readPrefs(): Prefs {
    try {
        return { ...DEFAULTS, ...oldPrefs(), ...JSON.parse(localStorage.getItem(KEY) || '{}') };
    } catch {
        return DEFAULTS;
    }
}

export function writePrefs(patch: Partial<Prefs>): void {
    const next = { ...readPrefs(), ...patch };
    try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* storage unavailable */ }
    window.dispatchEvent(new Event(EVENT));
}

export function usePrefs(): Prefs {
    const [p, setP] = useState<Prefs>(readPrefs);
    useEffect(() => {
        const on = () => setP(readPrefs());
        window.addEventListener(EVENT, on);
        window.addEventListener('storage', on);
        return () => { window.removeEventListener(EVENT, on); window.removeEventListener('storage', on); };
    }, []);
    return p;
}
