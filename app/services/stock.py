import yfinance as yf
from datetime import datetime, timedelta
import requests
import os
import time
import threading
import re
from collections import deque, OrderedDict
from urllib.parse import quote
from typing import Dict, List
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import logging

logger = logging.getLogger(__name__)

# yfinance calls can stall for minutes (Yahoo throttles cloud IPs), and each
# stalled call pins a gunicorn request thread. Run them on a small pool and stop
# waiting after YAHOO_TIMEOUT_SECONDS so callers degrade instead of hanging.
# A stalled call keeps its pool thread busy even after we stop waiting, so after
# any timeout we skip Yahoo for YAHOO_COOLDOWN_SECONDS instead of queueing more
# calls behind the stuck ones.
YAHOO_TIMEOUT_SECONDS = 6
YAHOO_COOLDOWN_SECONDS = 120
_yahoo_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='yahoo')
_yahoo_skip_until = 0.0


def _call_yahoo(fn, label, default):
    global _yahoo_skip_until
    if time.time() < _yahoo_skip_until:
        return default
    future = _yahoo_pool.submit(fn)
    try:
        return future.result(timeout=YAHOO_TIMEOUT_SECONDS)
    except FutureTimeoutError:
        future.cancel()
        _yahoo_skip_until = time.time() + YAHOO_COOLDOWN_SECONDS
        logger.warning("[YAHOO] %s timed out after %ss; skipping Yahoo for %ss",
                       label, YAHOO_TIMEOUT_SECONDS, YAHOO_COOLDOWN_SECONDS)
        return default

# =============================================================================
# SYMBOL VALIDATION AND BOUNDED STORAGE
# =============================================================================
# Symbols come from anonymous visitors and end up in upstream URLs and caches.

_SAFE_SYMBOL = re.compile(r'\^?[A-Za-z0-9][A-Za-z0-9.\-=&]{0,19}')
# Alpaca rejects a whole batch over one malformed symbol (indices like ^GSPC,
# Yahoo-style BRK-B), so only plain US tickers and class shares are sent to it.
_ALPACA_SYMBOL = re.compile(r'[A-Z]{1,6}(\.[A-Z]{1,3})?')

MAX_CACHE_ENTRIES = 1000

_KEY_PARAM = re.compile(r'((?:token|apikey|api_key)=)[^&\s\'")]+', re.IGNORECASE)
_SECRET_ENV = ('FINNHUB_API_KEY', 'ALPHA_VANTAGE_API_KEY', 'FMP_API_KEY',
               'ALPACA_API_KEY', 'ALPACA_SECRET_KEY')


def redact(value):
    """Text of an error with API keys removed. requests puts the full URL,
    query string included, into its exception messages."""
    text = _KEY_PARAM.sub(r'\1***', str(value))
    for name in _SECRET_ENV:
        secret = os.getenv(name, '')
        if len(secret) >= 8:
            text = text.replace(secret, '***')
    return text


# Share classes are written BRK.B by Alpaca and BRK-B by Yahoo. Only A and B are
# converted: other one-letter suffixes such as .L are exchanges.
_DASH_CLASS = re.compile(r'^([A-Z]{1,5})-([AB])$')
_DOT_CLASS = re.compile(r'^([A-Z]{1,5})\.([AB])$')


def to_alpaca_symbol(symbol):
    return _DASH_CLASS.sub(r'\1.\2', symbol)


def to_yahoo_symbol(symbol):
    return _DOT_CLASS.sub(r'\1-\2', symbol)


def is_safe_symbol(symbol):
    return isinstance(symbol, str) and _SAFE_SYMBOL.fullmatch(symbol) is not None


def is_alpaca_symbol(symbol):
    return isinstance(symbol, str) and _ALPACA_SYMBOL.fullmatch(symbol) is not None


class BoundedDict(OrderedDict):
    """A dict that drops its least recently written entry once full."""
    def __init__(self, maxsize=MAX_CACHE_ENTRIES):
        super().__init__()
        self.maxsize = maxsize
        self._write_lock = threading.RLock()

    def __setitem__(self, key, value):
        with self._write_lock:
            super().__setitem__(key, value)
            self.move_to_end(key)
            while len(self) > self.maxsize:
                del self[next(iter(self))]

# =============================================================================
# IMPROVED CIRCUIT BREAKER - Per-Endpoint Tracking
# =============================================================================

class ImprovedCircuitBreaker:
    """
    Circuit breaker with per-endpoint tracking to avoid blocking all requests
    when one endpoint fails.
    """
    def __init__(self, failure_threshold=3, recovery_timeout=30):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        # Track failures per endpoint. Endpoint keys include the symbol.
        self._states = BoundedDict()
        self._lock = threading.Lock()

    @property
    def endpoint_states(self):
        """Snapshot of every tracked endpoint, for monitoring."""
        with self._lock:
            return dict(self._states)

    def call(self, func, endpoint_key='default', *args, **kwargs):
        """Execute function with circuit breaker protection per endpoint"""
        with self._lock:
            state = self._states.get(endpoint_key)

            if state and state['state'] == 'OPEN':
                if time.time() - state['last_failure_time'] > self.recovery_timeout:
                    state['state'] = 'HALF_OPEN'
                    logger.info("[CIRCUIT:%s] HALF_OPEN - testing service", endpoint_key)
                else:
                    raise Exception(f"Circuit breaker OPEN for {endpoint_key}")

        try:
            result = func(*args, **kwargs)
            self._on_success(endpoint_key)
            return result
        except Exception as e:
            self._on_failure(endpoint_key)
            raise e

    def _on_success(self, endpoint_key):
        """Handle successful call"""
        with self._lock:
            state = self._states.get(endpoint_key)
            if not state:
                return
            if state['state'] == 'HALF_OPEN':
                logger.info("[CIRCUIT:%s] Service recovered - CLOSED", endpoint_key)
                state['state'] = 'CLOSED'
            # Only consecutive failures count towards the threshold
            state['failure_count'] = 0

    def _on_failure(self, endpoint_key):
        """Handle failed call"""
        with self._lock:
            state = self._states.get(endpoint_key) or {
                'state': 'CLOSED',
                'failure_count': 0,
                'last_failure_time': None
            }
            self._states[endpoint_key] = state
            state['failure_count'] += 1
            state['last_failure_time'] = time.time()

            if state['failure_count'] >= self.failure_threshold:
                state['state'] = 'OPEN'
                logger.warning("[CIRCUIT:%s] OPEN after %s failures", endpoint_key, state['failure_count'])

    def get_state(self, endpoint_key='default'):
        """Get current state for debugging"""
        with self._lock:
            state = self._states.get(endpoint_key)
            return state['state'] if state else 'CLOSED'

