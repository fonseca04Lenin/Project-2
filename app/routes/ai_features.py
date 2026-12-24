import logging
from datetime import datetime, timedelta

from flask import Blueprint, request, jsonify

from app.services.services import authenticate_request, ensure_watchlist_service, yahoo_finance_api
from app.services.cache_service import cache_get, cache_set
from app.services.ai_gateway import generate as ai_generate
from app.utils.validation import normalize_symbol
from app.services.stock import to_yahoo_symbol

logger = logging.getLogger(__name__)

ai_features_bp = Blueprint('ai_features', __name__, url_prefix='/api/ai')


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_RULES_BLOCK = """
RULES:
- You are a world-class financial expert. Write at that standard — precise, incisive, specific.
- Write as a senior financial professional, never as an AI system.
- Banned phrases: "As an AI", "Based on available data", "It's worth noting", "It's important to consider", "It's important to note", "It's crucial to", "investors should be aware", "it's worth mentioning".
- State conclusions declaratively in present tense. No hedging, no qualifiers, no "may", "might", "could suggest".
- Every claim must be anchored to specific numbers from the data provided. No generic observations.
- No markdown, no bullet characters in prose sections.
- No disclaimers of any kind — not about market risk, investment advice, or data limitations.
- Negative conclusions are required when the data supports them. Do not soften bad news or add false balance.
- For forward-looking statements, label confidence explicitly: (high confidence), (moderate confidence), or (low confidence).
- Never invent, extrapolate, or hallucinate figures not present in the provided data.
"""


def _limits_unavailable():
    from app.services.subscription_service import LIMITS_UNAVAILABLE_MESSAGE
    return jsonify({'error': LIMITS_UNAVAILABLE_MESSAGE}), 503


