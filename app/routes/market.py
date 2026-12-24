import logging
import os
import re
from datetime import datetime, timedelta, timezone

try:
    import zoneinfo
except ImportError:
    try:
        from backports import zoneinfo
    except ImportError:
        zoneinfo = None

from flask import Blueprint, request, jsonify

from app.services.services import (
    authenticate_request, ensure_watchlist_service,
    yahoo_finance_api, finnhub_api,
)
from app.utils.rate_limit import (
    rate_limit, TTLCache, CacheBusy, is_valid_symbol, invalid_symbol_response,
)

logger = logging.getLogger(__name__)

market_bp = Blueprint('market', __name__, url_prefix='/api')

# Cache for market data (10 minute TTL). Concurrent misses share one upstream call.
_market_data_cache = TTLCache(ttl=600)
_analysis_cache = TTLCache(ttl=900, failure_ttl=120)
_screener_cache = TTLCache(ttl=300)
_earnings_cache = TTLCache(ttl=600)
_top_performer_cache = TTLCache(ttl=3600, max_entries=50)

_MAX_SECTOR_SYMBOLS = 200


def generate_ai_reasons_for_movers(movers):
    """Generate AI explanations for why stocks are moving"""
    try:
        from app.services.chat_service import ChatService
        chat_svc = ChatService()

        stocks_info = "\n".join([
            f"- {m['symbol']} ({m['sector']}): {'+' if m['change'] >= 0 else ''}{m['change']}% at ${m['price']}"
            for m in movers
        ])

        prompt = f"""For each of these top moving stocks today, provide a brief 1-sentence explanation of why it might be moving. Be specific and mention likely catalysts like earnings, news, sector trends, or market conditions. Keep each explanation under 20 words.

{stocks_info}

Format your response as:
SYMBOL: reason
(one per line, no extra text)"""

        response = chat_svc.generate_simple_response(prompt)

        reasons = {}
        for line in response.strip().split('\n'):
            if ':' in line:
                parts = line.split(':', 1)
                symbol = parts[0].strip().upper()
                reason = parts[1].strip() if len(parts) > 1 else ''
                reasons[symbol] = reason

        for mover in movers:
            mover['ai_reason'] = reasons.get(mover['symbol'], '')

        logger.info("Generated AI reasons for %s movers", len(reasons))
        return movers

    except Exception as e:
        logger.error("Failed to generate AI reasons: %s", e)
        return movers


def get_real_top_movers():
    """Fetch real top movers using batch download (FAST)"""
    return _market_data_cache.get_or_load('top_movers', _load_top_movers) or []


def _load_top_movers():
    try:
        import yfinance as yf

        stock_universe = [
            'AAPL', 'MSFT', 'GOOGL', 'AMZN', 'META', 'TSLA', 'NVDA', 'AMD',
            'JPM', 'BAC', 'XOM', 'JNJ', 'V', 'WMT', 'DIS', 'NFLX'
        ]

        sector_map = {
            'AAPL': 'Technology', 'MSFT': 'Technology', 'GOOGL': 'Technology',
            'AMZN': 'Consumer Cyclical', 'META': 'Technology', 'TSLA': 'Consumer Cyclical',
            'NVDA': 'Technology', 'AMD': 'Technology', 'JPM': 'Financial Services',
            'BAC': 'Financial Services', 'XOM': 'Energy', 'JNJ': 'Healthcare',
            'V': 'Financial Services', 'WMT': 'Consumer Defensive', 'DIS': 'Communication Services',
            'NFLX': 'Communication Services'
        }

        logger.info("Fetching top movers for %s stocks (batch)...", len(stock_universe))
        data = yf.download(stock_universe, period='5d', progress=False, threads=True)

        top_movers = []
        for symbol in stock_universe:
            try:
                if symbol in data['Close'].columns:
                    closes = data['Close'][symbol].dropna()
                    if len(closes) >= 2:
                        first_close = closes.iloc[0]
                        last_close = closes.iloc[-1]
                        pct_change = ((last_close - first_close) / first_close) * 100

                        top_movers.append({
                            'symbol': symbol,
                            'change': round(pct_change, 2),
                            'sector': sector_map.get(symbol, 'Unknown'),
                            'price': round(last_close, 2)
                        })
            except Exception:
                continue

        top_movers.sort(key=lambda x: abs(x['change']), reverse=True)
        result = top_movers[:5]

        if not result:
            return None
        result = generate_ai_reasons_for_movers(result)

        logger.info("Cached top movers: %s", [m['symbol'] for m in result])

        return result

    except Exception as e:
        logger.error("Error fetching top movers: %s", e)
        return None