# =============================================================================
# REQUEST QUEUE FOR RATE LIMIT MANAGEMENT
# =============================================================================

class RequestQueue:
    """
    Smart request queue that manages rate limits and prioritizes requests.
    Designed for Alpaca free tier: 200 requests/minute
    """
    def __init__(self, max_requests_per_minute=180):  # Leave buffer for safety
        self.max_requests_per_minute = max_requests_per_minute
        self.request_times = deque()
        self.priority_requests = deque()
        self.normal_requests = deque()
        # Reentrant: get_stats() holds the lock while calling can_make_request()
        # and get_wait_time(), which take it again. A plain Lock deadlocked here and
        # froze every Alpaca price lookup about a minute after each restart.
        self._lock = threading.RLock()
        self.stats = {
            'total_requests': 0,
            'queued_requests': 0,
            'dropped_requests': 0,
            'rate_limited': 0
        }

    def can_make_request(self):
        """Check if we can make a request without exceeding rate limit"""
        with self._lock:
            now = time.time()
            # Remove requests older than 1 minute
            while self.request_times and now - self.request_times[0] > 60:
                self.request_times.popleft()

            return len(self.request_times) < self.max_requests_per_minute

    def record_request(self):
        """Record a request was made"""
        with self._lock:
            self.request_times.append(time.time())
            self.stats['total_requests'] += 1

    def get_wait_time(self):
        """Calculate how long to wait before next request"""
        with self._lock:
            if not self.request_times:
                return 0

            now = time.time()
            oldest_request = self.request_times[0]
            time_since_oldest = now - oldest_request

            if len(self.request_times) >= self.max_requests_per_minute:
                # Need to wait until oldest request expires
                return max(0, 60 - time_since_oldest)

            return 0

    def add_request(self, request_data, priority=False):
        """Add request to queue"""
        with self._lock:
            if priority:
                self.priority_requests.append(request_data)
            else:
                self.normal_requests.append(request_data)
            self.stats['queued_requests'] += 1

    def get_next_request(self):
        """Get next request from queue (priority first)"""
        with self._lock:
            if self.priority_requests:
                self.stats['queued_requests'] -= 1
                return self.priority_requests.popleft()
            elif self.normal_requests:
                self.stats['queued_requests'] -= 1
                return self.normal_requests.popleft()
            return None

    def get_stats(self):
        """Get queue statistics"""
        with self._lock:
            now = time.time()
            recent_requests = sum(1 for t in self.request_times if now - t < 60)
            return {
                **self.stats,
                'requests_last_minute': recent_requests,
                'can_request': self.can_make_request(),
                'wait_time': self.get_wait_time()
            }

# =============================================================================
# SMART CACHE SYSTEM
# =============================================================================

class SmartCache:
    """
    Cache with staleness detection and intelligent invalidation
    """
    def __init__(self, default_ttl=30, maxsize=MAX_CACHE_ENTRIES):
        self.cache = BoundedDict(maxsize)
        self.default_ttl = default_ttl
        self._lock = threading.Lock()

    def get(self, key, max_age=None):
        """Get cached value if not stale"""
        with self._lock:
            if key not in self.cache:
                return None

            data, timestamp = self.cache[key]
            age = time.time() - timestamp
            max_age = max_age or self.default_ttl

            if age < max_age:
                return data
            else:
                # Stale data, remove it
                del self.cache[key]
                return None

    def set(self, key, value):
        """Set cached value with current timestamp"""
        with self._lock:
            self.cache[key] = (value, time.time())

    def invalidate(self, key):
        """Manually invalidate a cache entry"""
        with self._lock:
            if key in self.cache:
                del self.cache[key]

    def clear(self):
        """Clear entire cache"""
        with self._lock:
            self.cache.clear()

    def get_age(self, key):
        """Get age of cached item in seconds"""
        with self._lock:
            if key not in self.cache:
                return None
            _, timestamp = self.cache[key]
            return time.time() - timestamp

class NewsAPI:
    def __init__(self):
        self.api_key = os.getenv('FINNHUB_API_KEY', 'demo')
        self.base_url = 'https://finnhub.io/api/v1'

    def _format_article(self, article):
        ts = article.get('datetime', 0)
        try:
            published_at = datetime.utcfromtimestamp(ts).strftime('%Y-%m-%dT%H:%M:%SZ') if ts else ''
        except Exception:
            published_at = ''
        return {
            'title': article.get('headline', ''),
            'link': article.get('url', ''),
            'published_at': published_at,
            'source': article.get('source', 'Finnhub'),
            'summary': article.get('summary', ''),
            'image_url': article.get('image', '')
        }

    def _dedupe_images(self, news_items):
        """Clear duplicate image URLs so the frontend falls back to its placeholder."""
        seen = set()
        for item in news_items:
            url = item.get('image_url', '')
            if url and url in seen:
                item['image_url'] = ''
            elif url:
                seen.add(url)
        return news_items

    def get_market_news(self, limit=10, query=None, page=1):
        """Get general market news from Finnhub"""
        try:
            url = f'{self.base_url}/news'
            params = {'category': 'general', 'token': self.api_key}
            response = requests.get(url, params=params, timeout=5)
            if response.status_code == 200:
                articles = response.json()
                if not isinstance(articles, list):
                    return []

                news_items = self._dedupe_images(
                    [self._format_article(a) for a in articles if a.get('headline')]
                )

                if query and query.strip():
                    q = query.strip().lower()
                    news_items = [
                        item for item in news_items
                        if q in item['title'].lower() or q in item['summary'].lower()
                    ]

                start = (page - 1) * limit
                return news_items[start:start + limit]
            else:
                logger.error("Finnhub news error: %s", response.status_code)
                return []
        except Exception as e:
            logger.error("Error fetching market news: %s", redact(e))
            return []

    def get_company_news(self, symbol, limit=5, page=1):
        """Get company-specific news from Finnhub"""
        try:
            to_date = datetime.now().strftime('%Y-%m-%d')
            from_date = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')

            url = f'{self.base_url}/company-news'
            params = {
                'symbol': symbol,
                'from': from_date,
                'to': to_date,
                'token': self.api_key
            }
            response = requests.get(url, params=params, timeout=5)
            if response.status_code == 200:
                articles = response.json()
                if not isinstance(articles, list):
                    return []

                news_items = self._dedupe_images(
                    [self._format_article(a) for a in articles if a.get('headline')]
                )

                start = (page - 1) * limit
                return news_items[start:start + limit]
            else:
                logger.error("Finnhub company news error for %s: %s", symbol, response.status_code)
                return []
        except Exception as e:
            logger.error("Error fetching company news for %s: %s", symbol, redact(e))
            return []