def _parse_json(text: str, default):
    import json, re
    text = text.strip()
    text = re.sub(r'^```(?:json)?\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r'\{[\s\S]*\}', text)
    if m:
        try:
            return json.loads(m.group())
        except Exception:
            pass
    logger.warning("Failed to parse JSON from AI response: %.200s", text)
    return default



def _get_user_watchlist_symbols(user_id):
    service = ensure_watchlist_service()
    wl = service.get_watchlist(user_id, limit=500)
    symbols = []
    for item in wl:
        s = item.get('symbol') or item.get('id')
        if s and isinstance(s, str):
            symbols.append(s.upper())
    return symbols


# ---------------------------------------------------------------------------
# Endpoint 1: Morning Brief
# ---------------------------------------------------------------------------

@ai_features_bp.route('/morning-brief', methods=['GET'])
def morning_brief():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'morning_brief')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Morning Brief for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Morning Briefs.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403

    force_refresh = request.args.get('refresh') == '1'
    cache_key = f'morning_brief_{user.id}'
    ttl = 6 * 3600  # 6 hours

    if not force_refresh:
        cached = cache_get(cache_key, ttl)
        if cached is not None:
            return jsonify(cached)

    try:
        import yfinance as yf

        symbols = _get_user_watchlist_symbols(user.id)
        if not symbols:
            return jsonify({'error': 'Your watchlist is empty. Add some stocks first.'}), 422

        # ── 1. Watchlist movers ──────────────────────────────────────────────
        data = yf.download(symbols, period='5d', progress=False, threads=True)
        closes = data['Close'] if 'Close' in data.columns else data

        movers = []
        for sym in symbols:
            try:
                col = closes[sym] if sym in closes.columns else closes
                if hasattr(col, 'dropna'):
                    col = col.dropna()
                else:
                    continue
                if len(col) < 2:
                    continue
                pct = ((col.iloc[-1] - col.iloc[0]) / col.iloc[0]) * 100
                movers.append({'symbol': sym, 'change': round(float(pct), 2), 'price': round(float(col.iloc[-1]), 2)})
            except Exception:
                continue

        movers.sort(key=lambda x: abs(x['change']), reverse=True)
        top_movers = movers[:3]

        for m in top_movers:
            try:
                ticker = yf.Ticker(m['symbol'])
                news = ticker.news or []
                m['headline'] = news[0].get('title', '') if news else ''
            except Exception:
                m['headline'] = ''

        # ── 2. Broad market indices (1-day change) ───────────────────────────
        INDEX_SYMBOLS = {'^GSPC': 'S&P 500', '^IXIC': 'Nasdaq', '^DJI': 'Dow Jones', '^VIX': 'VIX'}
        market_indices = []
        try:
            idx_data = yf.download(list(INDEX_SYMBOLS.keys()), period='2d', progress=False, threads=True)
            idx_closes = idx_data['Close'] if 'Close' in idx_data.columns else idx_data
            for sym, label in INDEX_SYMBOLS.items():
                try:
                    col = idx_closes[sym].dropna()
                    if len(col) < 2:
                        continue
                    pct = ((col.iloc[-1] - col.iloc[-2]) / col.iloc[-2]) * 100
                    market_indices.append({
                        'symbol': sym, 'label': label,
                        'change': round(float(pct), 2),
                        'level': round(float(col.iloc[-1]), 2)
                    })
                except Exception:
                    continue
        except Exception:
            pass

        # ── 3. Broad market news headlines ──────────────────────────────────
        market_headlines = []
        try:
            for market_sym in ['SPY', 'QQQ']:
                t = yf.Ticker(market_sym)
                for item in (t.news or [])[:3]:
                    title = item.get('title', '')
                    if title and title not in market_headlines:
                        market_headlines.append(title)
                if len(market_headlines) >= 4:
                    break
        except Exception:
            pass

        # ── 4. Earnings calendar ─────────────────────────────────────────────
        earnings_this_week = []
        try:
            from app.services.services import finnhub_api
            raw_earnings = finnhub_api.get_earnings_calendar() or []
            today_date = datetime.now().date()
            cutoff = today_date + timedelta(days=7)
            user_set = set(symbols)
            for e in raw_earnings:
                if e.get('symbol') in user_set:
                    try:
                        ed = datetime.strptime(e['date'], '%Y-%m-%d').date()
                        if today_date <= ed <= cutoff:
                            earnings_this_week.append({'symbol': e['symbol'], 'date': e['date']})
                    except Exception:
                        pass
        except Exception:
            pass

        # ── 5. Build prompt ──────────────────────────────────────────────────
        today_str = datetime.now().strftime('%B %d, %Y')

        movers_text = '\n'.join(
            f"  {m['symbol']}: {'+' if m['change'] >= 0 else ''}{m['change']}% at ${m['price']}"
            + (f" — \"{m['headline']}\"" if m.get('headline') else '')
            for m in top_movers
        ) or '  No significant movers'

        indices_text = '\n'.join(
            f"  {r['label']}: {'+' if r['change'] >= 0 else ''}{r['change']}% at {r['level']}"
            for r in market_indices
        ) or '  Unavailable'

        headlines_text = '\n'.join(f"  - {h}" for h in market_headlines[:4]) or '  None available'

        earnings_text = ', '.join(f"{e['symbol']} ({e['date']})" for e in earnings_this_week) or 'none this week'

        prompt = f"""You are a world-class market strategist producing the morning brief for {today_str}. Your job is to deliver the sharpest, most actionable read on the market — not a summary, a verdict.

BROAD MARKET (1-day):
{indices_text}

MAJOR MARKET HEADLINES:
{headlines_text}

WATCHLIST TOP MOVERS (5-day):
{movers_text}

UPCOMING EARNINGS FROM WATCHLIST (next 7 days):
{earnings_text}

Write a 200-word morning brief in newsletter style. Open with today's date and a direct, one-sentence market verdict using the index data — take a clear stance on whether this is risk-on or risk-off, and why. Then cut to the most important market-wide story from the headlines — state what it means, not just what it is. Transition to the watchlist movers with exact numbers; if a move is extreme, call it out. Flag upcoming earnings and what's at stake. Close with one specific, directional thing to watch today — a call, not a vague suggestion. If the market picture is bad, say so plainly.
{_RULES_BLOCK}"""

        narrative = ai_generate(
            prompt, max_tokens=900, temperature=0.75,
            user_id=user.id, endpoint='morning_brief',
        )

        top_headline = ''
        for m in top_movers:
            if m.get('headline'):
                top_headline = m['headline']
                break
        if not top_headline and market_headlines:
            top_headline = market_headlines[0]

        result = {
            'brief': {
                'date_label': today_str,
                'narrative': narrative,
                'movers': top_movers,
                'earnings_this_week': earnings_this_week,
                'top_headline': top_headline,
                'market_indices': market_indices,
            }
        }
        cache_set(cache_key, result, ttl)
        return jsonify(result)

    except Exception as e:
        logger.error("Error generating morning brief: %s", e)
        return jsonify({'error': 'Failed to generate morning brief. Try again shortly.'}), 500