def get_real_sector_performance():
    """Fetch real sector performance using batch download (FAST)"""
    return _market_data_cache.get_or_load('sector_performance', _load_sector_performance) or []


def _load_sector_performance():
    try:
        import yfinance as yf

        sector_etfs = {
            'XLK': 'Technology', 'XLF': 'Financials', 'XLE': 'Energy',
            'XLV': 'Healthcare', 'XLY': 'Consumer Discretionary',
            'XLP': 'Consumer Staples', 'XLI': 'Industrials',
            'XLB': 'Materials', 'XLU': 'Utilities',
            'XLRE': 'Real Estate', 'XLC': 'Communication Services'
        }

        symbols = list(sector_etfs.keys())

        logger.info("Fetching sector performance for %s ETFs (batch)...", len(symbols))
        data = yf.download(symbols, period='5d', progress=False, threads=True)

        sector_performance = []
        for symbol, sector_name in sector_etfs.items():
            try:
                if symbol in data['Close'].columns:
                    closes = data['Close'][symbol].dropna()
                    if len(closes) >= 2:
                        first_close = closes.iloc[0]
                        last_close = closes.iloc[-1]
                        pct_change = ((last_close - first_close) / first_close) * 100

                        sector_performance.append({
                            'name': sector_name,
                            'change': round(pct_change, 2),
                            'symbol': symbol
                        })
            except Exception:
                continue

        sector_performance.sort(key=lambda x: x['change'], reverse=True)

        if not sector_performance:
            return None
        logger.info("Cached sector performance: %s sectors", len(sector_performance))

        return sector_performance

    except Exception as e:
        logger.error("Error fetching sector performance: %s", e)
        return None


@market_bp.route('/market-status')
def market_status():
    """Get market status using Eastern Time"""
    origin = request.headers.get('Origin', '')
    logger.debug("GET /api/market-status request from origin: %s", origin)

    try:
        if zoneinfo:
            try:
                et_tz = zoneinfo.ZoneInfo("America/New_York")
            except:
                et_tz = timezone(timedelta(hours=-4))
        else:
            et_tz = timezone(timedelta(hours=-4))

        now_et = datetime.now(et_tz)

        is_weekday = now_et.weekday() < 5
        current_time = now_et.time()
        market_open_time = now_et.replace(hour=9, minute=30, second=0, microsecond=0).time()
        market_close_time = now_et.replace(hour=16, minute=0, second=0, microsecond=0).time()

        is_market_hours = market_open_time <= current_time <= market_close_time
        is_open = is_weekday and is_market_hours

        return jsonify({
            'isOpen': is_open,
            'is_open': is_open,
            'status': 'Market is Open' if is_open else 'Market is Closed'
        })
    except Exception as e:
        logger.error("Error in market_status endpoint: %s", e)
        return jsonify({
            'isOpen': False,
            'is_open': False,
            'status': 'Market status unknown'
        }), 500


