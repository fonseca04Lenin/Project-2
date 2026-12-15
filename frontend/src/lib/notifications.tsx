// Toast notifications, shown bottom-centre.

import { useEffect, useState, useCallback } from 'react';
import { events, EVT } from './events';

export type NotifyType = 'info' | 'success' | 'error' | 'warning';

export function notify(message: string, type: NotifyType = 'info'): void {
    events.emit(EVT.NOTIFY, { message, type });
}

interface Toast {
    id: number;
    message: string;
    type: NotifyType;
}

let nextId = 1;

export function NotificationHost() {
    const [toasts, setToasts] = useState<Toast[]>([]);

    const remove = useCallback((id: number) => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
    }, []);

    useEffect(() => {
        const off = events.on<{ message: string; type: NotifyType }>(EVT.NOTIFY, (p) => {
            if (!p) return;
            const id = nextId++;
            setToasts((prev) => [...prev, { id, message: p.message, type: p.type || 'info' }]);
            window.setTimeout(() => remove(id), 4200);
        });
        return off;
    }, [remove]);

    if (toasts.length === 0) return null;

    return (
        <div className="toasts" aria-live="polite">
            {toasts.map((t) => (
                <div key={t.id} className={`toast ${t.type}`} onClick={() => remove(t.id)} role="status">
                    {t.message}
                </div>
            ))}
        </div>
    );
}

// Hook form for components that'd rather call directly.
export function useNotify() {
    return notify;
}