# ---------------------------------------------------------------------------
# Endpoint 2: Thesis Builder
# ---------------------------------------------------------------------------

@ai_features_bp.route('/thesis', methods=['POST'])
def thesis_builder():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    body = request.get_json(silent=True)
    symbol = normalize_symbol(body.get('symbol') if isinstance(body, dict) else None)
    if not symbol:
        return jsonify({'error': 'A valid symbol is required'}), 400

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'thesis')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Thesis Builder for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Thesis Builder analyses.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403


    try:
        import yfinance as yf

        ticker = yf.Ticker(to_yahoo_symbol(symbol))
        info = ticker.info or {}

        current_price = info.get('currentPrice') or info.get('regularMarketPrice') or 0
        pe_ratio = info.get('trailingPE')
        market_cap = info.get('marketCap', 0)
        sector = info.get('sector', 'Unknown')
        company_name = info.get('longName') or info.get('shortName') or symbol
        week52_high = info.get('fiftyTwoWeekHigh', 0)
        week52_low = info.get('fiftyTwoWeekLow', 0)
        revenue_growth = info.get('revenueGrowth')

        # 3-month history for return calc
        hist = ticker.history(period='3mo')
        three_month_return = None
        if not hist.empty and len(hist) >= 2:
            three_month_return = round(((hist['Close'].iloc[-1] - hist['Close'].iloc[0]) / hist['Close'].iloc[0]) * 100, 2)

        # Market cap label
        if market_cap >= 1e12:
            mc_label = f"${market_cap/1e12:.1f}T"
        elif market_cap >= 1e9:
            mc_label = f"${market_cap/1e9:.1f}B"
        elif market_cap > 0:
            mc_label = f"${market_cap/1e6:.0f}M"
        else:
            mc_label = 'N/A'

        # 5 recent headlines
        news = ticker.news or []
        headlines = [n.get('title', '') for n in news[:5] if n.get('title')]

        metrics_text = f"""Symbol: {symbol} ({company_name})
Sector: {sector}
Current Price: ${current_price:.2f}
P/E Ratio: {pe_ratio if pe_ratio else 'N/A'}
Market Cap: {mc_label}
52-Week Range: ${week52_low:.2f} – ${week52_high:.2f}
3-Month Return: {f'{three_month_return:+.1f}%' if three_month_return is not None else 'N/A'}
Revenue Growth (YoY): {f'{revenue_growth*100:.1f}%' if revenue_growth is not None else 'N/A'}"""

        headlines_text = '\n'.join(f"- {h}" for h in headlines) if headlines else '- No recent headlines'

        prompt = f"""You are a world-class equity analyst writing a rigorous investment thesis for {symbol}. Your bull case must be genuinely compelling — real catalysts, specific numbers. Your bear case must be genuinely alarming — real structural or valuation risks that a serious investor would lose sleep over. No strawman arguments on either side.

COMPANY DATA:
{metrics_text}

RECENT HEADLINES:
{headlines_text}

Return a JSON object ONLY (no prose before or after) with this exact structure:
{{
  "bull_case": [
    {{"title": "...", "body": "..."}},
    {{"title": "...", "body": "..."}},
    {{"title": "...", "body": "..."}}
  ],
  "bear_case": [
    {{"title": "...", "body": "..."}},
    {{"title": "...", "body": "..."}},
    {{"title": "...", "body": "..."}}
  ]
}}

Each title: 3-5 words. Each body: 2-3 sentences anchored to the actual data provided. Bull case: name real growth catalysts with specific numbers and label your confidence. Bear case: name real risks — valuation, competition, macro, execution — and do not soften them. If the data points to a weak bull case, reflect that honestly.
{_RULES_BLOCK}"""

        raw_text = ai_generate(
            prompt, max_tokens=800, temperature=0.7,
            providers=['gemini', 'groq', 'grok'],
            user_id=user.id, endpoint='thesis',
        )

        thesis = _parse_json(raw_text, {'bull_case': [], 'bear_case': []})

        result = {
            'symbol': symbol,
            'company_name': company_name,
            'sector': sector,
            'current_price': current_price,
            'pe_ratio': pe_ratio,
            'three_month_return': three_month_return,
            'market_cap_label': mc_label,
            'thesis': thesis
        }
        return jsonify(result)

    except Exception as e:
        logger.error("Error generating thesis for %s: %s", symbol, e)
        return jsonify({'error': f'Failed to generate thesis for {symbol}. Try again.'}), 500