def _generate_market_analysis():
    """Ask Grok for the market write-up. Returns the response payload, or None on failure."""
    top_movers = get_real_top_movers()
    sector_performance = get_real_sector_performance()

    market_data = {
        'topMovers': top_movers,
        'upcomingEvents': [],
        'sectorPerformance': sector_performance
    }

    try:
        if not top_movers and not sector_performance:
            raise RuntimeError("no market data to analyse")

        import requests as http_requests

        today_str = datetime.now().strftime('%B %d, %Y')

        movers_lines = []
        for m in top_movers:
            direction = 'up' if m.get('change', 0) >= 0 else 'down'
            movers_lines.append(
                f"  - {m['symbol']} ({m.get('sector','')}) {direction} {abs(m.get('change',0)):.1f}% at ${m.get('price',0):.2f}"
            )
        movers_text = '\n'.join(movers_lines) if movers_lines else '  - No mover data available'

        sector_lines = []
        for s in (sector_performance or [])[:6]:
            direction = '+' if s.get('change', 0) >= 0 else ''
            sector_lines.append(f"  - {s['name']}: {direction}{s.get('change',0):.1f}%")
        sector_text = '\n'.join(sector_lines) if sector_lines else '  - No sector data available'

        prompt = f"""You are a professional financial analyst writing a market update for {today_str}.

Here is REAL market data from today — you MUST reference these specific stocks and sectors:

TOP MOVERS THIS WEEK:
{movers_text}

SECTOR PERFORMANCE (week-to-date):
{sector_text}

Using only the data above, write a 180-word market analysis that:
- Names the specific top-moving stocks and explains likely drivers
- Calls out which sectors are leading or lagging based on the data
- Mentions relevant macro factors (Fed policy, inflation, earnings, geopolitics) that could be influencing these moves
- Gives investors one key thing to watch going forward

RULES:
- Write in flowing paragraphs, NO bullet points or headers
- Reference the actual symbols and % changes from the data provided
- Today's date is {today_str} — you may reference "this week" or "as of {today_str}"
- Do NOT make up stocks or numbers not in the data above
- Write approximately 180 words"""

        xai_api_key = os.environ.get('XAI_API_KEY')
        if not xai_api_key:
            raise Exception("XAI_API_KEY not configured")

        groq_response = http_requests.post(
            'https://api.x.ai/v1/chat/completions',
            headers={
                'Authorization': f'Bearer {xai_api_key}',
                'Content-Type': 'application/json'
            },
            json={
                'model': 'grok-4-1-fast-reasoning',
                'messages': [{'role': 'user', 'content': prompt}],
                'temperature': 0.8,
                'max_tokens': 500
            },
            timeout=30
        )
        groq_response.raise_for_status()
        groq_data = groq_response.json()
        analysis_text = groq_data['choices'][0]['message']['content'].strip()

        if analysis_text:
            analysis_text = re.sub(r'\bundefined\b', '', analysis_text, flags=re.IGNORECASE)
            analysis_text = re.sub(r' {2,}', ' ', analysis_text).strip()

        if not analysis_text:
            return None
        return {
            'analysis': analysis_text,
            'data': market_data,
            'generated_at': datetime.now().isoformat()
        }

    except Exception as e:
        # Type only: request errors can carry credentials or response bodies
        logger.error("Error generating AI market analysis: %s", type(e).__name__)
        return None


@market_bp.route('/market/analysis')
@rate_limit('market-analysis', 30)
def get_market_analysis():
    """Get AI-generated market analysis with trends and insights"""
    try:
        payload = _analysis_cache.get_or_load('analysis', _generate_market_analysis)
    except CacheBusy:
        payload = None
    if payload:
        return jsonify(payload)

    try:
        top_movers = get_real_top_movers()
        sector_performance = get_real_sector_performance()
    except CacheBusy:
        top_movers, sector_performance = [], []

    return jsonify({
        'analysis': None,
        'data': {'topMovers': top_movers, 'upcomingEvents': [], 'sectorPerformance': sector_performance},
        'generated_at': datetime.now().isoformat(),
        'fallback': True
    })


