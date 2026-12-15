// Price alerts (backend /api/alerts), shared by the header bell and the
// stock page. An alert counts as triggered when the latest known price has
// crossed its target.

import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api } from './api';
import { useAuth } from './auth';
import { notify } from './notifications';

export interface Alert { alert_id: string; symbol: string; target_price: number; alert_type: 'above' | 'below'; created_at: string; triggered?: boolean; }

interface AlertsState {
    alerts: Alert[];
    reload: () => void;
    create: (symbol: string, target: number, type: 'above' | 'below') => Promise<boolean>;
    remove: (id: string) => Promise<void>;
}

const Ctx = createContext<AlertsState>({ alerts: [], reload: () => {}, create: async () => false, remove: async () => {} });

export function AlertsProvider({ children }: { children: ReactNode }) {
    const { currentUser } = useAuth();
    const [alerts, setAlerts] = useState<Alert[]>([]);

    const reload = useCallback(() => {
        if (!currentUser) { setAlerts([]); return; }
        api.alerts.list().then((a) => setAlerts((Array.isArray(a) ? a : []).map((x: any) => ({ ...x, alert_id: x.alert_id ?? x.id })))).catch(() => {});
    }, [currentUser]);

    useEffect(() => { reload(); }, [reload]);

    const create = useCallback(async (symbol: string, target: number, type: 'above' | 'below') => {
        if (!currentUser) { notify('Sign in to set price alerts', 'info'); return false; }
        try {
            await api.alerts.create({ symbol, target_price: target, alert_type: type });
            notify(`Alert set: ${symbol} ${type} $${target.toFixed(2)}`, 'success');
            reload();
            return true;
        } catch (e: any) {
            notify(e?.message || 'Could not create alert', 'error');
            return false;
        }
    }, [currentUser, reload]);

    const remove = useCallback(async (id: string) => {
        setAlerts((a) => a.filter((x) => x.alert_id !== id));
        try { await api.alerts.remove(id); } catch { notify('Could not delete alert', 'error'); reload(); }
    }, [reload]);

    const value = useMemo(() => ({ alerts, reload, create, remove }), [alerts, reload, create, remove]);
    return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAlerts() { return useContext(Ctx); }

export function isTriggered(a: Alert, price: number | null | undefined): boolean {
    if (a.triggered) return true;
    if (price == null) return false;
    return a.alert_type === 'above' ? price >= a.target_price : price <= a.target_price;
}