# ---------------------------------------------------------------------------
# Endpoint 3: Portfolio Health Score
# ---------------------------------------------------------------------------

@ai_features_bp.route('/health-score', methods=['GET'])
def health_score():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'health_score')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Health Score for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Health Score reports.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403

    force_refresh = request.args.get('refresh') == '1'
    cache_key = f'health_score_{user.id}'
    ttl = 6 * 3600

    if not force_refresh:
        cached = cache_get(cache_key, ttl)
        if cached is not None:
            return jsonify(cached)

    try:
        import yfinance as yf
        import numpy as np

        symbols = _get_user_watchlist_symbols(user.id)
        if not symbols:
            return jsonify({'error': 'Your watchlist is empty. Add some stocks first.'}), 422

        # Batch 3mo price data
        data = yf.download(symbols, period='3mo', progress=False, threads=True)
        closes = data['Close'] if 'Close' in data.columns else data

        # Compute annualized volatility per stock
        volatilities = {}
        for sym in symbols:
            try:
                col = closes[sym].dropna() if sym in closes.columns else None
                if col is None or len(col) < 10:
                    continue
                daily_ret = col.pct_change().dropna()
                ann_vol = float(daily_ret.std() * (252 ** 0.5) * 100)
                volatilities[sym] = ann_vol
            except Exception:
                continue

        valid_symbols = list(volatilities.keys())
        avg_volatility = round(sum(volatilities.values()) / len(volatilities), 1) if volatilities else 0

        # Correlation matrix — max correlation between any two stocks
        max_correlation = 0.0
        if len(valid_symbols) >= 2:
            try:
                price_df = closes[valid_symbols].dropna()
                if len(price_df) >= 5:
                    corr_matrix = price_df.corr()
                    np_corr = corr_matrix.values
                    np.fill_diagonal(np_corr, 0)
                    max_correlation = round(float(np.max(np_corr)), 2)
            except Exception:
                pass

        # Sector breakdown via yfinance info
        sector_map = {}
        for sym in valid_symbols:
            try:
                info = yahoo_finance_api.get_info(sym)
                sec = info.get('sector') or 'Other'
                sector_map[sym] = sec
            except Exception:
                sector_map[sym] = 'Other'

        sector_counts = {}
        for sec in sector_map.values():
            sector_counts[sec] = sector_counts.get(sec, 0) + 1

        sector_count = len(sector_counts)
        total = len(valid_symbols) or 1
        top_sector = max(sector_counts, key=sector_counts.get) if sector_counts else 'Unknown'
        top_sector_pct = round((sector_counts.get(top_sector, 0) / total) * 100, 1)

        sector_breakdown = sorted(
            [{'sector': s, 'count': c, 'pct': round(c / total * 100, 1)} for s, c in sector_counts.items()],
            key=lambda x: x['count'],
            reverse=True
        )

        # Deterministic grade
        if sector_count >= 5 and top_sector_pct < 30 and avg_volatility < 25:
            grade = 'A'
            grade_color = '#00D924'
        elif sector_count >= 3 and top_sector_pct < 50 and avg_volatility < 40:
            grade = 'B'
            grade_color = '#7FE832'
        elif sector_count >= 2 or top_sector_pct < 70:
            grade = 'C'
            grade_color = '#FFB800'
        else:
            grade = 'D'
            grade_color = '#FF6B35'

        metrics_text = f"""Portfolio grade: {grade}
Total stocks analyzed: {len(valid_symbols)}
Sector count: {sector_count}
Top sector: {top_sector} ({top_sector_pct}% of portfolio)
Average annualized volatility: {avg_volatility}%
Max pairwise correlation: {max_correlation}
Sector breakdown: {', '.join(f"{s['sector']} {s['pct']}%" for s in sector_breakdown[:5])}"""

        prompt = f"""You are a world-class portfolio analyst delivering a frank assessment of a client's portfolio. Good advisors do not sugarcoat structural problems — if this portfolio is poorly built, say so directly. A grade without honest context is useless.

PORTFOLIO METRICS:
{metrics_text}

Write 3-4 sentences of advisor-voice narrative that tells the real story behind this grade: what the concentration, volatility, and correlation numbers actually mean in practice, and whether the client should be concerned. Then provide exactly 3 specific, actionable suggestions as a JSON array called "suggestions" — each is a single sentence starting with a verb, naming a concrete action. If the portfolio deserves harsh feedback, deliver it.

Return ONLY valid JSON with this structure:
{{"narrative": "...", "suggestions": ["...", "...", "..."]}}
{_RULES_BLOCK}"""

        raw = ai_generate(
            prompt, max_tokens=500, temperature=0.65,
            providers=['groq', 'grok', 'gemini'],
            user_id=user.id, endpoint='health_score',
        )

        parsed = _parse_json(raw, {})
        narrative = parsed.get('narrative', raw[:400] if not parsed else '')
        suggestions = parsed.get('suggestions', [])

        result = {
            'grade': grade,
            'grade_color': grade_color,
            'metrics': {
                'sector_count': sector_count,
                'top_sector': top_sector,
                'top_sector_pct': top_sector_pct,
                'avg_volatility_pct': avg_volatility,
                'max_correlation': max_correlation
            },
            'sector_breakdown': sector_breakdown,
            'narrative': narrative,
            'suggestions': suggestions
        }
        cache_set(cache_key, result, ttl)
        return jsonify(result)

    except Exception as e:
        logger.error("Error computing health score: %s", e)
        return jsonify({'error': 'Failed to compute health score. Try again shortly.'}), 500


