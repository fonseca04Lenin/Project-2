// Turns any AI-suite JSON response into a readable report: narrative first
// (highlighted), then key figures as a ledger, lists as bullets, arrays of
// records as tables or bars. Works for every tool without per-tool layouts.

import { ReactNode } from 'react';
import { Prose } from './Prose';
import { events, EVT } from '../../lib/events';
import { fmt } from '../../lib/format';

const LEDE_KEYS = ['narrative', 'summary', 'key_takeaway', 'result', 'analysis_text', 'overview'];
const SKIP = new Set(['success', 'cached', 'generated_at', 'grade_color', 'tier', 'fallback']);

function title(k: string): string {
    const s = k.replace(/_/g, ' ').replace(/\bpct\b/i, '%').replace(/\bpe\b/i, 'P/E').replace(/\beps\b/i, 'EPS');
    return s.charAt(0).toUpperCase() + s.slice(1);
}

function scalar(k: string, v: unknown): ReactNode {
    if (v === null || v === undefined || v === '') return '—';
    if (typeof v === 'boolean') return v ? 'Yes' : 'No';
    if (typeof v === 'number') {
        const isPct = /pct|percent|growth|margin|return|change|volatility|rate/i.test(k);
        const isPrice = /price|value|cash|pnl|cost/i.test(k);
        if (isPct) return <span className={v >= 0 ? 'up' : 'down'}>{(v >= 0 ? '+' : '') + fmt(v, Math.abs(v) < 10 ? 2 : 1)}%</span>;
        if (isPrice) return '$' + fmt(v);
        return Number.isInteger(v) ? v.toLocaleString() : fmt(v);
    }
    if (typeof v === 'string' && /^[A-Z]{1,5}$/.test(v) && /symbol|ticker/i.test(k)) {
        return <button type="button" className="tchip" onClick={() => events.emit(EVT.STOCK_DETAILS_OPEN, { symbol: v })}>{v}</button>;
    }
    return String(v);
}

function isScalar(v: unknown) { return v === null || ['string', 'number', 'boolean'].includes(typeof v); }

function RecordTable({ rows }: { rows: Record<string, unknown>[] }) {
    const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).filter((c) => isScalar(rows[0]?.[c]) && !SKIP.has(c)).slice(0, 7);
    // bar chart when it's label + one numeric metric
    const numCols = cols.filter((c) => rows.every((r) => typeof r[c] === 'number' || r[c] == null));
    const labelCol = cols.find((c) => typeof rows[0][c] === 'string');
    const metric = numCols.find((c) => /pct|change|return|percent|perf/i.test(c));
    if (labelCol && metric && rows.length <= 16) {
        const max = Math.max(...rows.map((r) => Math.abs(Number(r[metric]) || 0))) || 1;
        return (
            <div className="bars">
                {rows.map((r, i) => {
                    const v = Number(r[metric]) || 0;
                    return (
                        <div className="bar" key={i}>
                            <span>{String(r[labelCol])}</span>
                            <span className="tr"><i style={{ width: `${(Math.abs(v) / max) * 100}%`, left: 0, background: v >= 0 ? 'var(--go)' : 'var(--stop)' }} /></span>
                            <span className={`v ${v >= 0 ? 'up' : 'down'}`}>{(v >= 0 ? '+' : '') + fmt(v)}%</span>
                        </div>
                    );
                })}
            </div>
        );
    }
    return (
        <div className="scroll">
            <table>
                <thead><tr>{cols.map((c) => <th key={c} className={numCols.includes(c) ? 'n' : ''}>{title(c)}</th>)}</tr></thead>
                <tbody>
                    {rows.map((r, i) => (
                        <tr key={i}>{cols.map((c) => <td key={c} className={`${numCols.includes(c) ? 'n num' : 'wrapcell'}`}>{scalar(c, r[c])}</td>)}</tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

function Section({ k, v, depth }: { k: string; v: unknown; depth: number }): ReactNode {
    if (SKIP.has(k)) return null;
    if (Array.isArray(v)) {
        if (!v.length) return null;
        if (v.every((x) => typeof x === 'string')) {
            return <div className="sec"><h3>{title(k)}</h3><Prose text={(v as string[]).map((s) => `- ${s}`).join('\n')} /></div>;
        }
        if (v.every((x) => x && typeof x === 'object' && !Array.isArray(x))) {
            return <div className="sec"><h3>{title(k)}</h3><RecordTable rows={v as Record<string, unknown>[]} /></div>;
        }
        return null;
    }
    if (v && typeof v === 'object') {
        return <div className="sec"><h3>{title(k)}</h3><Body obj={v as Record<string, unknown>} depth={depth + 1} /></div>;
    }
    return null;
}

function Body({ obj, depth = 0 }: { obj: Record<string, unknown>; depth?: number }) {
    const entries = Object.entries(obj).filter(([k]) => !SKIP.has(k));
    const lede = entries.find(([k, v]) => LEDE_KEYS.includes(k) && typeof v === 'string' && v.length > 40);
    const longText = entries.filter(([k, v]) => typeof v === 'string' && v.length > 80 && k !== lede?.[0]);
    const scalars = entries.filter(([k, v]) => isScalar(v) && !(typeof v === 'string' && v.length > 80) && k !== lede?.[0]);
    const complex = entries.filter(([, v]) => v && typeof v === 'object');
    return (
        <>
            {lede && <div className="lede"><Prose text={String(lede[1])} /></div>}
            {scalars.length > 0 && (
                <div className="ledger">
                    {scalars.map(([k, v]) => <div key={k}><span>{title(k)}</span><i /><b>{scalar(k, v)}</b></div>)}
                </div>
            )}
            {longText.map(([k, v]) => <div className="sec" key={k}><h3>{title(k)}</h3><Prose text={String(v)} /></div>)}
            {complex.map(([k, v]) => <Section key={k} k={k} v={v} depth={depth} />)}
        </>
    );
}

export function Report({ data }: { data: any }) {
    if (!data || typeof data !== 'object') return null;
    // unwrap single wrapper keys like { brief: {...} }
    const keys = Object.keys(data).filter((k) => !SKIP.has(k));
    const obj = keys.length === 1 && data[keys[0]] && typeof data[keys[0]] === 'object' && !Array.isArray(data[keys[0]]) ? data[keys[0]] : data;
    return (
        <div className="report">
            {obj.grade && <div className="grade" style={{ color: obj.grade_color || 'var(--ai)' }}>{obj.grade}</div>}
            <Body obj={obj.grade ? { ...obj, grade: undefined } : obj} />
        </div>
    );
}
