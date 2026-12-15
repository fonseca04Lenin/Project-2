// Company network: brands, business lines, sector, industry and location
// laid out around the company. Used as a full page and as a stock-page tab.

import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { stocks } from '../lib/api';
import { cached } from '../lib/cache';

interface NetNode { id: string; label: string; type: 'brand' | 'business_line' | 'sector' | 'industry' | 'location'; source: string; }
interface NetPayload {
    symbol: string; name: string; description: string; sector: string; industry: string; headquarters?: string; website: string;
    network: { center: { symbol: string; label: string }; nodes: NetNode[] };
}

const TYPE: Record<string, { label: string; color: string }> = {
    brand: { label: 'Brand', color: '#2bd46d' },
    business_line: { label: 'Business line', color: '#ffc93c' },
    sector: { label: 'Sector', color: '#6fa8ff' },
    industry: { label: 'Industry', color: '#6fa8ff' },
    location: { label: 'Location', color: '#ff5b3a' },
};

function useNetwork(symbol: string) {
    const [data, setData] = useState<NetPayload | null>(null);
    const [error, setError] = useState<string | null>(null);
    useEffect(() => {
        let live = true;
        setData(null); setError(null);
        cached(`net:${symbol}`, 30 * 60_000, () => stocks.companyNetwork(symbol))
            .then((d) => live && setData(d as NetPayload))
            .catch((e) => live && setError(e?.message || 'Company network unavailable'));
        return () => { live = false; };
    }, [symbol]);
    return { data, error };
}

export function NetworkGraph({ symbol, compact = false }: { symbol: string; compact?: boolean }) {
    const { data, error } = useNetwork(symbol);
    const [focus, setFocus] = useState<string | null>(null);
    const nodes = data?.network?.nodes || [];

    const layout = useMemo(() => {
        const W = 760, H = compact ? 420 : 560, cx = W / 2, cy = H / 2;
        const order = ['brand', 'business_line', 'industry', 'sector', 'location'];
        const sorted = [...nodes].sort((a, b) => order.indexOf(a.type) - order.indexOf(b.type)).slice(0, compact ? 14 : 24);
        const n = sorted.length || 1;
        const rx = W / 2 - 90, ry = H / 2 - 50;
        return { W, H, cx, cy, pts: sorted.map((nd, i) => { const a = (i / n) * Math.PI * 2 - Math.PI / 2; return { ...nd, x: cx + Math.cos(a) * rx * (i % 2 ? 0.78 : 1), y: cy + Math.sin(a) * ry * (i % 2 ? 0.78 : 1) }; }) };
    }, [nodes, compact]);

    if (error) return <p className="empty">{error}</p>;
    if (!data) return <div className="skel mt16" style={{ height: compact ? 320 : 460 }} />;
    if (!nodes.length) return <p className="empty">No network data for {symbol}.</p>;

    const types = Array.from(new Set(layout.pts.map((p) => p.type)));
    return (
        <div>
            <div className="row mt16" style={{ gap: 18 }}>
                {types.map((t) => (
                    <button key={t} className="row m xs" style={{ gap: 6, opacity: focus && focus !== t ? .4 : 1 }} onClick={() => setFocus((f) => (f === t ? null : t))} aria-pressed={focus === t}>
                        <span style={{ width: 10, height: 10, background: TYPE[t]?.color || 'var(--ink3)', display: 'inline-block' }} />{TYPE[t]?.label || t}
                    </button>
                ))}
            </div>
            <svg viewBox={`0 0 ${layout.W} ${layout.H}`} style={{ width: '100%', height: 'auto', display: 'block', marginTop: 8 }} role="img" aria-label={`${data.name} company network`}>
                {layout.pts.map((p, i) => (
                    <line key={`l${p.id}`} x1={layout.cx} y1={layout.cy} x2={p.x} y2={p.y} stroke="var(--line2)" strokeWidth="1.5"
                        style={{ strokeDasharray: 600, strokeDashoffset: 600, animation: `dash .8s ${i * 40}ms forwards`, opacity: focus && focus !== p.type ? .15 : 1 }} />
                ))}
                {layout.pts.map((p, i) => {
                    const label = p.label.length > 22 ? `${p.label.slice(0, 21)}…` : p.label;
                    const w = Math.max(60, label.length * 7.4 + 18);
                    const dim = focus && focus !== p.type;
                    return (
                        <g key={p.id} style={{ animation: `rise .4s ${i * 40}ms both`, opacity: dim ? .2 : 1, transition: 'opacity .2s' }}>
                            <title>{`${TYPE[p.type]?.label || p.type}: ${p.label}`}</title>
                            <rect x={p.x - w / 2} y={p.y - 14} width={w} height={28} fill={TYPE[p.type]?.color || 'var(--ink3)'} />
                            <text x={p.x} y={p.y + 4} textAnchor="middle" fill="#07120b" fontSize="12" fontWeight="700" fontFamily="JetBrains Mono, monospace">{label}</text>
                        </g>
                    );
                })}
                <g>
                    <rect x={layout.cx - 60} y={layout.cy - 22} width={120} height={44} fill="var(--ink)" />
                    <text x={layout.cx} y={layout.cy + 6} textAnchor="middle" fill="#07120b" fontSize="18" fontWeight="900" fontFamily="Archivo, sans-serif">{data.symbol}</text>
                </g>
                <style>{'@keyframes dash{to{stroke-dashoffset:0}}'}</style>
            </svg>
        </div>
    );
}

export default function CompanyNetworkPage() {
    const { symbol: raw = '' } = useParams();
    const symbol = decodeURIComponent(raw).toUpperCase();
    const { data } = useNetwork(symbol);
    return (
        <div className="view">
            <div className="wrap">
                <div className="crumb"><Link to={`/stock/${symbol}`}>{symbol}</Link><span>/</span><span>Network</span></div>
                <div className="page-head">
                    <div><h1>{data?.name || symbol}</h1><div className="sub">COMPANY NETWORK</div></div>
                    <div className="r"><Link className="btn sm" to={`/stock/${symbol}`}>Back to {symbol}</Link></div>
                </div>
                {data && (
                    <div className="ledger three">
                        <div><span>Sector</span><i /><b>{data.sector || '—'}</b></div>
                        <div><span>Industry</span><i /><b>{data.industry || '—'}</b></div>
                        <div><span>Headquarters</span><i /><b>{data.headquarters || '—'}</b></div>
                    </div>
                )}
                {data?.description && <p className="desc">{data.description.length > 420 ? `${data.description.slice(0, data.description.lastIndexOf(' ', 400))}…` : data.description}</p>}
                <NetworkGraph symbol={symbol} />
                {data && (data.network?.nodes || []).length > 0 && (
                    <>
                        <div className="sh"><h2>Everything connected</h2></div>
                        <div className="ledger">
                            {data.network.nodes.map((n) => <div key={n.id}><span>{TYPE[n.type]?.label || n.type}</span><i /><b title={n.source}>{n.label}</b></div>)}
                        </div>
                    </>
                )}
            </div>
        </div>
    );
}