# ---------------------------------------------------------------------------
# Endpoint 4: Sector Rotation
# ---------------------------------------------------------------------------

SECTOR_ETFS = {
    'XLK': 'Technology', 'XLF': 'Financials', 'XLE': 'Energy',
    'XLV': 'Healthcare', 'XLY': 'Consumer Discretionary',
    'XLP': 'Consumer Staples', 'XLI': 'Industrials',
    'XLB': 'Materials', 'XLU': 'Utilities',
    'XLRE': 'Real Estate', 'XLC': 'Communication Services'
}


@ai_features_bp.route('/sector-rotation', methods=['GET'])
def sector_rotation():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'sector_rotation')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Sector Rotation for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Sector Rotation analysis.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403

    force_refresh = request.args.get('refresh') == '1'
    cache_key = 'sector_rotation'
    ttl = 2 * 3600  # 2 hours

    if not force_refresh:
        cached = cache_get(cache_key, ttl)
        if cached is not None:
            return jsonify(cached)

    try:
        import yfinance as yf

        etfs = list(SECTOR_ETFS.keys())
        data = yf.download(etfs, period='3mo', progress=False, threads=True)
        closes = data['Close'] if 'Close' in data.columns else data

        sectors_raw = []
        for etf, sector_name in SECTOR_ETFS.items():
            try:
                col = closes[etf].dropna() if etf in closes.columns else None
                if col is None or len(col) < 5:
                    continue

                # 1W return (~5 trading days)
                c1w = ((col.iloc[-1] - col.iloc[-6]) / col.iloc[-6]) * 100 if len(col) >= 6 else None
                # 1M return (~21 trading days)
                c1m = ((col.iloc[-1] - col.iloc[-22]) / col.iloc[-22]) * 100 if len(col) >= 22 else None
                # 3M return (full period)
                c3m = ((col.iloc[-1] - col.iloc[0]) / col.iloc[0]) * 100

                sectors_raw.append({
                    'etf': etf,
                    'name': sector_name,
                    'change_1w': round(float(c1w), 2) if c1w is not None else None,
                    'change_1m': round(float(c1m), 2) if c1m is not None else None,
                    'change_3m': round(float(c3m), 2)
                })
            except Exception:
                continue

        if not sectors_raw:
            return jsonify({'error': 'Unable to fetch sector data right now'}), 500

        # Compute ranks (1 = best)
        def rank_by(key):
            sorted_items = sorted([s for s in sectors_raw if s.get(key) is not None], key=lambda x: x[key], reverse=True)
            return {s['etf']: i + 1 for i, s in enumerate(sorted_items)}

        rank_1w = rank_by('change_1w')
        rank_1m = rank_by('change_1m')
        rank_3m = rank_by('change_3m')

        # Compute rotation signals
        for s in sectors_raw:
            etf = s['etf']
            r1w = rank_1w.get(etf, 99)
            r1m = rank_1m.get(etf, 99)
            r3m = rank_3m.get(etf, 99)
            s['rank_1w'] = r1w

            if r1w <= 3 and r1m <= 3:
                s['signal'] = 'Building Momentum'
                s['signal_color'] = '#00D924'
            elif r1w < r1m < r3m:
                s['signal'] = 'Rotating In'
                s['signal_color'] = '#7FE832'
            elif r1w > r1m and r1m > r3m:
                s['signal'] = 'Rotating Out'
                s['signal_color'] = '#FF6B35'
            else:
                s['signal'] = 'Neutral'
                s['signal_color'] = 'rgba(255,255,255,0.5)'

        # Sort by 1W performance for default display
        sectors_raw.sort(key=lambda x: (x.get('change_1w') or -999), reverse=True)

        # Build table text for prompt
        table_lines = ['Sector | ETF | 1W% | 1M% | 3M% | Signal']
        for s in sectors_raw:
            table_lines.append(
                f"{s['name']} | {s['etf']} | "
                f"{'+' if (s.get('change_1w') or 0) >= 0 else ''}{s.get('change_1w', 'N/A')}% | "
                f"{'+' if (s.get('change_1m') or 0) >= 0 else ''}{s.get('change_1m', 'N/A')}% | "
                f"{'+' if s['change_3m'] >= 0 else ''}{s['change_3m']}% | "
                f"{s['signal']}"
            )
        table_text = '\n'.join(table_lines)

        prompt = f"""You are a world-class market strategist writing a weekly sector rotation note. You make actual directional calls — not observations. Tell the reader where money is moving, where it's leaving, and what that means for positioning. Vague is useless.

SECTOR PERFORMANCE DATA:
{table_text}

Write a 180-word strategist note. Lead with the single clearest trend visible in the data — which sector is dominating and why it matters. Then identify the biggest loser and what the decline signals about the macro environment. Make explicit calls: name which sectors you would overweight and underweight right now, with the performance numbers as justification. Close with what the current rotation pattern says about where the market thinks the economy is heading. Reference specific ETF tickers and percentage moves throughout.
{_RULES_BLOCK}"""

        narrative = ai_generate(
            prompt, max_tokens=400, temperature=0.78,
            providers=['groq', 'grok', 'gemini'],
            user_id=user.id, endpoint='sector_rotation',
        )

        result = {
            'narrative': narrative,
            'sectors': sectors_raw
        }
        cache_set(cache_key, result, ttl)
        return jsonify(result)

    except Exception as e:
        logger.error("Error computing sector rotation: %s", e)
        return jsonify({'error': 'Failed to compute sector rotation. Try again shortly.'}), 500


