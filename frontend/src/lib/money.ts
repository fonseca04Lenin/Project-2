// Shows US dollar prices in the currency chosen in Settings, converted at the
// current exchange rate. Until a rate has loaded, prices stay in dollars.

import { useCallback, useEffect, useState } from 'react';
import { api } from './api';
import { cached } from './cache';
import { fmt } from './format';
import { Currency, usePrefs } from './prefs';

const SYMBOL: Record<Currency, string> = { USD: '$', EUR: '€', GBP: '£', JPY: '¥' };

function loadRate(c: Currency): Promise<number> {
    return cached(`fx:${c}`, 30 * 60_000, async () => {
        const rate = Number((await api.stocks.company(`${c}=X`))?.price);
        if (!(rate > 0)) throw new Error(`No ${c} rate`);
        return rate;
    });
}

export function useMoney() {
    const { currency, compactNumbers } = usePrefs();
    const [fx, setFx] = useState<{ c: Currency; rate: number }>({ c: 'USD', rate: 1 });

    useEffect(() => {
        if (currency === 'USD') { setFx({ c: 'USD', rate: 1 }); return; }
        let live = true;
        loadRate(currency).then((rate) => live && setFx({ c: currency, rate })).catch(() => live && setFx({ c: 'USD', rate: 1 }));
        return () => { live = false; };
    }, [currency]);

    const money = useCallback((v: number | null | undefined): string => {
        if (v == null || !Number.isFinite(v)) return '—';
        const n = Math.abs(v * fx.rate);
        const sign = v < 0 ? '-' : '';
        if (compactNumbers && n >= 1000) {
            const [d, s] = n >= 1e9 ? [1e9, 'B'] : n >= 1e6 ? [1e6, 'M'] : [1e3, 'K'];
            return `${sign}${SYMBOL[fx.c]}${(n / (d as number)).toFixed(2)}${s}`;
        }
        return `${sign}${SYMBOL[fx.c]}${fmt(n, fx.c === 'JPY' ? 0 : 2)}`;
    }, [fx, compactNumbers]);

    return { money, currency: fx.c };
}
