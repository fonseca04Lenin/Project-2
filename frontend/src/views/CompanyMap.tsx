// Interactive headquarters map: pan and zoom, filter by sector, and list the
// companies near a place or near you.

import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { api } from '../lib/api';
import { cached } from '../lib/cache';
import { compact } from '../lib/format';

interface Co { symbol: string; name: string; city: string; sector: string; marketCap: number; lat: number; lng: number; }
interface Place { lat: number; lng: number; label: string; }

const RADII = [50, 100, 250, 500];
const COLORS = ['#2bd46d', '#ffc93c', '#6fa8ff', '#ff5b3a', '#f3f2eb', '#c9b8ff', '#ff9e7a', '#9fe8c0', '#a8b0a6', '#ffe08a', '#7de0e6'];

function miles(a: { lat: number; lng: number }, b: { lat: number; lng: number }): number {
    const r = Math.PI / 180;
    const h = Math.sin(((b.lat - a.lat) * r) / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(((b.lng - a.lng) * r) / 2) ** 2;
    return 3959 * 2 * Math.asin(Math.sqrt(h));
}

export default function CompanyMap() {
    const navigate = useNavigate();
    const box = useRef<HTMLDivElement>(null);
    const map = useRef<L.Map | null>(null);
    const layer = useRef<L.LayerGroup | null>(null);
    const [cos, setCos] = useState<Co[] | null>(null);
    const [sector, setSector] = useState('All');
    const [filter, setFilter] = useState('');
    const [q, setQ] = useState('');
    const [place, setPlace] = useState<Place | null>(null);
    const [radius, setRadius] = useState(250);
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState('');

    useEffect(() => { cached('locations', 60 * 60_000, () => api.map.locations()).then((d) => setCos(d.companies || [])).catch(() => setCos([])); }, []);

    useEffect(() => {
        if (!box.current) return;
        const m = L.map(box.current, { scrollWheelZoom: false }).setView([39.83, -98.58], 4);
        L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(m);
        m.on('click', () => m.scrollWheelZoom.enable());
        m.on('mouseout', () => m.scrollWheelZoom.disable());
        layer.current = L.layerGroup().addTo(m);
        map.current = m;
        const ro = new ResizeObserver(() => m.invalidateSize());
        ro.observe(box.current);
        return () => { ro.disconnect(); m.remove(); map.current = null; layer.current = null; };
    }, []);

    const sectors = useMemo(() => Array.from(new Set((cos || []).map((c) => c.sector || 'Other'))).sort(), [cos]);
    const list = useMemo(() => {
        const f = filter.trim().toLowerCase();
        return (cos || [])
            .filter((c) => (sector === 'All' || (c.sector || 'Other') === sector) && (!f || `${c.name} ${c.symbol} ${c.city}`.toLowerCase().includes(f)))
            .map((c) => ({ ...c, dist: place ? miles(place, c) : null }))
            .filter((c) => c.dist == null || c.dist <= radius)
            .sort((a, b) => (a.dist != null && b.dist != null ? a.dist - b.dist : (b.marketCap || 0) - (a.marketCap || 0)));
    }, [cos, sector, filter, place, radius]);

    useEffect(() => {
        const g = layer.current;
        if (!g) return;
        g.clearLayers();
        const max = Math.max(1, ...(cos || []).map((c) => c.marketCap || 0));
        list.forEach((c) => {
            const pop = document.createElement('div');
            const title = document.createElement('b'); title.textContent = `${c.symbol} · ${c.name}`;
            const sub = document.createElement('div'); sub.textContent = `${c.city} · ${c.sector} · ${compact(c.marketCap, '$')}`;
            const go = document.createElement('button'); go.className = 'btn xs go'; go.textContent = 'View stock'; go.onclick = () => navigate(`/stock/${c.symbol}`);
            pop.append(title, sub, go);
            L.circleMarker([c.lat, c.lng], { radius: 5 + Math.sqrt((c.marketCap || 0) / max) * 13, color: '#07120b', weight: 1, fillColor: COLORS[sectors.indexOf(c.sector || 'Other') % COLORS.length], fillOpacity: .9 }).bindPopup(pop, { minWidth: 230 }).addTo(g);
        });
        if (place) L.circle([place.lat, place.lng], { radius: radius * 1609.34, color: '#ffc93c', weight: 2, fill: false, interactive: false }).addTo(g);
    }, [list, cos, sectors, place, radius, navigate]);

    useEffect(() => {
        if (place) map.current?.fitBounds(L.latLng(place.lat, place.lng).toBounds(radius * 1609.34 * 2));
    }, [place, radius]);

    const search = async (e: FormEvent) => {
        e.preventDefault();
        if (!q.trim()) return;
        setBusy(true); setErr('');
        try {
            const r = await fetch(`https://nominatim.openstreetmap.org/search?format=json&countrycodes=us&limit=1&q=${encodeURIComponent(q.trim())}`).then((x) => { if (!x.ok) throw new Error(); return x.json(); });
            if (r[0]) setPlace({ lat: +r[0].lat, lng: +r[0].lon, label: String(r[0].display_name).split(',').slice(0, 2).join(',') });
            else setErr('No US place matches that.');
        } catch { setErr('Place search is unavailable right now.'); }
        setBusy(false);
    };

    const locate = () => {
        if (!navigator.geolocation) { setErr('This browser can’t share its location.'); return; }
        setBusy(true); setErr('');
        navigator.geolocation.getCurrentPosition(
            (p) => { setPlace({ lat: p.coords.latitude, lng: p.coords.longitude, label: 'your location' }); setBusy(false); },
            (e) => { setErr(e.code === 1 ? 'Location permission was declined. Search for a place instead.' : 'Couldn’t find your location.'); setBusy(false); },
            { timeout: 10_000, maximumAge: 600_000 },
        );
    };

    const clear = () => { setPlace(null); setQ(''); setErr(''); map.current?.setView([39.83, -98.58], 4); };

    return (
        <div>
            <form className="row mt16" onSubmit={search}>
                <input className="input" style={{ maxWidth: 300 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="City, state or ZIP code" aria-label="Find companies near a place" />
                <button className="btn sm" disabled={busy}>{busy ? <span className="spin" /> : 'Find nearby'}</button>
                <button type="button" className="btn sm" onClick={locate} disabled={busy}>Use my location</button>
                {place && <button type="button" className="link" onClick={clear}>Show the whole country</button>}
            </form>
            {err && <p className="err mt8" role="alert">{err}</p>}
            <div className="row mt16" style={{ gap: 6 }}>
                {['All', ...sectors].map((s) => (
                    <button key={s} className={`tag ${s === sector ? 'on' : ''}`} aria-pressed={s === sector} onClick={() => setSector(s)}>
                        {s !== 'All' && <span style={{ width: 9, height: 9, background: COLORS[sectors.indexOf(s) % COLORS.length] }} />}{s}
                    </button>
                ))}
            </div>
            {place && <div className="row mt16" style={{ gap: 6 }}><span className="faint small">Within</span>{RADII.map((r) => <button key={r} className={`tag ${r === radius ? 'on' : ''}`} aria-pressed={r === radius} onClick={() => setRadius(r)}>{r} miles</button>)}</div>}
            <div ref={box} className="map mt16" aria-label="Map of company headquarters" />
            <div className="sh"><h2>{place ? `Near ${place.label}` : 'Largest companies'}</h2>
                <div className="r"><span className="faint m xs">{cos ? `${list.length} companies` : 'Loading…'}</span><input className="input" style={{ width: 200, height: 32, fontSize: 14 }} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by name or city" aria-label="Filter companies" /></div>
            </div>
            {cos && !list.length ? <p className="empty">No companies match{place ? ` within ${radius} miles. Try a wider radius` : ''}.</p> : (
                <div className="scroll"><table className="click">
                    <thead><tr><th>Company</th><th>City</th><th className="hide-s">Sector</th><th className="n">{place ? 'Distance' : 'Market cap'}</th></tr></thead>
                    <tbody>{list.slice(0, 80).map((c) => (
                        <tr key={c.symbol} onClick={() => navigate(`/stock/${c.symbol}`)}>
                            <td><div className="cell2"><span className="sym">{c.symbol}</span><small>{c.name}</small></div></td>
                            <td className="small">{c.city}</td><td className="hide-s small muted">{c.sector}</td>
                            <td className="n num">{c.dist != null ? `${Math.round(c.dist)} mi` : compact(c.marketCap, '$')}</td>
                        </tr>
                    ))}</tbody>
                </table></div>
            )}
        </div>
    );
}
