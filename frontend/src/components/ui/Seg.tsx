// Text tabs with a sliding underline.

import { ReactNode, useLayoutEffect, useRef, useState } from 'react';

export interface SegOption<T extends string> { value: T; label: ReactNode; }

export function Seg<T extends string>({ options, value, onChange, big = false, className = '', label }: {
    options: SegOption<NoInfer<T>>[];
    value: T;
    onChange: (v: NoInfer<T>) => void;
    big?: boolean;
    className?: string;
    label?: string;
}) {
    const ref = useRef<HTMLDivElement>(null);
    const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);

    useLayoutEffect(() => {
        const el = ref.current;
        if (!el) return;
        const place = () => {
            const b = el.querySelector<HTMLButtonElement>('button[aria-selected="true"]');
            if (b) setThumb({ left: b.offsetLeft, width: b.offsetWidth });
        };
        place();
        const ro = new ResizeObserver(place);
        ro.observe(el);
        return () => ro.disconnect();
    }, [value, options.length]);

    return (
        <div ref={ref} className={`seg ${big ? 'big' : ''} ${className}`} role="tablist" aria-label={label}>
            {options.map((o) => (
                <button
                    key={o.value}
                    type="button"
                    role="tab"
                    aria-selected={o.value === value}
                    className={o.value === value ? 'on' : ''}
                    onClick={() => onChange(o.value)}
                >
                    {o.label}
                </button>
            ))}
            {thumb && <span className="thumb" style={{ left: thumb.left, width: thumb.width, top: big ? undefined : undefined }} />}
        </div>
    );
}

export function Ranges<T extends string>({ options, value, onChange }: { options: readonly T[]; value: T; onChange: (v: T) => void }) {
    return (
        <div className="ranges" role="tablist" aria-label="Time range">
            {options.map((r) => (
                <button key={r} type="button" role="tab" aria-selected={r === value} className={r === value ? 'on' : ''} onClick={() => onChange(r)}>
                    {r}
                </button>
            ))}
        </div>
    );
}
