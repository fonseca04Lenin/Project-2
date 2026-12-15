// Per-browser display preferences, kept in localStorage.

import { useEffect, useState } from 'react';

export interface Prefs {
    showSparklines: boolean;
    showTape: boolean;
    defaultRange: string;
}

const KEY = 'sage.prefs.v1';
const DEFAULTS: Prefs = { showSparklines: true, showTape: true, defaultRange: '1D' };
const EVENT = 'sage:prefs';

export function readPrefs(): Prefs {
    try {
        const raw = localStorage.getItem(KEY);
        return raw ? { ...DEFAULTS, ...JSON.parse(raw) } : DEFAULTS;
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