@market_bp.route('/market/top-performer', methods=['GET'])
@rate_limit('top-performer', 10)
def get_top_performer_by_date():
    """Return the top performing stock for a specific date within a universe."""
    try:
        date_str = request.args.get('date', '').strip()
        universe = (request.args.get('universe', 'watchlist') or 'watchlist').lower()
        limit_param = request.args.get('limit')
        try:
            limit = int(limit_param) if limit_param is not None else None
        except Exception:
            limit = None

        if not date_str:
            return jsonify({'error': 'date is required (YYYY-MM-DD)'}), 400
        try:
            date_str = datetime.strptime(date_str, '%Y-%m-%d').strftime('%Y-%m-%d')
        except ValueError:
            return jsonify({'error': 'date must be YYYY-MM-DD'}), 400

        symbols = []
        universe_used = universe

        if universe == 'watchlist':
            user = authenticate_request()
            if not user:
                return jsonify({'error': 'Authentication required'}), 401
            try:
                service = ensure_watchlist_service()
                wl = service.get_watchlist(user.id, limit=500)
            except RuntimeError as e:
                logger.error("Watchlist service unavailable: %s", e)
                return jsonify({'error': 'Watchlist service unavailable'}), 503
            symbols = [item.get('symbol') or item.get('id') for item in wl if item.get('symbol') or item.get('id')]
            symbols = [s.upper() for s in symbols if isinstance(s, str) and len(s) > 0]
        elif universe == 'sp500':
            constituents = finnhub_api.get_index_constituents('^GSPC') or []
            symbols = [s.upper() for s in constituents if isinstance(s, str) and len(s) > 0]
            if not symbols:
                symbols = ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'META', 'GOOGL', 'TSLA', 'AVGO', 'BRK.B', 'LLY']
        else:
            return jsonify({'error': "universe must be 'watchlist' or 'sp500'"}), 400

        if limit:
            symbols = symbols[:max(1, limit)]

        if not symbols:
            return jsonify({'error': f'No symbols found for universe {universe_used}'}), 404

        def find_best():
            best_symbol = None
            best_change = None
            evaluated = 0
            for symbol in symbols:
                try:
                    change_pct = yahoo_finance_api.get_day_change_percent(symbol, date_str)
                    evaluated += 1
                    if best_change is None or change_pct > best_change:
                        best_change = change_pct
                        best_symbol = symbol
                except Exception:
                    continue
            return (best_symbol, best_change, evaluated) if best_symbol else None

        # The S&P 500 scan is public and costs hundreds of lookups, so share and cache it
        if universe == 'sp500':
            best = _top_performer_cache.get_or_load((date_str, len(symbols)), find_best)
        else:
            best = find_best()

        if best is None:
            return jsonify({'error': 'Could not compute top performer for requested date'}), 502
        best_symbol, best_change, evaluated = best

        return jsonify({
            'date': date_str,
            'universe': universe_used,
            'top_symbol': best_symbol,
            'top_change_percent': round(best_change, 2),
            'evaluated_count': evaluated,
            'source': 'Yahoo Finance via yfinance'
        })
    except CacheBusy:
        return jsonify({'error': 'Still computing, please try again shortly'}), 503
    except Exception:
        logger.exception("Failed to compute top performer")
        return jsonify({'error': 'Failed to compute top performer'}), 500


def _get_earnings_raw():
    return _earnings_cache.get_or_load('earnings', lambda: finnhub_api.get_earnings_calendar() or None) or []


@market_bp.route('/market/earnings')
@rate_limit('earnings', 60)
def get_earnings_calendar():
    """Get upcoming earnings dates from Finnhub API"""
    try:
        earnings_raw = _get_earnings_raw()

        earnings_data = []
        for item in earnings_raw:
            earnings_data.append({
                'symbol': item.get('symbol', ''),
                'company_name': item.get('symbol', ''),
                'earnings_date': item.get('date', ''),
                'estimate': item.get('epsEstimate'),
                'actual': item.get('epsActual'),
                'surprise': item.get('epsSurprise'),
                'quarter': item.get('quarter'),
                'year': item.get('year'),
                'hour': item.get('hour', '')
            })

        earnings_data.sort(key=lambda x: x['earnings_date'])

        return jsonify(earnings_data)
    except Exception as e:
        logger.error("Error fetching earnings calendar: %s", e)
        return jsonify([])