# =============================================================================
# STOCKTWITS API - Free social sentiment for stocks
# =============================================================================

class StocktwitsAPI:
    """
    Stocktwits API integration for fetching social sentiment and messages about stocks.
    Free API - no authentication required for public streams.
    """

    def __init__(self):
        self.base_url = "https://api.stocktwits.com/api/2"
        self.cache = BoundedDict(500)
        self.cache_ttl = 60  # Cache for 60 seconds to avoid rate limiting

    def get_stock_messages(self, symbol, limit=15, max_id=None):
        """
        Get recent Stocktwits messages for a stock symbol.

        Args:
            symbol: Stock symbol (e.g., 'AAPL')
            limit: Number of messages to return (max 30)
            max_id: Message ID cursor for pagination (returns messages older than this ID)

        Returns:
            Dictionary with messages list and cursor info for pagination
        """
        symbol = symbol.upper()
        if not is_safe_symbol(symbol):
            return {'messages': [], 'cursor': None, 'has_more': False}
        cache_key = f"stocktwits:{symbol}"

        # Only use cache for initial load (no max_id), not for pagination
        if max_id is None and cache_key in self.cache:
            cached_data, cached_time = self.cache[cache_key]
            if time.time() - cached_time < self.cache_ttl:
                messages = cached_data['messages'][:limit]
                return {
                    'messages': messages,
                    'cursor': messages[-1]['id'] if messages else None,
                    'has_more': len(cached_data['messages']) > limit
                }

        try:
            url = f"{self.base_url}/streams/symbol/{quote(symbol, safe='')}.json"
            params = {}
            if max_id:
                params['max'] = max_id

            headers = {
                'User-Agent': 'StockWatchlistApp/1.0'
            }

            response = requests.get(url, headers=headers, params=params, timeout=5)

            if response.status_code == 200:
                data = response.json()
                messages = []

                for msg in data.get('messages', [])[:30]:  # Get up to 30 for caching
                    # Parse sentiment
                    sentiment = None
                    sentiment_label = 'Neutral'
                    if msg.get('entities', {}).get('sentiment'):
                        sentiment = msg['entities']['sentiment'].get('basic')
                        if sentiment == 'Bullish':
                            sentiment_label = 'Bullish'
                        elif sentiment == 'Bearish':
                            sentiment_label = 'Bearish'

                    # Parse timestamp
                    created_at = msg.get('created_at', '')
                    try:
                        # Stocktwits format: "2024-01-25T12:30:45Z"
                        dt = datetime.strptime(created_at, '%Y-%m-%dT%H:%M:%SZ')
                        time_ago = self._get_time_ago(dt)
                    except:
                        time_ago = 'recently'

                    # Get user info
                    user = msg.get('user', {})

                    messages.append({
                        'id': msg.get('id'),
                        'body': msg.get('body', ''),
                        'sentiment': sentiment_label,
                        'created_at': created_at,
                        'time_ago': time_ago,
                        'user': {
                            'username': user.get('username', 'Anonymous'),
                            'name': user.get('name', ''),
                            'avatar_url': user.get('avatar_url', ''),
                            'followers': user.get('followers', 0),
                            'official': user.get('official', False)
                        },
                        'likes_count': msg.get('likes', {}).get('total', 0),
                        'replies_count': msg.get('conversation', {}).get('replies', 0) if msg.get('conversation') else 0
                    })

                # Cache the results (only for initial load, not pagination)
                if max_id is None:
                    self.cache[cache_key] = ({'messages': messages}, time.time())

                # Get cursor for next page (last message ID)
                result_messages = messages[:limit]
                cursor = result_messages[-1]['id'] if result_messages else None

                return {
                    'messages': result_messages,
                    'cursor': cursor,
                    'has_more': len(messages) >= limit  # If we got full limit, likely more available
                }

            elif response.status_code == 404:
                logger.error("Stocktwits: Symbol %s not found", symbol)
                return {'messages': [], 'cursor': None, 'has_more': False}
            elif response.status_code == 429:
                logger.warning("Stocktwits: Rate limited")
                return self._get_cached_or_empty_dict(cache_key, limit)
            else:
                print(f"Stocktwits API error: {response.status_code}")
                return self._get_cached_or_empty_dict(cache_key, limit)

        except requests.exceptions.Timeout:
            print(f"Stocktwits: Request timeout for {symbol}")
            return self._get_cached_or_empty_dict(cache_key, limit)
        except Exception as e:
            print(f"Stocktwits error for {symbol}: {redact(e)}")
            return self._get_cached_or_empty_dict(cache_key, limit)

    def get_trending_symbols(self, limit=10):
        """Get trending stock symbols on Stocktwits"""
        try:
            url = f"{self.base_url}/trending/symbols.json"
            headers = {
                'User-Agent': 'StockWatchlistApp/1.0'
            }

            response = requests.get(url, headers=headers, timeout=5)

            if response.status_code == 200:
                data = response.json()
                symbols = []

                for sym in data.get('symbols', [])[:limit]:
                    symbols.append({
                        'symbol': sym.get('symbol', ''),
                        'title': sym.get('title', ''),
                        'watchlist_count': sym.get('watchlist_count', 0)
                    })

                return symbols
            else:
                return []

        except Exception as e:
            print(f"Stocktwits trending error: {redact(e)}")
            return []

    def get_symbol_sentiment(self, symbol):
        """Get overall sentiment summary for a symbol"""
        symbol = symbol.upper()
        if not is_safe_symbol(symbol):
            return None

        try:
            url = f"{self.base_url}/streams/symbol/{quote(symbol, safe='')}.json"
            headers = {
                'User-Agent': 'StockWatchlistApp/1.0'
            }

            response = requests.get(url, headers=headers, timeout=5)

            if response.status_code == 200:
                data = response.json()
                symbol_info = data.get('symbol', {})

                return {
                    'symbol': symbol,
                    'watchlist_count': symbol_info.get('watchlist_count', 0),
                    'message_volume': len(data.get('messages', [])),
                    'sentiment': self._calculate_sentiment(data.get('messages', []))
                }
            else:
                return None

        except Exception as e:
            print(f"Stocktwits sentiment error for {symbol}: {redact(e)}")
            return None

    def _calculate_sentiment(self, messages):
        """Calculate overall sentiment from messages"""
        bullish = 0
        bearish = 0
        neutral = 0

        for msg in messages:
            sentiment = msg.get('entities', {}).get('sentiment', {}).get('basic')
            if sentiment == 'Bullish':
                bullish += 1
            elif sentiment == 'Bearish':
                bearish += 1
            else:
                neutral += 1

        total = bullish + bearish + neutral
        if total == 0:
            return {'bullish_percent': 0, 'bearish_percent': 0, 'neutral_percent': 0}

        return {
            'bullish_percent': round((bullish / total) * 100, 1),
            'bearish_percent': round((bearish / total) * 100, 1),
            'neutral_percent': round((neutral / total) * 100, 1),
            'total_messages': total
        }

    def _get_time_ago(self, dt):
        """Convert datetime to human-readable 'time ago' string"""
        now = datetime.utcnow()
        diff = now - dt

        seconds = diff.total_seconds()

        if seconds < 60:
            return 'just now'
        elif seconds < 3600:
            minutes = int(seconds / 60)
            return f'{minutes}m ago'
        elif seconds < 86400:
            hours = int(seconds / 3600)
            return f'{hours}h ago'
        elif seconds < 604800:
            days = int(seconds / 86400)
            return f'{days}d ago'
        else:
            return dt.strftime('%b %d')

    def _get_cached_or_empty(self, cache_key, limit):
        """Return cached data if available, otherwise empty list"""
        if cache_key in self.cache:
            cached_data, _ = self.cache[cache_key]
            return cached_data[:limit]
        return []

    def _get_cached_or_empty_dict(self, cache_key, limit):
        """Return cached data in dict format if available, otherwise empty dict"""
        if cache_key in self.cache:
            cached_data, _ = self.cache[cache_key]
            messages = cached_data.get('messages', [])[:limit]
            return {
                'messages': messages,
                'cursor': messages[-1]['id'] if messages else None,
                'has_more': len(cached_data.get('messages', [])) > limit
            }
        return {'messages': [], 'cursor': None, 'has_more': False}


