// Renders AI text safely: paragraphs, bullet and numbered lists, headings,
// **bold**, *italic*, `code`, and $TICKER / known-symbol chips. No raw HTML.

import { Fragment, ReactNode } from 'react';
import { events, EVT } from '../../lib/events';

function inline(text: string, key: string, symbols?: Set<string>): ReactNode[] {
    const out: ReactNode[] = [];
    const re = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\$[A-Z]{1,5}\b|\b[A-Z]{2,5}\b)/g;
    let last = 0;
    let m: RegExpExecArray | null;
    let i = 0;
    while ((m = re.exec(text))) {
        const t = m[0];
        if (m.index > last) out.push(text.slice(last, m.index));
        const k = `${key}-${i++}`;
        if (t.startsWith('**')) out.push(<strong key={k}>{t.slice(2, -2)}</strong>);
        else if (t.startsWith('`')) out.push(<code key={k}>{t.slice(1, -1)}</code>);
        else if (t.startsWith('*')) out.push(<em key={k}>{t.slice(1, -1)}</em>);
        else {
            const sym = t.replace('$', '');
            if (t.startsWith('$') || symbols?.has(sym)) {
                out.push(
                    <button key={k} type="button" className="tchip" onClick={() => events.emit(EVT.STOCK_DETAILS_OPEN, { symbol: sym })}>
                        {sym}
                    </button>,
                );
            } else out.push(t);
        }
        last = m.index + t.length;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
}

export function Prose({ text, symbols, className = '' }: { text: string; symbols?: Set<string>; className?: string }) {
    const lines = (text || '').replace(/\r/g, '').split('\n');
    const blocks: ReactNode[] = [];
    let list: { ordered: boolean; items: string[] } | null = null;
    let para: string[] = [];

    const flushPara = () => {
        if (para.length) {
            const k = `p${blocks.length}`;
            blocks.push(<p key={k}>{inline(para.join(' '), k, symbols)}</p>);
            para = [];
        }
    };
    const flushList = () => {
        if (list) {
            const k = `l${blocks.length}`;
            const items = list.items.map((it, j) => <li key={j}>{inline(it, `${k}-${j}`, symbols)}</li>);
            blocks.push(list.ordered ? <ol key={k}>{items}</ol> : <ul key={k}>{items}</ul>);
            list = null;
        }
    };

    for (const raw of lines) {
        const line = raw.trim();
        if (!line) { flushPara(); flushList(); continue; }
        const h = line.match(/^#{1,4}\s+(.*)$/);
        const b = line.match(/^[-*•]\s+(.*)$/);
        const n = line.match(/^\d+[.)]\s+(.*)$/);
        if (h) { flushPara(); flushList(); const k = `h${blocks.length}`; blocks.push(<h4 key={k}>{inline(h[1], k, symbols)}</h4>); }
        else if (b || n) {
            flushPara();
            const ordered = !!n;
            if (!list || list.ordered !== ordered) { flushList(); list = { ordered, items: [] }; }
            list.items.push((b || n)![1]);
        } else { flushList(); para.push(line); }
    }
    flushPara();
    flushList();
    return <div className={`prose ${className}`}>{blocks.map((b, i) => <Fragment key={i}>{b}</Fragment>)}</div>;
}