@market_bp.route('/market/insider-trading/<symbol>')
@rate_limit('insider-trading', 60)
def get_insider_trading(symbol):
    """Get recent insider trading data for a symbol from Finnhub API"""
    if not is_valid_symbol(symbol):
        return invalid_symbol_response()
    try:
        symbol = symbol.upper()

        transactions_raw = finnhub_api.get_insider_transactions(symbol)

        insider_data = []
        sec_url = 'https://finnhub.io/docs/api/insider-transactions'
        for item in transactions_raw:
            change = item.get('change') or 0
            if not change:
                continue  # no shares changed hands, so neither a buy nor a sell
            transaction_type = 'BUY' if change > 0 else 'SELL'

            insider_data.append({
                'filer_name': item.get('name', 'Unknown'),
                'title': item.get('position', ''),
                'transaction_type': transaction_type,
                'shares': abs(change) if change else item.get('share', 0),
                'price': item.get('transactionPrice', 0),
                'date': item.get('transactionDate', ''),
                'value': abs(change * item.get('transactionPrice', 0)) if change and item.get('transactionPrice') else 0,
                'filing_date': item.get('filingDate', ''),
                'source': 'SEC Form 4 via Finnhub',
                'source_url': sec_url
            })

        insider_data.sort(key=lambda x: x['date'], reverse=True)

        return jsonify(insider_data)
    except Exception as e:
        logger.error("Error fetching insider trading for %s: %s", symbol, e)
        return jsonify([])


@market_bp.route('/market/analyst-ratings/<symbol>')
@rate_limit('analyst-ratings', 60)
def get_analyst_ratings(symbol):
    """Get current analyst ratings and price targets from Finnhub API"""
    if not is_valid_symbol(symbol):
        return invalid_symbol_response()
    try:
        symbol = symbol.upper()

        recommendations = finnhub_api.get_recommendation_trends(symbol)
        price_target_data = finnhub_api.get_price_target(symbol) or {}

        if not recommendations:
            return jsonify(_no_analyst_ratings(symbol))

        latest = recommendations[0] if recommendations else {}

        strong_buy = latest.get('strongBuy', 0)
        buy = latest.get('buy', 0)
        hold = latest.get('hold', 0)
        sell = latest.get('sell', 0)
        strong_sell = latest.get('strongSell', 0)

        total_buy = strong_buy + buy
        total_sell = sell + strong_sell

        if total_buy > total_sell and total_buy > hold:
            consensus = 'BUY'
        elif total_sell > total_buy and total_sell > hold:
            consensus = 'SELL'
        else:
            consensus = 'HOLD'

        analysts = []
        period = latest.get('period', '')

        if strong_buy > 0:
            analysts.append({'firm': f'{strong_buy} Analysts', 'rating': 'STRONG BUY', 'date': period})
        if buy > 0:
            analysts.append({'firm': f'{buy} Analysts', 'rating': 'BUY', 'date': period})
        if hold > 0:
            analysts.append({'firm': f'{hold} Analysts', 'rating': 'HOLD', 'date': period})
        if sell > 0:
            analysts.append({'firm': f'{sell} Analysts', 'rating': 'SELL', 'date': period})
        if strong_sell > 0:
            analysts.append({'firm': f'{strong_sell} Analysts', 'rating': 'STRONG SELL', 'date': period})

        for analyst in analysts:
            analyst['price_target'] = price_target_data.get('targetMean')

        ratings_data = {
            'symbol': symbol,
            'consensus_rating': consensus,
            'price_target_avg': price_target_data.get('targetMean'),
            'price_target_high': price_target_data.get('targetHigh'),
            'price_target_low': price_target_data.get('targetLow'),
            'analysts': analysts,
            'total_analysts': strong_buy + buy + hold + sell + strong_sell,
            'period': period
        }

        return jsonify(ratings_data)
    except Exception as e:
        logger.error("Error fetching analyst ratings for %s: %s", symbol, e)
        return jsonify(_no_analyst_ratings(symbol))


def _no_analyst_ratings(symbol):
    return {
        'symbol': symbol,
        'consensus_rating': None,
        'price_target_avg': None,
        'price_target_high': None,
        'price_target_low': None,
        'analysts': [],
        'total_analysts': 0,
        'period': None,
    }