# =============================================================================
# YAHOO FINANCE API (unchanged core, added caching)
# =============================================================================

class YahooFinanceAPI:
    def __init__(self):
        self.cache = SmartCache(default_ttl=30)  # 30s cache for real-time data consistency

    def search_stocks(self, query, limit=10):
        """Search stocks by name or symbol"""
        cache_key = f"search:{query}:{limit}"
        # Search results can be cached longer (5min) as they change less frequently
        cached = self.cache.get(cache_key, max_age=300)
        if cached:
            return cached

        try:
            url = "https://query2.finance.yahoo.com/v1/finance/search"
            params = {
                "q": query,
                "quotesCount": limit,
                "newsCount": 0,
                "lang": "en"
            }
            response = requests.get(url, params=params, timeout=3)
            if response.status_code == 200:
                data = response.json()
                results = []
                for item in data.get("quotes", []):
                    if item.get("quoteType") in ["EQUITY", "ETF", "MUTUALFUND"]:
                        results.append({
                            "symbol": item.get("symbol", ""),
                            "name": item.get("shortname", "") or item.get("longname", ""),
                            "exchange": item.get("exchange", ""),
                            "type": item.get("quoteType", "")
                        })

                if not results:
                    print("Yahoo API returned no results, using fallback")
                    results = self.get_fallback_search_results(query, limit)

                self.cache.set(cache_key, results)
                return results
            else:
                print("Yahoo search error:", response.status_code)
                return self.get_fallback_search_results(query, limit)
        except Exception as e:
            print("Error searching stocks:", redact(e))
            return self.get_fallback_search_results(query, limit)

    def get_fallback_search_results(self, query, limit=10):
        """Fallback search using predefined popular stocks"""
        query_lower = query.lower()

        # Popular stocks database (truncated for space)
        popular_stocks = [
            {"symbol": "AAPL", "name": "Apple Inc.", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "MSFT", "name": "Microsoft Corporation", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "GOOGL", "name": "Alphabet Inc.", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "AMZN", "name": "Amazon.com Inc.", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "TSLA", "name": "Tesla Inc.", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "NVDA", "name": "NVIDIA Corporation", "exchange": "NASDAQ", "type": "EQUITY"},
            {"symbol": "META", "name": "Meta Platforms Inc.", "exchange": "NASDAQ", "type": "EQUITY"},
        ]

        results = []
        for stock in popular_stocks:
            if (query_lower in stock["symbol"].lower() or
                query_lower in stock["name"].lower()):
                results.append(stock)
                if len(results) >= limit:
                    break

        return results

    def get_real_time_data(self, symbol):
        """Get real-time data with caching"""
        if not is_safe_symbol(symbol):
            return None
        cache_key = f"price:{symbol}"
        cached = self.cache.get(cache_key, max_age=30)  # 30s cache for prices
        if cached:
            return cached

        return _call_yahoo(lambda: self._fetch_real_time_data(symbol, cache_key), f"price for {symbol}", None)

    def _fetch_real_time_data(self, symbol, cache_key):
        try:
            stock = yf.Ticker(to_yahoo_symbol(symbol))
            info = stock.info

            # Try different price fields
            price = None
            if 'currentPrice' in info and info['currentPrice'] is not None:
                price = info['currentPrice']
            elif 'regularMarketPrice' in info and info['regularMarketPrice'] is not None:
                price = info['regularMarketPrice']
            elif 'regularMarketPreviousClose' in info and info['regularMarketPreviousClose'] is not None:
                price = info['regularMarketPreviousClose']

            name = info.get('longName', symbol)
            if not name or name == symbol:
                name = info.get('shortName', symbol)

            if price is None:
                print(f"Could not find price data for {symbol}")
                return None

            result = {
                'name': name,
                'price': float(price)
            }

            self.cache.set(cache_key, result)
            return result

        except Exception as e:
            print(f"Error retrieving real-time data for {symbol}: {redact(e)}")
            return None

    def get_info(self, symbol):
        """Get comprehensive company information"""
        if not is_safe_symbol(symbol):
            return {}
        cache_key = f"info:{symbol}"
        cached = self.cache.get(cache_key, max_age=300)  # 5 min cache
        if cached:
            return cached

        return _call_yahoo(lambda: self._fetch_info(symbol, cache_key), f"info for {symbol}", {})

    def _fetch_info(self, symbol, cache_key):
        try:
            stock = yf.Ticker(to_yahoo_symbol(symbol))
            time.sleep(0.2)

            info = stock.info

            if not info or len(info) == 0:
                time.sleep(0.5)
                info = stock.info

            if info and isinstance(info, dict) and len(info) > 0:
                self.cache.set(cache_key, info)
                return info
            else:
                print(f"Warning: Empty or invalid info returned for {symbol}")
                return {}

        except Exception as e:
            print(f"Error retrieving info for {symbol}: {redact(e)}")
            return {}

    def get_historical_data(self, symbol, start_date, end_date):
        """Get historical data"""
        if not is_safe_symbol(symbol):
            return None
        return _call_yahoo(
            lambda: self._fetch_historical_data(symbol, start_date, end_date),
            f"history for {symbol}",
            None,
        )

    def _fetch_historical_data(self, symbol, start_date, end_date):
        try:
            stock = yf.Ticker(to_yahoo_symbol(symbol))
            hist = stock.history(start=start_date, end=end_date)

            if hist.empty:
                print(f"No historical data available for {symbol}")
                return None

            historical_data = []
            for date, row in hist.iterrows():
                historical_data.append({
                    'date': date.strftime('%Y-%m-%d'),
                    'close': float(row['Close'])
                })

            return historical_data

        except Exception as e:
            print(f"Error retrieving historical data for {symbol}: {redact(e)}")
            return None

    def get_ohlcv_data(self, symbol, start_date, end_date, interval='1d'):
        """Get OHLCV (Open, High, Low, Close, Volume) historical data for charts"""
        if not is_safe_symbol(symbol):
            return None
        try:
            stock = yf.Ticker(to_yahoo_symbol(symbol))
            hist = stock.history(start=start_date, end=end_date, interval=interval)

            if hist.empty:
                print(f"No OHLCV data available for {symbol}")
                return None

            ohlcv_data = []
            for date, row in hist.iterrows():
                ohlcv_data.append({
                    'date': date.strftime('%Y-%m-%d') if interval == '1d' else date.strftime('%Y-%m-%d %H:%M'),
                    'open': float(row['Open']),
                    'high': float(row['High']),
                    'low': float(row['Low']),
                    'close': float(row['Close']),
                    'volume': int(row['Volume']) if row['Volume'] else 0
                })

            return ohlcv_data

        except Exception as e:
            print(f"Error retrieving OHLCV data for {symbol}: {redact(e)}")
            return None

    def get_day_change_percent(self, symbol: str, date_str: str) -> float:
        """Compute close-to-close percent change for a specific trading date"""
        if not is_safe_symbol(symbol):
            return 0.0
        try:
            target_date = datetime.strptime(date_str, "%Y-%m-%d")
            end_date = (target_date + timedelta(days=1)).strftime("%Y-%m-%d")
            start_date = (target_date - timedelta(days=10)).strftime("%Y-%m-%d")

            stock = yf.Ticker(to_yahoo_symbol(symbol))
            hist = stock.history(start=start_date, end=end_date)
            if hist is None or hist.empty or len(hist) < 2:
                return 0.0

            closes = hist["Close"].dropna()
            if len(closes) < 2:
                return 0.0

            close_today = closes.iloc[-1]
            close_prev = closes.iloc[-2]
            if close_prev and close_prev > 0:
                return float((close_today / close_prev - 1.0) * 100.0)
            return 0.0
        except Exception as e:
            print(f"Error computing day change percent for {symbol} on {date_str}: {redact(e)}")
            return 0.0

