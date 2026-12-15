// Learn: a searchable glossary of market terms with worked examples.

import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';

const TERMS: { term: string; group: string; body: string; ex?: string }[] = [
    { term: 'P/E ratio', group: 'Valuation', body: 'Price divided by earnings per share. It tells you how many dollars investors pay for one dollar of yearly profit. Compare it with the company’s own history and with peers in the same sector.', ex: '$150 price ÷ $6 EPS = P/E of 25' },
    { term: 'Forward P/E', group: 'Valuation', body: 'Like P/E, but using analysts’ estimate of next year’s earnings. Lower than the trailing P/E usually means earnings are expected to grow.' },
    { term: 'Market cap', group: 'Valuation', body: 'Share price times shares outstanding: what the whole company is worth on the market. Mega-cap is above $200B, large-cap above $10B, mid-cap above $2B.', ex: '$150 × 2B shares = $300B market cap' },
    { term: 'EPS', group: 'Fundamentals', body: 'Earnings per share: net profit divided by shares outstanding. The trend over several quarters matters more than any single report.' },
    { term: 'Revenue growth', group: 'Fundamentals', body: 'How much sales grew compared with the same period a year earlier. Fast growth can justify a higher P/E, if it lasts.' },
    { term: 'Profit margin', group: 'Fundamentals', body: 'The share of each sales dollar left as profit. Rising margins usually mean pricing power or better efficiency.', ex: '$20 profit on $100 revenue = 20% margin' },
    { term: 'Dividend yield', group: 'Income', body: 'Yearly dividend divided by share price. A very high yield can be a warning that the price has fallen or the dividend may be cut.', ex: '$3 dividend ÷ $100 price = 3% yield' },
    { term: '52-week high / low', group: 'Price', body: 'The highest and lowest price of the past year. Where today’s price sits in that range shows momentum at a glance.' },
    { term: 'Volume', group: 'Price', body: 'How many shares changed hands. Big moves on heavy volume carry more conviction than moves on light volume.' },
    { term: 'Moving average (SMA)', group: 'Technical', body: 'The average closing price over the last N days (20, 50, 200). Price above a rising 200-day average is a common sign of a long-term uptrend.' },
    { term: 'Beta', group: 'Risk', body: 'How much a stock tends to move compared with the market. Beta above 1 swings more than the market; below 1 swings less.', ex: 'Beta 1.5: a 10% market drop has meant about 15% for this stock' },
    { term: 'Volatility', group: 'Risk', body: 'How widely the price moves around. Higher volatility means bigger possible gains and losses over the same period.' },
    { term: 'Implied volatility', group: 'Risk', body: 'The volatility that option prices are betting on. It often rises before earnings and other big events.' },
    { term: 'Correlation', group: 'Risk', body: 'How closely two stocks move together, from −1 (opposite) to +1 (in lockstep). A list full of high correlations is less diversified than it looks.' },
    { term: 'Diversification', group: 'Risk', body: 'Spreading money across companies, sectors and asset types so one bad event doesn’t sink everything.' },
    { term: 'RSI', group: 'Technical', body: 'Relative Strength Index, 0 to 100. Above 70 is often called overbought, below 30 oversold. It is a signal to look closer, not to buy or sell on its own.' },
    { term: 'Market order', group: 'Trading', body: 'Buy or sell right away at the best available price. Fast, but the price can differ slightly from what you saw.' },
    { term: 'Limit order', group: 'Trading', body: 'Buy or sell only at your price or better. You control the price, but the order may never fill.' },
    { term: 'Earnings beat / miss', group: 'Fundamentals', body: 'Whether reported earnings came in above or below analysts’ estimates. The stock often reacts more to guidance than to the beat itself.' },
    { term: 'Sector rotation', group: 'Market', body: 'Money moving from one part of the market to another, for example from tech to energy, often as the economy or interest rates change.' },
    { term: 'Insider trading (Form 4)', group: 'Market', body: 'Legal, reported trades by company executives and directors. Clustered buying is often read as confidence; selling has many ordinary reasons.' },
    { term: 'Analyst rating', group: 'Market', body: 'Brokers’ buy, hold or sell calls with a price target. Useful as a sentiment gauge, but ratings lean positive.' },
    { term: 'Index', group: 'Market', body: 'A basket that tracks part of the market. The S&P 500 holds 500 large US companies; the Nasdaq Composite leans to tech; the Dow tracks 30 blue chips.' },
    { term: 'ETF', group: 'Market', body: 'An exchange-traded fund: a basket of stocks or bonds you can buy like a single share, often tracking an index or sector.' },
];

export default function WhatsWhat() {
    const [q, setQ] = useState('');
    const [group, setGroup] = useState('All');
    const groups = ['All', ...Array.from(new Set(TERMS.map((t) => t.group)))];
    const list = useMemo(() => TERMS.filter((t) => (group === 'All' || t.group === group) && (!q || `${t.term} ${t.body}`.toLowerCase().includes(q.toLowerCase()))), [q, group]);
    return (
        <div className="view">
            <div className="wrap">
                <div className="page-head rise">
                    <div><h1>Learn</h1><div className="sub">{TERMS.length} TERMS IN PLAIN LANGUAGE</div></div>
                    <div className="r"><input className="input" style={{ width: 280 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search a term" aria-label="Search terms" /></div>
                </div>
                <div className="row" style={{ gap: 6 }}>{groups.map((g) => <button key={g} className={`tag ${g === group ? 'on' : ''}`} onClick={() => setGroup(g)}>{g}</button>)}</div>
                <div className="terms mt24">
                    {list.map((t, i) => (
                        <div key={t.term} className="term rise" style={{ animationDelay: `${Math.min(i, 12) * 25}ms` }}>
                            <span className="m xs faint">{t.group.toUpperCase()}</span>
                            <h3>{t.term}</h3>
                            <p>{t.body}</p>
                            {t.ex && <p className="ex">{t.ex}</p>}
                        </div>
                    ))}
                </div>
                {!list.length && <p className="empty">No term matches “{q}”. <Link className="link" to={`/app/assistant?q=${encodeURIComponent(`What does "${q}" mean in investing?`)}`}>Ask Sage instead</Link></p>}
                <p className="mt32 muted">Still unsure? <Link className="link" to="/app/assistant">Ask Sage</Link> to explain any term with a real example.</p>
            </div>
        </div>
    );
}
