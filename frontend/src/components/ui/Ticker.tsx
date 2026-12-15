// Rolling-digit number. Each digit is a vertical strip of 0-9 that slides to
// the new value; the whole number flashes green or vermilion on change.

import { useEffect, useRef, useState } from 'react';

const DIGITS = '0123456789'.split('');

export function Ticker({ value, className = '' }: { value: string; className?: string }) {
    const prev = useRef<string>(value);
    const [flash, setFlash] = useState<'' | 'flash-up' | 'flash-down'>('');

    useEffect(() => {
        const a = parseFloat(prev.current.replace(/[^0-9.-]/g, ''));
        const b = parseFloat(value.replace(/[^0-9.-]/g, ''));
        if (prev.current !== value && Number.isFinite(a) && Number.isFinite(b) && a !== b) {
            setFlash('');
            const id = requestAnimationFrame(() => setFlash(b > a ? 'flash-up' : 'flash-down'));
            prev.current = value;
            return () => cancelAnimationFrame(id);
        }
        prev.current = value;
    }, [value]);

    return (
        <span className={`tk ${className} ${flash}`}>
            <span className="sr">{value}</span>
            {value.split('').map((c, i) =>
                /\d/.test(c) ? (
                    <span key={i} aria-hidden="true">
                        <span className="s" style={{ transform: `translateY(-${+c * 1.08}em)` }}>
                            {DIGITS.map((d) => <span key={d}>{d}</span>)}
                        </span>
                    </span>
                ) : (
                    <span key={i} aria-hidden="true">{c}</span>
                ),
            )}
        </span>
    );
}