# =============================================================================
# STOCK CLASS (unchanged)
# =============================================================================

class Stock:
    def __init__(self, symbol, api=None):
        self.symbol = symbol.upper()
        self.name = ""
        self.price = 0.0
        self.previous_price = 0.0
        self.api = api

    def retrieve_data(self):
        if not self.api:
            self.name = f"No API configured for {self.symbol}"
            return

        data = self.api.get_real_time_data(self.symbol)
        if data:
            self.name = data['name']
            self.previous_price = self.price
            self.price = data['price']
            self.prev_close = data.get('prev_close')
        else:
            self.name = f"Stock '{self.symbol}' not found"

    def retrieve_historical_data(self, start_date, end_date):
        if not self.api:
            return None, None

        data = self.api.get_historical_data(self.symbol, start_date, end_date)
        if data:
            return [entry['date'] for entry in data], [entry['close'] for entry in data]
        else:
            return None, None

    def __str__(self):
        return f"{self.name} Price: ${self.price:.2f}"

# =============================================================================
# IMPROVED ALPACA API WITH REQUEST QUEUE AND BETTER RATE LIMITING
# =============================================================================

class ImprovedAlpacaAPI:
    """
    Improved Alpaca API client with:
    - Request queue for rate limit management
    - Per-endpoint circuit breakers
    - Smart caching
    - Optimized retry logic
    - Batch request support
    """
    def __init__(self, api_key=None, secret_key=None, base_url=None):
        self.api_key = api_key or os.getenv('ALPACA_API_KEY')
        self.secret_key = secret_key or os.getenv('ALPACA_SECRET_KEY')
        self.base_url = base_url or os.getenv('ALPACA_DATA_URL', 'https://data.alpaca.markets/v2')

        # Initialize improved components
        self.request_queue = RequestQueue(max_requests_per_minute=180)  # Stay under 200 limit
        self.circuit_breaker = ImprovedCircuitBreaker(failure_threshold=3, recovery_timeout=30)
        self.cache = SmartCache(default_ttl=30)  # 30s cache for prices
        self._company_name_cache = BoundedDict(2000)

        if not self.api_key or not self.secret_key:
            print("[ALPACA] Warning: API keys not set")
        else:
            print(f"[ALPACA] Initialized with improved rate limiting")
            print(f"   Max requests/min: {self.request_queue.max_requests_per_minute}")

    def _get_headers(self):
        """Get authentication headers"""
        return {
            'APCA-API-KEY-ID': self.api_key,
            'APCA-API-SECRET-KEY': self.secret_key
        }

    def _wait_for_rate_limit(self):
        """Wait if necessary to respect rate limits"""
        wait_time = self.request_queue.get_wait_time()
        if wait_time > 0:
            print(f"⏳ [ALPACA] Rate limit - waiting {wait_time:.1f}s")
            time.sleep(wait_time)

    def get_real_time_data(self, symbol, use_cache=True):
        """
        Get real-time stock data with improved retry logic and caching
        """
        if not self.api_key or not self.secret_key or not is_alpaca_symbol(symbol):
            return None

        # Check cache first
        if use_cache:
            cache_key = f"price:{symbol}"
            cached = self.cache.get(cache_key, max_age=30)
            if cached:
                print(f"📦 [ALPACA] Cache hit for {symbol}")
                return cached

        # Check circuit breaker
        endpoint_key = f"snapshot:{symbol}"
        if self.circuit_breaker.get_state(endpoint_key) == 'OPEN':
            print(f"🚫 [ALPACA] Circuit breaker OPEN for {symbol}")
            return None

        # Wait for rate limit
        self._wait_for_rate_limit()

        def _fetch():
            # Single attempt with optimized timeout
            timeout = 4  # Reduced from 8-10s
            print(f"🔵 [ALPACA] Fetching {symbol} (timeout: {timeout}s)...")

            # Try snapshot endpoint (most reliable)
            try:
                url = f'{self.base_url}/stocks/{symbol}/snapshot'
                headers = self._get_headers()

                response = requests.get(url, headers=headers, timeout=timeout)
                self.request_queue.record_request()

                if response.status_code == 200:
                    data = response.json()
                    latest_trade = data.get('latestTrade', {})
                    price = latest_trade.get('p')

                    if not price:
                        daily_bar = data.get('dailyBar', {})
                        price = daily_bar.get('c')

                    if price:
                        name = self._get_company_name(symbol, timeout)
                        prev_close = (data.get('prevDailyBar') or {}).get('c')
                        result = {
                            'name': name or symbol,
                            'price': float(price),
                            'prev_close': float(prev_close) if prev_close else None,
                        }
                        print(f"[ALPACA] {symbol}: ${float(price):.2f}")

                        # Cache the result
                        cache_key = f"price:{symbol}"
                        self.cache.set(cache_key, result)

                        return result
                    else:
                        print(f"[ALPACA] {symbol}: No price data")
                        return None

                elif response.status_code == 404:
                    print(f"[ALPACA] {symbol} not found")
                    return None

                elif response.status_code == 429:
                    print(f"[ALPACA] Rate limited for {symbol}")
                    self.request_queue.stats['rate_limited'] += 1
                    raise Exception(f"Rate limited: {response.status_code}")

                else:
                    print(f"[ALPACA] {symbol}: HTTP {response.status_code}")
                    raise Exception(f"API error: {response.status_code}")

            except requests.exceptions.Timeout:
                print(f"[ALPACA] Timeout for {symbol}")
                raise Exception(f"Timeout after {timeout}s")

        try:
            return self.circuit_breaker.call(_fetch, endpoint_key=endpoint_key)
        except Exception as e:
            print(f"🚫 [ALPACA] Failed for {symbol}: {redact(e)}")
            return None

    def get_batch_snapshots(self, symbols: List[str], use_cache=True) -> Dict:
        """
        Get snapshot data for multiple symbols in a single API call
        THIS IS THE KEY OPTIMIZATION - Use this instead of individual calls!
        """
        if not self.api_key or not self.secret_key:
            return {}

        symbols = [s for s in symbols if is_alpaca_symbol(s)]
        if not symbols:
            return {}

        # Check cache first and filter out cached symbols
        results = {}
        symbols_to_fetch = []

        if use_cache:
            for symbol in symbols:
                cache_key = f"price:{symbol}"
                cached = self.cache.get(cache_key, max_age=30)
                if cached:
                    results[symbol] = cached
                else:
                    symbols_to_fetch.append(symbol)
        else:
            symbols_to_fetch = symbols

        if not symbols_to_fetch:
            return results

        # Check circuit breaker
        endpoint_key = "batch_snapshots"
        if self.circuit_breaker.get_state(endpoint_key) == 'OPEN':
            return results

        # Wait for rate limit
        self._wait_for_rate_limit()

        def _batch_fetch():
            timeout = 6  # Optimized timeout
            symbols_str = ','.join(symbols_to_fetch)
            url = f'{self.base_url}/stocks/snapshots'
            params = {'symbols': symbols_str}
            headers = self._get_headers()

            print(f"🔵 [ALPACA BATCH] Fetching {len(symbols_to_fetch)} symbols...")

            response = requests.get(url, headers=headers, params=params, timeout=timeout)
            self.request_queue.record_request()

            if response.status_code == 200:
                data = response.json()

                for symbol in symbols_to_fetch:
                    symbol_data = data.get(symbol, {})
                    if not symbol_data:
                        continue

                    latest_trade = symbol_data.get('latestTrade', {})
                    price = latest_trade.get('p')

                    if not price:
                        daily_bar = symbol_data.get('dailyBar', {})
                        price = daily_bar.get('c')

                    if price:
                        name = self._get_company_name(symbol, timeout)
                        prev_close = (symbol_data.get('prevDailyBar') or {}).get('c')
                        result = {
                            'name': name or symbol,
                            'price': float(price),
                            'prev_close': float(prev_close) if prev_close else None,
                        }
                        results[symbol] = result

                        # Cache the result
                        cache_key = f"price:{symbol}"
                        self.cache.set(cache_key, result)

                print(f"[ALPACA BATCH] Fetched {len(results)}/{len(symbols_to_fetch)} symbols")
                return results

            elif response.status_code == 429:
                print(f"[ALPACA BATCH] Rate limited")
                self.request_queue.stats['rate_limited'] += 1
                raise Exception("Rate limited")

            else:
                print(f"[ALPACA BATCH] HTTP {response.status_code}")
                raise Exception(f"API error: {response.status_code}")

        try:
            self.circuit_breaker.call(_batch_fetch, endpoint_key=endpoint_key)
            return results
        except Exception as e:
            print(f"🚫 [ALPACA BATCH] Failed: {redact(e)}")
            return results

    def _get_company_name(self, symbol, timeout=3):
        """Get company name with caching"""
        cached = self._company_name_cache.get(symbol)
        if cached:
            return cached
        if not is_alpaca_symbol(symbol):
            return symbol

        try:
            url = f'{self.base_url}/assets/{symbol}'
            headers = self._get_headers()
            response = requests.get(url, headers=headers, timeout=timeout)

            if response.status_code == 200:
                data = response.json()
                name = data.get('name', symbol)
                self._company_name_cache[symbol] = name
                return name
        except Exception as e:
            print(f"[ALPACA] Error getting name for {symbol}: {redact(e)}")

        self._company_name_cache[symbol] = symbol
        return symbol

    def get_info(self, symbol):
        """Get company information (limited compared to Yahoo)"""
        if not self.api_key or not self.secret_key or not is_alpaca_symbol(symbol):
            return {}

        try:
            url = f'{self.base_url}/assets/{symbol}'
            headers = self._get_headers()
            response = requests.get(url, headers=headers, timeout=3)

            if response.status_code == 200:
                asset_data = response.json()

                snapshot_url = f'{self.base_url}/stocks/{symbol}/snapshot'
                snapshot_response = requests.get(snapshot_url, headers=headers, timeout=3)

                info = {
                    'name': asset_data.get('name', symbol),
                    'exchange': asset_data.get('exchange', ''),
                    'class': asset_data.get('class', ''),
                    'status': asset_data.get('status', ''),
                }

                if snapshot_response.status_code == 200:
                    snapshot = snapshot_response.json()
                    latest_trade = snapshot.get('latestTrade', {})
                    prev_close = snapshot.get('prevDailyBar', {})

                    if latest_trade.get('p'):
                        info['currentPrice'] = latest_trade.get('p')
                    if prev_close.get('c'):
                        info['regularMarketPreviousClose'] = prev_close.get('c')

                return info
        except Exception as e:
            print(f"Error getting Alpaca info for {symbol}: {redact(e)}")

        return {}

    def search_stocks(self, query, limit=10):
        """Search stocks - Alpaca doesn't have good search, return empty"""
        return []

    def get_queue_stats(self):
        """Get request queue statistics for monitoring"""
        return self.request_queue.get_stats()