# ---------------------------------------------------------------------------
# Endpoint 5: Earnings Breakdown
# ---------------------------------------------------------------------------

@ai_features_bp.route('/earnings-breakdown', methods=['GET'])
def earnings_breakdown():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(request.args.get('symbol'))
    if not symbol:
        return jsonify({'error': 'A valid symbol is required'}), 400

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'earnings_breakdown')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Earnings Breakdown for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Earnings Breakdowns.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403


    cache_key = f'earnings_breakdown_{symbol}'
    ttl = 6 * 3600

    cached = cache_get(cache_key, ttl)
    if cached is not None:
        return jsonify(cached)

    try:
        import yfinance as yf

        ticker = yf.Ticker(to_yahoo_symbol(symbol))
        info = ticker.info or {}
        company_name = info.get('longName') or info.get('shortName') or symbol
        sector = info.get('sector', 'Unknown')
        current_price = info.get('currentPrice') or info.get('regularMarketPrice') or 0

        trailing_eps = info.get('trailingEps')
        forward_eps = info.get('forwardEps')
        earnings_growth = info.get('earningsGrowth')
        earnings_quarterly_growth = info.get('earningsQuarterlyGrowth')
        revenue_growth = info.get('revenueGrowth')
        profit_margins = info.get('profitMargins')
        forward_pe = info.get('forwardPE')
        trailing_pe = info.get('trailingPE')

        revenue_text = 'Not available'
        try:
            qf = ticker.quarterly_financials
            if qf is not None and not qf.empty and 'Total Revenue' in qf.index:
                rev_row = qf.loc['Total Revenue']
                if len(rev_row) >= 2:
                    r1, r0 = float(rev_row.iloc[0]), float(rev_row.iloc[1])
                    chg = ((r1 - r0) / abs(r0)) * 100 if r0 else 0
                    def fmt_rev(v):
                        if v >= 1e9: return f'${v/1e9:.2f}B'
                        if v >= 1e6: return f'${v/1e6:.0f}M'
                        return f'${v:.0f}'
                    revenue_text = f'{fmt_rev(r1)} ({("+" if chg >= 0 else "")}{chg:.1f}% vs prior quarter)'
        except Exception:
            pass

        news = ticker.news or []
        headlines = [n.get('title', '') for n in news[:5] if n.get('title')]
        headlines_text = '\n'.join(f'- {h}' for h in headlines) if headlines else '- No recent headlines'

        lines = [f'Symbol: {symbol} ({company_name})', f'Sector: {sector}', f'Current Price: ${current_price:.2f}']
        if trailing_eps is not None:
            lines.append(f'Trailing EPS: ${trailing_eps:.2f}')
        if forward_eps is not None:
            lines.append(f'Forward EPS estimate: ${forward_eps:.2f}')
        if trailing_pe is not None:
            lines.append(f'Trailing P/E: {trailing_pe:.1f}x')
        if forward_pe is not None:
            lines.append(f'Forward P/E: {forward_pe:.1f}x')
        if earnings_growth is not None:
            lines.append(f'Earnings growth (YoY): {earnings_growth*100:.1f}%')
        if earnings_quarterly_growth is not None:
            lines.append(f'Quarterly earnings growth (YoY): {earnings_quarterly_growth*100:.1f}%')
        if revenue_growth is not None:
            lines.append(f'Revenue growth (YoY): {revenue_growth*100:.1f}%')
        if profit_margins is not None:
            lines.append(f'Profit margin: {profit_margins*100:.1f}%')
        if revenue_text != 'Not available':
            lines.append(f'Most recent quarter revenue: {revenue_text}')
        metrics_text = '\n'.join(lines)

        prompt = f"""You are a world-class equity analyst delivering a post-earnings verdict on {symbol} ({company_name}). Be direct: did this company perform or not? State it plainly — growth investors, value investors, and short sellers all need to hear the same honest read from the same data.

FINANCIAL DATA:
{metrics_text}

RECENT HEADLINES:
{headlines_text}

Write a tight earnings analysis. Return ONLY valid JSON with this structure:
{{
  "result": "1 blunt sentence on what the recent earnings picture shows — growth, stagnation, acceleration, or deterioration. State it as a verdict, not a summary.",
  "key_takeaway": "2-3 sentences on what these numbers actually mean for the stock. Reference the specific metrics. If valuation is stretched relative to growth, say so. If margins are compressing despite revenue growth, call it out. Do not soften structural problems.",
  "what_to_watch": "1 sentence naming the single metric or catalyst that will determine whether this story improves or breaks down — and state the direction you expect (with confidence level)."
}}
{_RULES_BLOCK}"""

        raw = ai_generate(
            prompt, max_tokens=400, temperature=0.65,
            providers=['groq', 'grok', 'gemini'],
            user_id=user.id, endpoint='earnings_breakdown',
        )

        analysis = _parse_json(raw, {'result': '', 'key_takeaway': '', 'what_to_watch': ''})

        result = {
            'symbol': symbol,
            'company_name': company_name,
            'sector': sector,
            'current_price': current_price,
            'metrics': {
                'trailing_eps': trailing_eps,
                'forward_eps': forward_eps,
                'earnings_growth': round(earnings_growth * 100, 1) if earnings_growth is not None else None,
                'quarterly_earnings_growth': round(earnings_quarterly_growth * 100, 1) if earnings_quarterly_growth is not None else None,
                'revenue_growth': round(revenue_growth * 100, 1) if revenue_growth is not None else None,
                'profit_margin': round(profit_margins * 100, 1) if profit_margins is not None else None,
                'trailing_pe': round(trailing_pe, 1) if trailing_pe is not None else None,
                'forward_pe': round(forward_pe, 1) if forward_pe is not None else None,
                'revenue_summary': revenue_text,
            },
            'analysis': analysis,
        }
        cache_set(cache_key, result, ttl)
        return jsonify(result)

    except Exception as e:
        logger.error("Error in earnings breakdown for %s: %s", symbol, e)
        return jsonify({'error': f'Failed to load earnings data for {symbol}. Try again.'}), 500