@market_bp.route('/sectors/batch', methods=['POST'])
def get_sectors_batch():
    """Get sector information for multiple stocks at once"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    data = request.get_json(silent=True)
    symbols = data.get('symbols', []) if isinstance(data, dict) else []

    if not symbols or not isinstance(symbols, list):
        return jsonify({'error': 'Please provide a list of symbols'}), 400

    sectors = {}
    for symbol in symbols[:_MAX_SECTOR_SYMBOLS]:
        if not is_valid_symbol(symbol):
            continue
        try:
            symbol = symbol.upper()
            info = yahoo_finance_api.get_info(symbol)
            sector = info.get('sector', 'Other')
            if sector and sector != 'None' and sector != '-':
                sectors[symbol] = sector
            else:
                sectors[symbol] = 'Other'
        except Exception as e:
            logger.error("Error getting sector for %s: %s", symbol, e)
            sectors[symbol] = 'Other'

    return jsonify(sectors)


_SCREENER_TYPES = {
    'upcoming-earnings', 'daily-price-jumps', 'daily-price-dips',
    'analyst-picks', 'highest-implied-volatility',
}


@market_bp.route('/screener/<screener_type>', methods=['GET'])
@rate_limit('screener', 30)
def stock_screener(screener_type):
    """Return a ranked list of stocks for a given screener category."""
    if screener_type not in _SCREENER_TYPES:
        return jsonify({'error': 'Unknown screener type'}), 400

    def load():
        try:
            return _run_screener(screener_type)
        except Exception as e:
            logger.error("Screener error (%s): %s", screener_type, type(e).__name__)
            return None

    try:
        results = _screener_cache.get_or_load(screener_type, load)
    except CacheBusy:
        return jsonify({'error': 'Screener is still loading, please try again shortly'}), 503

    if results is None:
        return jsonify({'error': 'Could not fetch market data'}), 502
    return jsonify({'screener': screener_type, 'results': results})


def _run_screener(screener_type):
    """Ranked rows for a known screener type, or None if no data came back."""
    STOCK_UNIVERSE = [
        'AAPL', 'MSFT', 'NVDA', 'AMZN', 'META', 'GOOGL', 'TSLA', 'AVGO',
        'JPM', 'LLY', 'V', 'UNH', 'XOM', 'MA', 'JNJ', 'PG', 'COST', 'HD',
        'ABBV', 'MRK', 'CVX', 'CRM', 'NFLX', 'AMD', 'PEP', 'KO', 'WMT',
        'TMO', 'DIS', 'CSCO', 'ADBE', 'ORCL', 'INTC', 'QCOM', 'BAC', 'GS',
        'MS', 'BLK', 'SPGI', 'AMT', 'NEE', 'SO', 'CAT', 'DE', 'RTX', 'BA',
        'F', 'GM', 'UBER', 'LYFT', 'SHOP', 'SQ', 'PYPL', 'COIN', 'MSTR',
    ]

    import yfinance as yf

    if screener_type == 'upcoming-earnings':
        earnings_raw = _get_earnings_raw()
        results = []
        for item in (earnings_raw or [])[:20]:
            results.append({
                'symbol': item.get('symbol', ''),
                'name': item.get('symbol', ''),
                'earnings_date': item.get('date', item.get('earnings_date', '')),
                'estimate': item.get('epsEstimate', item.get('estimate')),
                'hour': item.get('hour', ''),
            })
        results.sort(key=lambda x: x['earnings_date'])
        return results[:20] or None

    # For price-based screeners fetch 2d of data in batch
    data = yf.download(STOCK_UNIVERSE, period='2d', progress=False, threads=True)
    closes = data.get('Close', data.get('Adj Close'))
    volumes = data.get('Volume')

    if closes is None:
        return None

    results = []
    for symbol in STOCK_UNIVERSE:
        try:
            sym_closes = closes[symbol].dropna() if symbol in closes.columns else None
            if sym_closes is None or len(sym_closes) < 2:
                continue
            prev = float(sym_closes.iloc[-2])
            curr = float(sym_closes.iloc[-1])
            if prev == 0:
                continue
            change_pct = round((curr - prev) / prev * 100, 2)
            vol = 0
            if volumes is not None and symbol in volumes.columns:
                vol_vals = volumes[symbol].dropna()
                if len(vol_vals) > 0:
                    vol = int(vol_vals.iloc[-1])
            results.append({
                'symbol': symbol,
                'name': symbol,
                'price': round(curr, 2),
                'change_pct': change_pct,
                'volume': vol,
            })
        except Exception:
            continue

    if screener_type == 'daily-price-jumps':
        results.sort(key=lambda x: x['change_pct'], reverse=True)
    elif screener_type == 'daily-price-dips':
        results.sort(key=lambda x: x['change_pct'])
    elif screener_type == 'analyst-picks':
        # Enrich with finnhub consensus, keep buy-rated stocks
        enriched = []
        for r in results:
            try:
                recs = finnhub_api.get_recommendation_trends(r['symbol'])
                if recs:
                    latest = recs[0]
                    strong_buy = latest.get('strongBuy', 0)
                    buy = latest.get('buy', 0)
                    hold = latest.get('hold', 0)
                    sell = latest.get('sell', 0)
                    strong_sell = latest.get('strongSell', 0)
                    total = strong_buy + buy + hold + sell + strong_sell
                    buy_score = (strong_buy * 2 + buy) / max(total, 1)
                    r['buy_score'] = round(buy_score, 2)
                    r['consensus'] = 'BUY' if (strong_buy + buy) > (hold + sell + strong_sell) else 'HOLD'
                    enriched.append(r)
            except Exception:
                continue
        enriched.sort(key=lambda x: x.get('buy_score', 0), reverse=True)
        return enriched[:20] or None
    elif screener_type == 'highest-implied-volatility':
        # Use beta as IV proxy since full options chain is slow
        iv_results = []
        tickers = yf.Tickers(' '.join(STOCK_UNIVERSE[:25]))
        for symbol in STOCK_UNIVERSE[:25]:
            try:
                info = tickers.tickers[symbol].info
                beta = info.get('beta', None)
                if beta is not None:
                    row = next((r for r in results if r['symbol'] == symbol), None)
                    if row:
                        row['implied_volatility'] = round(abs(beta) * 30, 1)
                        iv_results.append(row)
            except Exception:
                continue
        iv_results.sort(key=lambda x: x.get('implied_volatility', 0), reverse=True)
        return iv_results[:20] or None

    return results[:20] or None


@market_bp.route('/stocks/correlation', methods=['POST'])
def get_stock_correlation():
    """Calculate correlation matrix for a set of stocks using 90 days of historical data"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    data = request.get_json(silent=True)
    symbols = data.get('symbols', []) if isinstance(data, dict) else []

    if not symbols or not isinstance(symbols, list):
        return jsonify({'error': 'Please provide a list of symbols'}), 400

    if len(symbols) > 20:
        return jsonify({'error': 'Maximum 20 symbols allowed'}), 400

    if len(symbols) < 2:
        return jsonify({'error': 'At least 2 symbols required'}), 400

    import pandas as pd

    clean_symbols = []
    for s in symbols:
        s = s.upper().strip() if isinstance(s, str) else ''
        if is_valid_symbol(s):
            clean_symbols.append(s)

    if len(clean_symbols) < 2:
        return jsonify({'error': 'At least 2 valid symbols required'}), 400

    try:
        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')

        price_series = {}
        for sym in clean_symbols:
            hist = yahoo_finance_api.get_historical_data(sym, start_date, end_date)
            if hist and len(hist) > 0:
                price_series[sym] = {entry['date']: entry['close'] for entry in hist}

        if len(price_series) < 2:
            return jsonify({'error': 'Not enough historical data available'}), 400

        df = pd.DataFrame(price_series)
        df = df.dropna()

        if len(df) < 5:
            return jsonify({'error': 'Not enough overlapping trading days'}), 400

        corr = df.corr()
        result_symbols = list(corr.columns)
        matrix = corr.values.tolist()

        return jsonify({
            'symbols': result_symbols,
            'matrix': matrix,
            'period': '90d'
        })

    except Exception as e:
        logger.error("Error calculating correlation: %s", e)
        return jsonify({'error': 'Failed to calculate correlation'}), 500