# Keep original AlpacaAPI for backward compatibility
AlpacaAPI = ImprovedAlpacaAPI

# =============================================================================
# OTHER API CLASSES (Finnhub, AlphaVantage, FMP, CompanyInfoService)
# =============================================================================
# These remain unchanged from original file - copying them here for completeness

class FinnhubAPI:
    def __init__(self, api_key=None):
        self.api_key = api_key or os.getenv('FINNHUB_API_KEY', 'demo')
        self.base_url = 'https://finnhub.io/api/v1/'

    def get_company_profile(self, symbol):
        """Get company profile from Finnhub API"""
        try:
            url = f'{self.base_url}stock/profile2'
            params = {'symbol': symbol, 'token': self.api_key}
            response = requests.get(url, params=params, timeout=5)
            if response.status_code == 200:
                data = response.json()
                if data and isinstance(data, dict) and len(data) > 0:
                    ceo = data.get('ceo', '') or data.get('ceo', '-')
                    description = data.get('finnhubIndustry', '') or data.get('finnhubIndustry', '-')
                    if not description or description == '-':
                        description = data.get('description', '-')
                    return {
                        'ceo': ceo if ceo else '-',
                        'description': description if description else '-'
                    }
                else:
                    print(f'Finnhub returned empty data for {symbol}')
                    return {'ceo': '-', 'description': '-'}
            else:
                print(f'Finnhub error: {response.status_code}')
                return {'ceo': '-', 'description': '-'}
        except requests.exceptions.Timeout:
            print(f'Finnhub timeout for {symbol}')
            return {'ceo': '-', 'description': '-'}
        except Exception as e:
            print(f'Error fetching Finnhub profile for {symbol}: {redact(e)}')
            return {'ceo': '-', 'description': '-'}

    def get_earnings_calendar(self, from_date=None, to_date=None):
        """Get upcoming earnings calendar from Finnhub API"""
        try:
            from datetime import datetime, timedelta
            if not from_date:
                from_date = datetime.now().strftime('%Y-%m-%d')
            if not to_date:
                to_date = (datetime.now() + timedelta(days=30)).strftime('%Y-%m-%d')

            url = f'{self.base_url}calendar/earnings'
            params = {'from': from_date, 'to': to_date, 'token': self.api_key}
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                earnings = data.get('earningsCalendar', [])
                return earnings[:20] if earnings else []
            else:
                print(f'Finnhub earnings calendar error: {response.status_code}')
                return []
        except Exception as e:
            print(f'Error fetching Finnhub earnings calendar: {redact(e)}')
            return []

    def get_insider_transactions(self, symbol):
        """Get insider transactions for a symbol from Finnhub API"""
        try:
            url = f'{self.base_url}stock/insider-transactions'
            params = {'symbol': symbol, 'token': self.api_key}
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                transactions = data.get('data', [])
                return transactions[:10] if transactions else []
            else:
                print(f'Finnhub insider transactions error: {response.status_code}')
                return []
        except Exception as e:
            print(f'Error fetching Finnhub insider transactions for {symbol}: {redact(e)}')
            return []

    def get_recommendation_trends(self, symbol):
        """Get analyst recommendation trends for a symbol from Finnhub API"""
        try:
            url = f'{self.base_url}stock/recommendation'
            params = {'symbol': symbol, 'token': self.api_key}
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                return data if data else []
            else:
                print(f'Finnhub recommendation error: {response.status_code}')
                return []
        except Exception as e:
            print(f'Error fetching Finnhub recommendations for {symbol}: {redact(e)}')
            return []

    def get_price_target(self, symbol):
        """Get analyst price target for a symbol from Finnhub API"""
        try:
            url = f'{self.base_url}stock/price-target'
            params = {'symbol': symbol, 'token': self.api_key}
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                return data if data else {}
            else:
                print(f'Finnhub price target error: {response.status_code}')
                return {}
        except Exception as e:
            print(f'Error fetching Finnhub price target for {symbol}: {redact(e)}')
            return {}

