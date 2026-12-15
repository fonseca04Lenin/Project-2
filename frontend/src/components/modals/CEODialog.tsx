// CEO profile: biography, photo and education from Wikipedia, plus recent
// videos. Only shows a page that matches both the person and the company.

import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { cached } from '../../lib/cache';
import { cleanCEO, timeAgo } from '../../lib/format';

interface Profile { title: string; description?: string; bio: string; image?: string; url: string; education: string[]; }

const WIKI = 'https://en.wikipedia.org';
const CORP = /\b(inc|corp|corporation|company|co|ltd|plc|group|holdings|the|class|common|stock|platforms)\b\.?/gi;

function parseEducation(wikitext: string): string[] {
    const m = wikitext.match(/\|\s*(?:education|alma[_ ]?mater)\s*=\s*([\s\S]*?)(?=\n\s*\||\n\}\})/i);
    if (!m) return [];
    return m[1]
        .replace(/<ref[^>]*\/>|<ref[\s\S]*?<\/ref>|<!--[\s\S]*?-->/gi, '')
        .replace(/\[\[(?:[^\]|]*\|)?([^\]]+)\]\]/g, '$1')
        .replace(/\{\{\s*(?:plainlist|ubl|unbulleted list|hlist|flatlist)\s*\|?/gi, '\n')
        .replace(/\{\{[^{}|]*\|([^{}|]*)[^{}]*\}\}/g, '$1')
        .replace(/<br\s*\/?>/gi, '\n').replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/[{}']{2,}/g, '')
        .split(/\n|\|/).map((s) => s.replace(/^[\s*]+/, '').trim())
        .filter((s) => s.length > 3 && !s.includes('=') && !/plainlist|unbulleted/i.test(s))
        .slice(0, 5);
}

async function loadProfile(name: string, company: string, symbol: string): Promise<Profile | null> {
    const get = (u: string) => fetch(u).then((r) => { if (!r.ok) throw new Error(`Wikipedia ${r.status}`); return r.json(); });
    const firm = company.replace(CORP, '').replace(/[^\w\s&-]/g, ' ').trim().split(/\s+/)[0] || '';
    if (firm.length < 2) return null;
    const last = name.split(/\s+/).pop()!.toLowerCase();
    const firmRe = new RegExp(`\\b${firm.replace(/[-/\\^$*+?.()|[\]{}]/g, '\\$&')}`, 'i');
    const s = await get(`${WIKI}/w/api.php?action=query&list=search&srsearch=${encodeURIComponent(`${name} ${firm} chief executive`)}&format=json&origin=*&srlimit=8`);
    const hits = (s.query?.search || []).filter((h: any) => h.title.toLowerCase().split(/[\s,]+/).includes(last)).slice(0, 3);
    for (const h of hits) {
        const [sum, w] = await Promise.all([
            get(`${WIKI}/api/rest_v1/page/summary/${encodeURIComponent(h.title)}`),
            get(`${WIKI}/w/api.php?action=query&prop=revisions&rvprop=content&rvslots=main&pageids=${h.pageid}&format=json&origin=*`),
        ]);
        const wikitext: string = w?.query?.pages?.[h.pageid]?.revisions?.[0]?.slots?.main?.['*'] || '';
        // The opening of the article has to describe a person who runs this company.
        const intro = `${sum.description || ''} ${sum.extract || ''} ${wikitext.slice(0, 9000)}`;
        const isPerson = /birth_date|\|\s*birth_place|Category:Living people/i.test(wikitext);
        if (sum.type !== 'standard' || !isPerson || !(firmRe.test(intro) || (symbol.length > 2 && intro.includes(symbol))) || !/\bCEO\b|chief executive/i.test(intro)) continue;
        return {
            title: sum.title, description: sum.description, bio: sum.extract, image: sum.thumbnail?.source,
            url: sum.content_urls?.desktop?.page || `${WIKI}/?curid=${h.pageid}`,
            education: parseEducation(wikitext),
        };
    }
    return null;
}

export function CEODialog({ name, company, symbol, onClose }: { name: string; company: string; symbol: string; onClose: () => void }) {
    const person = cleanCEO(name);
    const [profile, setProfile] = useState<Profile | null | undefined>(undefined);
    const [failed, setFailed] = useState(false);
    const [videos, setVideos] = useState<any[]>([]);

    useEffect(() => {
        let live = true;
        cached(`ceo:${company}:${person}`, 60 * 60_000, () => (company === symbol ? Promise.resolve(null) : loadProfile(person, company, symbol)))
            .then((p) => live && setProfile(p))
            .catch(() => { if (live) { setFailed(true); setProfile(null); } });
        cached(`ceo-yt:${person}`, 30 * 60_000, () => api.youtube.search(`${person} ${company} interview`, 3))
            .then((r) => live && setVideos(r.videos || [])).catch(() => {});
        return () => { live = false; };
    }, [person, company, symbol]);

    useEffect(() => {
        const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
        window.addEventListener('keydown', k);
        return () => window.removeEventListener('keydown', k);
    }, [onClose]);

    return (
        <div className="ov" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
            <div className="sheet" role="dialog" aria-label={`About ${person}`}>
                <div className="hd">
                    <div><h2>{profile?.title || person}</h2><span className="faint small">CEO, {company}</span></div>
                    <button className="btn sm" style={{ marginLeft: 'auto' }} onClick={onClose}>Close</button>
                </div>
                <div className="bd">
                    {profile === undefined && <><div className="skel" style={{ height: 18, width: '90%' }} /><div className="skel mt8" style={{ height: 18, width: '75%' }} /></>}
                    {profile === null && (
                        <p className="muted">{failed ? 'Wikipedia could not be reached.' : `No Wikipedia page clearly matches ${person} at ${company}.`}{' '}
                            <a className="link" href={`${WIKI}/w/index.php?search=${encodeURIComponent(`${person} ${company}`)}`} target="_blank" rel="noopener noreferrer">Search Wikipedia</a></p>
                    )}
                    {profile && (
                        <>
                            <div className="ceo">
                                {profile.image && <img src={profile.image} alt={profile.title} />}
                                <div>{profile.description && <b>{profile.description}</b>}<p className="muted mt8">{profile.bio}</p></div>
                            </div>
                            {profile.education.length > 0 && <><div className="sh"><h3>Education</h3></div><ul>{profile.education.map((e) => <li key={e} className="alertrow">{e}</li>)}</ul></>}
                            <p className="faint xs mt16">From <a href={profile.url} target="_blank" rel="noopener noreferrer">Wikipedia</a>, available under CC BY-SA.</p>
                        </>
                    )}
                    {videos.length > 0 && (
                        <><div className="sh"><h3>Videos</h3></div><div className="vids">
                            {videos.map((v) => (
                                <a key={v.id} className="vid" href={v.url || `https://www.youtube.com/watch?v=${v.id}`} target="_blank" rel="noopener noreferrer">
                                    <div className="th"><img src={v.thumbnail} alt="" loading="lazy" /></div>
                                    <b className="small">{new DOMParser().parseFromString(v.title, 'text/html').body.textContent}</b><small>{timeAgo(v.published_at)}</small>
                                </a>
                            ))}
                        </div></>
                    )}
                </div>
            </div>
        </div>
    );
}
