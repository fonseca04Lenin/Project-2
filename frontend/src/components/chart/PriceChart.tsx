// Price chart drawn in SVG. Loads /api/chart for the symbol and range, morphs
// between ranges, draws the line in on first load, and reports the point under
// the pointer so the page header can show it (scrub-to-read).

import { useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';

export type Range = '1D' | '5D' | '1M' | '3M' | '6M' | 'YTD' | '1Y' | '5Y' | 'ALL';
export const RANGES: Range[] = ['1D', '5D', '1M', '3M', '6M', 'YTD', '1Y', '5Y', 'ALL'];
export const RANGE_LABEL: Record<Range, string> = {
    '1D': 'today', '5D': 'past 5 days', '1M': 'past month', '3M': 'past 3 months', '6M': 'past 6 months',
    YTD: 'this year', '1Y': 'past year', '5Y': 'past 5 years', ALL: 'all time',
};

export interface Bar { date: string; open: number; high: number; low: number; close: number; volume: number; }
export interface Indicators { vol?: boolean; sma20?: boolean; sma50?: boolean; sma200?: boolean; }

const cache = new Map<string, { at: number; bars: Bar[] }>();

export async function loadBars(symbol: string, range: Range): Promise<Bar[]> {
    const key = `${symbol}|${range}`;
    const hit = cache.get(key);
    if (hit && Date.now() - hit.at < (range === '1D' ? 60_000 : 10 * 60_000)) return hit.bars;
    const rows = await api.stocks.chart(symbol, range);
    const bars: Bar[] = (Array.isArray(rows) ? rows : [])
        .map((r: any) => ({
            date: String(r.date),
            close: +r.close,
            open: +(r.open ?? r.close),
            high: +(r.high ?? r.close),
            low: +(r.low ?? r.close),
            volume: +(r.volume || 0),
        }))
        .filter((b) => Number.isFinite(b.close));
    cache.set(key, { at: Date.now(), bars });
    return bars;
}

function sma(d: number[], n: number): (number | null)[] {
    let s = 0;
    return d.map((v, i) => {
        s += v;
        if (i >= n) s -= d[i - n];
        return i >= n - 1 ? s / n : null;
    });
}

function resample(from: number[], n: number): number[] {
    if (from.length === n) return from;
    return Array.from({ length: n }, (_, i) => {
        const t = (i / Math.max(1, n - 1)) * (from.length - 1);
        const a = Math.floor(t), b = Math.min(from.length - 1, a + 1);
        return from[a] + (from[b] - from[a]) * (t - a);
    });
}

const reduce = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

export function PriceChart({
    symbol, range, height = 320, mode = 'line', ind = {}, base, ink, onHover, onBars, ariaLabel,
}: {
    symbol: string;
    range: Range;
    height?: number;
    mode?: 'line' | 'candle';
    ind?: Indicators;
    /** Reference price for the dashed line and colour (e.g. previous close). Defaults to the first bar. */
    base?: number | null;
    /** Force one line colour (used on the coloured home band). */
    ink?: string;
    onHover?: (bar: Bar | null, bars: Bar[]) => void;
    onBars?: (bars: Bar[]) => void;
    ariaLabel?: string;
}) {
    const svgRef = useRef<SVGSVGElement>(null);
    const [bars, setBars] = useState<Bar[]>([]);
    const [state, setState] = useState<'loading' | 'ready' | 'empty' | 'error'>('loading');
    const shown = useRef<number[]>([]);
    const anim = useRef(0);
    const geom = useRef<{ x: (i: number) => number; y: (v: number) => number } | null>(null);
    const hoverIdx = useRef<number | null>(null);
    const onBarsRef = useRef(onBars);
    onBarsRef.current = onBars;

    useEffect(() => {
        let live = true;
        setState((s) => (s === 'ready' ? 'ready' : 'loading'));
        loadBars(symbol, range)
            .then((b) => {
                if (!live) return;
                setBars(b);
                setState(b.length > 1 ? 'ready' : 'empty');
                onBarsRef.current?.(b);
            })
            .catch(() => { if (live) { setBars([]); setState('error'); } });
        return () => { live = false; };
    }, [symbol, range]);

    // draw (with morph when data changes)
    useEffect(() => {
        const svg = svgRef.current;
        if (!svg || bars.length < 2) { if (svg) svg.innerHTML = ''; shown.current = []; return; }
        const target = bars.map((b) => b.close);

        const draw = (d: number[]) => {
            const W = svg.clientWidth;
            const H = height;
            if (!W) return;
            const n = d.length;
            const volH = ind.vol ? 48 : 0;
            const pad = 10;
            const ch = H - volH - pad * 2;
            const ref = base ?? target[0];
            let mn = Math.min(...d, ref), mx = Math.max(...d, ref);
            if (mode === 'candle') { mn = Math.min(mn, ...bars.map((b) => b.low)); mx = Math.max(mx, ...bars.map((b) => b.high)); }
            const sp = mx - mn || 1;
            mn -= sp * 0.06; mx += sp * 0.06;
            const x = (i: number) => (i / (n - 1)) * (W - 2) + 1;
            const y = (v: number) => pad + (1 - (v - mn) / (mx - mn)) * ch;
            geom.current = { x, y };
            const up = target[target.length - 1] >= ref;
            const col = ink || (up ? 'var(--go)' : 'var(--stop)');
            let g = `<line x1="0" x2="${W}" y1="${y(ref)}" y2="${y(ref)}" stroke="${ink || 'var(--ink3)'}" stroke-opacity=".6" stroke-dasharray="1 5" stroke-width="1.5"/>`;
            if (ind.vol) {
                const vmax = Math.max(...bars.map((b) => b.volume)) || 1;
                const bw = Math.max(1, (W / n) * 0.55);
                bars.forEach((b, i) => {
                    const h = Math.max(1, (b.volume / vmax) * (volH - 4));
                    const upb = b.close >= (i ? bars[i - 1].close : b.open);
                    g += `<rect x="${x(i) - bw / 2}" y="${H - h}" width="${bw}" height="${h}" fill="${upb ? 'rgba(43,212,109,.45)' : 'rgba(255,91,58,.45)'}"/>`;
                });
            }
            if (mode === 'candle') {
                const bw = Math.max(1.5, (W / n) * 0.6);
                bars.forEach((b, i) => {
                    const c = b.close >= b.open ? 'var(--go)' : 'var(--stop)';
                    g += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(b.high)}" y2="${y(b.low)}" stroke="${c}" stroke-width="1"/>`;
                    g += `<rect x="${x(i) - bw / 2}" y="${y(Math.max(b.open, b.close))}" width="${bw}" height="${Math.max(1, Math.abs(y(b.open) - y(b.close)))}" fill="${c}"/>`;
                });
            } else {
                g += `<path class="ln" d="${d.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('')}" stroke="${col}"/>`;
            }
            ([['sma20', 20, '#ffc93c'], ['sma50', 50, '#6fa8ff'], ['sma200', 200, '#f3f2eb']] as const).forEach(([k, p, c]) => {
                if (!ind[k] || target.length < p) return;
                const s = sma(target, p);
                const path = s.map((v, i) => (v == null ? '' : `${s[i - 1] == null ? 'M' : 'L'}${x(i).toFixed(1)},${y(v).toFixed(1)}`)).join('');
                g += `<path d="${path}" fill="none" stroke="${c}" stroke-width="1.4" opacity=".9"/>`;
            });
            g += `<g class="hv" style="display:none"><line y1="0" y2="${H}" stroke="${ink || 'var(--ink)'}" stroke-width="1"/><rect width="10" height="10" fill="${col}" stroke="${ink ? 'var(--gofield)' : 'var(--bg)'}" stroke-width="2"/></g>`;
            svg.innerHTML = g;
            if (hoverIdx.current != null) placeHover(hoverIdx.current);
        };

        const from = shown.current;
        cancelAnimationFrame(anim.current);
        if (!from.length || reduce || mode === 'candle') {
            shown.current = target;
            draw(target);
            if (!from.length && !reduce && mode === 'line') {
                const p = svg.querySelector<SVGPathElement>('.ln');
                if (p) {
                    const L = p.getTotalLength();
                    p.style.strokeDasharray = `${L}`;
                    p.style.strokeDashoffset = `${L}`;
                    p.getBoundingClientRect();
                    p.style.transition = 'stroke-dashoffset 1.2s cubic-bezier(.3,.7,.2,1)';
                    p.style.strokeDashoffset = '0';
                }
            }
        } else {
            const fr = resample(from, target.length);
            const t0 = performance.now();
            const step = (now: number) => {
                let t = Math.min(1, (now - t0) / 560);
                t = 1 - Math.pow(1 - t, 3);
                const cur = target.map((v, i) => fr[i] + (v - fr[i]) * t);
                shown.current = cur;
                draw(cur);
                if (t < 1) anim.current = requestAnimationFrame(step);
            };
            anim.current = requestAnimationFrame(step);
        }

        const ro = new ResizeObserver(() => draw(shown.current.length === target.length ? shown.current : target));
        ro.observe(svg);
        return () => { ro.disconnect(); cancelAnimationFrame(anim.current); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [bars, mode, ind.vol, ind.sma20, ind.sma50, ind.sma200, base, ink, height]);

    function placeHover(i: number) {
        const svg = svgRef.current;
        const g = geom.current;
        const hv = svg?.querySelector<SVGGElement>('.hv');
        if (!svg || !g || !hv || !bars[i]) return;
        hv.style.display = '';
        const X = g.x(i), Y = g.y(bars[i].close);
        const l = hv.querySelector('line')!;
        l.setAttribute('x1', String(X)); l.setAttribute('x2', String(X));
        const r = hv.querySelector('rect')!;
        r.setAttribute('x', String(X - 5)); r.setAttribute('y', String(Y - 5));
    }

    const move = (e: React.PointerEvent<SVGSVGElement>) => {
        if (bars.length < 2) return;
        const r = e.currentTarget.getBoundingClientRect();
        const i = Math.max(0, Math.min(bars.length - 1, Math.round(((e.clientX - r.left) / r.width) * (bars.length - 1))));
        hoverIdx.current = i;
        placeHover(i);
        onHover?.(bars[i], bars);
    };
    const leave = () => {
        hoverIdx.current = null;
        const hv = svgRef.current?.querySelector<SVGGElement>('.hv');
        if (hv) hv.style.display = 'none';
        onHover?.(null, bars);
    };

    return (
        <div className="chartbox" style={{ height }}>
            <svg ref={svgRef} className="chart" height={height} role="img" aria-label={ariaLabel || `${symbol} price chart`} onPointerMove={move} onPointerDown={move} onPointerLeave={leave} />
            {state !== 'ready' && (
                <div className="loading" style={ink ? { color: ink } : undefined}>
                    {state === 'loading' ? <span className="spin" /> : state === 'empty' ? 'No chart data for this range' : 'Chart unavailable right now'}
                </div>
            )}
        </div>
    );
}

export function hoverLabel(bar: Bar, range: Range): string {
    const d = new Date(bar.date.replace(' ', 'T'));
    if (isNaN(d.getTime())) return bar.date;
    if (range === '1D') return d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    if (range === '5D') return d.toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' });
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}