class AlphaVantageAPI:
    """Alpha Vantage API - Free tier: 5 calls/minute, 500 calls/day"""
    def __init__(self, api_key=None):
        self.api_key = api_key or os.getenv('ALPHA_VANTAGE_API_KEY', 'demo')
        self.base_url = 'https://www.alphavantage.co/query'

    def get_company_overview(self, symbol):
        """Get company overview"""
        try:
            params = {
                'function': 'OVERVIEW',
                'symbol': symbol,
                'apikey': self.api_key
            }
            response = requests.get(self.base_url, params=params, timeout=5)
            if response.status_code == 200:
                data = response.json()
                if data and 'Symbol' in data:
                    return {
                        'marketCap': data.get('MarketCapitalization', ''),
                        'peRatio': data.get('PERatio', ''),
                        'dividendYield': data.get('DividendYield', ''),
                        'description': data.get('Description', ''),
                        'sector': data.get('Sector', ''),
                        'industry': data.get('Industry', ''),
                        'address': data.get('Address', ''),
                        'ceo': data.get('CEO', ''),
                        'website': data.get('Website', '')
                    }
        except Exception as e:
            print(f'Alpha Vantage error for {symbol}: {redact(e)}')
        return {}

class FinancialModelingPrepAPI:
    """Financial Modeling Prep API"""
    def __init__(self, api_key=None):
        self.api_key = api_key or os.getenv('FMP_API_KEY', 'demo')
        self.base_url = 'https://financialmodelingprep.com/api/v3'

    def get_company_profile(self, symbol):
        """Get company profile"""
        try:
            if not is_safe_symbol(symbol):
                return {}
            url = f"{self.base_url}/profile/{quote(symbol, safe='')}"
            params = {'apikey': self.api_key}
            response = requests.get(url, params=params, timeout=5)
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, list) and len(data) > 0:
                    company = data[0]
                    return {
                        'marketCap': company.get('mktCap', ''),
                        'peRatio': company.get('pe', ''),
                        'dividendYield': company.get('lastDiv', ''),
                        'description': company.get('description', ''),
                        'sector': company.get('sector', ''),
                        'industry': company.get('industry', ''),
                        'ceo': company.get('ceo', ''),
                        'website': company.get('website', ''),
                        'address': company.get('address', ''),
                        'city': company.get('city', ''),
                        'state': company.get('state', ''),
                        'country': company.get('country', '')
                    }
        except Exception as e:
            print(f'Financial Modeling Prep error for {symbol}: {redact(e)}')
        return {}

