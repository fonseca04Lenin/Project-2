// Current plan (free / pro / elite) for the signed-in user.

import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from 'react';
import { api } from './api';
import { useAuth } from './auth';
import { events, EVT } from './events';
import type { SubscriptionInfo } from '../types/models';

interface SubState { sub: SubscriptionInfo | null; reload: () => void; }

const Ctx = createContext<SubState>({ sub: null, reload: () => {} });

export function SubscriptionProvider({ children }: { children: ReactNode }) {
    const { currentUser } = useAuth();
    const [sub, setSub] = useState<SubscriptionInfo | null>(null);

    const reload = useCallback(() => {
        if (!currentUser) { setSub(null); return; }
        api.billing.subscription().then(setSub).catch(() => setSub({ tier: 'free' }));
    }, [currentUser]);

    useEffect(() => { reload(); }, [reload]);
    useEffect(() => events.on(EVT.SUBSCRIPTION_RELOAD, reload), [reload]);

    return <Ctx.Provider value={{ sub, reload }}>{children}</Ctx.Provider>;
}

export function useSubscription(): SubState {
    return useContext(Ctx);
}

export function tierLabel(t?: string): string {
    if (t === 'elite') return 'Elite';
    if (t === 'pro') return 'Pro';
    return 'Free';
}