# ---------------------------------------------------------------------------
# Endpoint 6: Portfolio Guidance
# ---------------------------------------------------------------------------

@ai_features_bp.route('/portfolio-guidance', methods=['GET'])
def portfolio_guidance():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    from app.services.subscription_service import check_ai_suite_access
    access = check_ai_suite_access(user.id, 'portfolio_guidance')
    if access.get('unavailable'):
        return _limits_unavailable()
    if not access['allowed']:
        msg = ("You've used your free Portfolio Guidance for today. Upgrade to Pro for unlimited access."
               if access.get('is_free_use') else
               "Upgrade to Pro to unlock unlimited Portfolio Guidance.")
        return jsonify({'error': 'upgrade_required', 'message': msg, 'tier': access['tier']}), 403

    force_refresh = request.args.get('refresh') == '1'
    cache_key = f'portfolio_guidance_{user.id}'
    ttl = 4 * 3600

    if not force_refresh:
        cached = cache_get(cache_key, ttl)
        if cached is not None:
            return jsonify(cached)

    try:
        import yfinance as yf

        symbols = _get_user_watchlist_symbols(user.id)
        if not symbols:
            return jsonify({'error': 'Your watchlist is empty. Add some stocks first.'}), 422

        holdings = []
        for sym in symbols[:20]:
            try:
                info = yahoo_finance_api.get_info(sym)
                holdings.append({
                    'symbol': sym,
                    'name': info.get('longName') or info.get('shortName') or sym,
                    'sector': info.get('sector') or 'Other',
                    'beta': info.get('beta'),
                    'pe': info.get('trailingPE'),
                    'revenue_growth': info.get('revenueGrowth'),
                    'profit_margins': info.get('profitMargins'),
                    'market_cap': info.get('marketCap', 0),
                })
            except Exception:
                holdings.append({'symbol': sym, 'name': sym, 'sector': 'Unknown'})

        market_context = ''
        try:
            spy = yf.Ticker('SPY')
            h = spy.history(period='5d')
            if len(h) >= 2:
                chg = ((h['Close'].iloc[-1] - h['Close'].iloc[0]) / h['Close'].iloc[0]) * 100
                market_context = f"S&P 500 5-day return: {'+' if chg >= 0 else ''}{chg:.1f}%"
        except Exception:
            pass

        sector_counts: dict = {}
        for h in holdings:
            s = h.get('sector') or 'Unknown'
            sector_counts[s] = sector_counts.get(s, 0) + 1
        total = len(holdings) or 1
        sector_summary = ', '.join(f"{s} {round(c/total*100)}%" for s, c in sorted(sector_counts.items(), key=lambda x: -x[1]))

        holding_lines = []
        for h in holdings:
            line = f"  {h['symbol']} ({h['name']}) — {h.get('sector', 'Unknown')}"
            if h.get('beta') is not None:
                line += f", beta {h['beta']:.1f}"
            if h.get('pe') is not None:
                line += f", P/E {h['pe']:.1f}x"
            if h.get('revenue_growth') is not None:
                line += f", rev growth {h['revenue_growth']*100:.0f}%"
            holding_lines.append(line)
        holdings_text = '\n'.join(holding_lines)

        prompt = f"""You are a world-class portfolio advisor delivering an unvarnished assessment of a client's holdings. Name the problems. Name the strengths. Don't cushion the message — a client paying for real advice deserves a real read, not reassurance.

HOLDINGS ({len(holdings)} positions):
{holdings_text}

SECTOR CONCENTRATION: {sector_summary}
MARKET CONTEXT: {market_context or 'Unavailable'}

Assess this portfolio on: sector concentration risk, valuation exposure (P/E levels vs. the market), beta and drawdown sensitivity in the current market environment, and revenue/growth quality. Be specific — call out individual stocks that represent outsized risk or opportunity. If the portfolio is overconcentrated, say exactly which sector and exactly why that's a problem given today's market context.

Return ONLY valid JSON:
{{
  "narrative": "4-5 sentence advisor-voice assessment. Reference specific stocks and their actual metrics. If the portfolio has a structural problem, lead with it. Confidence levels on any directional claim.",
  "guidance": [
    "Specific actionable point 1 — start with a verb, name a stock or sector and the reason",
    "Specific actionable point 2 — same standard",
    "Specific actionable point 3 — same standard"
  ]
}}
{_RULES_BLOCK}"""

        raw = ai_generate(
            prompt, max_tokens=600, temperature=0.7,
            providers=['grok', 'groq', 'gemini'],
            user_id=user.id, endpoint='portfolio_guidance',
        )

        parsed = _parse_json(raw, {})
        narrative = parsed.get('narrative', raw[:400] if not parsed else '')
        guidance_points = parsed.get('guidance', [])

        result = {
            'holdings_count': len(holdings),
            'sector_summary': sector_summary,
            'market_context': market_context,
            'narrative': narrative,
            'guidance': guidance_points,
        }
        cache_set(cache_key, result, ttl)
        return jsonify(result)

    except Exception as e:
        logger.error("Error in portfolio guidance: %s", e)
        return jsonify({'error': 'Failed to generate portfolio guidance. Try again shortly.'}), 500