class CompanyInfoService:
    """Service that aggregates company info from multiple APIs"""
    def __init__(self):
        self.finnhub = FinnhubAPI()
        self.alpha_vantage = AlphaVantageAPI()
        self.fmp = FinancialModelingPrepAPI()

    def get_comprehensive_info(self, symbol, yahoo_info=None):
        """Get comprehensive company info trying multiple APIs"""
        result = {
            'ceo': '-',
            'marketCap': '-',
            'peRatio': '-',
            'dividendYield': '-',
            'website': '-',
            'headquarters': '-',
            'description': '-'
        }

        # Try Yahoo Finance first
        if yahoo_info:
            result['ceo'] = self._extract_ceo_from_yahoo(yahoo_info) or '-'
            result['marketCap'] = self._format_market_cap(yahoo_info.get('marketCap')) or '-'
            result['peRatio'] = self._format_pe_ratio(yahoo_info.get('trailingPE') or yahoo_info.get('forwardPE')) or '-'
            result['dividendYield'] = self._format_dividend_yield(yahoo_info.get('dividendYield')) or '-'
            result['website'] = self._format_website(yahoo_info.get('website')) or '-'
            result['headquarters'] = self._format_headquarters(
                yahoo_info.get('city'),
                yahoo_info.get('state'),
                yahoo_info.get('country')
            ) or '-'
            result['description'] = yahoo_info.get('longBusinessSummary') or yahoo_info.get('sector') or '-'

        # Fill gaps with other APIs (implementation continues...)
        return result

    def _extract_ceo_from_yahoo(self, yahoo_info):
        """Extract CEO from Yahoo company officers"""
        officers = yahoo_info.get('companyOfficers', [])
        for officer in officers:
            if isinstance(officer, dict):
                title = officer.get('title', '').upper()
                if 'CEO' in title or 'CHIEF EXECUTIVE OFFICER' in title:
                    return officer.get('name', '-')
        return None

    def _format_market_cap(self, value):
        """Format market cap value"""
        if not value:
            return None
        try:
            if isinstance(value, str):
                value = value.replace(',', '').replace('$', '')
                value = float(value)
            if isinstance(value, (int, float)) and value > 0:
                if value >= 1e12:
                    return f"${value/1e12:.2f}T"
                elif value >= 1e9:
                    return f"${value/1e9:.2f}B"
                elif value >= 1e6:
                    return f"${value/1e6:.2f}M"
                else:
                    return f"${value:,.0f}"
        except:
            return str(value) if value else None
        return None

    def _format_pe_ratio(self, value):
        """Format P/E ratio"""
        if not value:
            return None
        try:
            if isinstance(value, str):
                value = float(value)
            if isinstance(value, (int, float)) and value > 0:
                return f"{value:.2f}"
        except:
            return str(value) if value else None
        return None

    def _format_dividend_yield(self, value):
        """Format Yahoo's dividendYield, which is already a percentage (0.89 means 0.89%)."""
        try:
            value = float(str(value).replace('%', ''))
        except (TypeError, ValueError):
            return None
        return f"{value:.2f}%" if value > 0 else None

    def _format_website(self, value):
        """Format website URL"""
        if not value or value == '-':
            return None
        value = str(value).strip()
        if value and not value.startswith('http'):
            return f"https://{value}"
        return value

    def _format_headquarters(self, city, state, country):
        """Format headquarters address"""
        if not city:
            return None
        parts = [city]
        if state:
            parts.append(state)
        elif country:
            parts.append(country)
        return ', '.join(parts)
