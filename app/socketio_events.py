import json
import logging
import os
import time
import threading
import gc
from collections import defaultdict
from datetime import datetime
from urllib.parse import parse_qs

from flask import request
from flask_socketio import emit, join_room, leave_room

from app.extensions import socketio
from app.services.firebase_service import FirebaseService
from app.services.stock import Stock, is_safe_symbol, redact
from app.services.services import (
    connected_users, connection_timestamps, active_stocks, active_stocks_timestamps,
    ACTIVE_STOCK_TIMEOUT,
    cleanup_inactive_connections, limit_connections,
    get_watchlist_service_lazy, get_market_status,
    get_stock_alpaca_only, yahoo_finance_api,
    USE_ALPACA_API, alpaca_api,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Connection gate
# ---------------------------------------------------------------------------
# Under gunicorn gthread every open websocket, and every waiting long-poll, holds
# one request thread. The limits below must stay well under --threads
# (railway.toml / nixpacks.toml) so HTTP requests always have threads left.
MAX_SOCKETS = int(os.getenv('SOCKET_MAX_CONNECTIONS', '50'))
MAX_SOCKET_THREADS = int(os.getenv('SOCKET_MAX_THREADS', '60'))
MAX_SOCKETS_PER_USER = 5
MAX_SOCKETS_PER_IP = 15
MAX_TRACKED_SYMBOLS_PER_USER = 50

_UID_KEY = 'stocksage.socket_uid'


def _client_ip(environ):
    """Railway's proxy appends the real client to X-Forwarded-For, so only the
    right-most entry can be trusted."""
    forwarded = environ.get('HTTP_X_FORWARDED_FOR', '').split(',')[-1].strip()
    return forwarded or environ.get('REMOTE_ADDR', '')


class SocketGate:
    """Authenticates and limits Engine.IO requests before they can hold a thread.

    Refusing in the Socket.IO connect handler is too late: by then the transport
    is open and stays open. So a session is only created by a long-polling
    handshake (which returns at once) carrying a valid Firebase ID token in the
    Authorization header. A websocket is only accepted as an upgrade of such a
    session.
    """

    def __init__(self, eio):
        self.eio = eio
        self._handle_request = eio.handle_request
        self._on_connect = eio.handlers['connect']
        self._lock = threading.Lock()
        self.sessions = {}    # engine.io sid -> (user_id, ip)
        self._opening = []    # (user_id, ip) for handshakes in progress
        self.waiting = set()  # (sid, kind) for requests that are holding a thread

    def install(self):
        self.eio.handle_request = self.handle_request
        self.eio.handlers['connect'] = self.on_connect

    def on_connect(self, sid, environ):
        with self._lock:
            self.sessions[sid] = (environ.get(_UID_KEY), _client_ip(environ))
        return self._on_connect(sid, environ)

    def handle_request(self, environ, start_response):
        if environ.get('REQUEST_METHOD') != 'GET':
            # POST and OPTIONS return at once, and POST needs an existing session
            return self._handle_request(environ, start_response)
        query = parse_qs(environ.get('QUERY_STRING', ''))
        sid = query['sid'][0] if 'sid' in query else None
        if sid is None:
            return self._open(query, environ, start_response)
        return self._wait(sid, environ, start_response)

    def _refuse(self, environ, start_response, status):
        logger.debug("Refused socket request: %s", status)
        start_response(status, [('Content-Type', 'text/plain')] + self.eio._cors_headers(environ))
        return [status.encode('utf-8')]

    def _over_limit(self, user_id, ip):
        """Return the refusal status if another session is not allowed. Caller holds the lock."""
        for sid in list(self.sessions):
            session = self.eio.sockets.get(sid)
            if session is None or session.closed:
                del self.sessions[sid]
        open_now = list(self.sessions.values()) + self._opening
        if len(open_now) >= MAX_SOCKETS:
            return '503 Service Unavailable'
        if sum(1 for _, other in open_now if other == ip) >= MAX_SOCKETS_PER_IP:
            return '429 Too Many Requests'
        if user_id and sum(1 for other, _ in open_now if other == user_id) >= MAX_SOCKETS_PER_USER:
            return '429 Too Many Requests'
        return None

    def _open(self, query, environ, start_response):
        if query.get('transport', ['polling'])[0] != 'polling' or 'HTTP_UPGRADE' in environ:
            return self._refuse(environ, start_response, '400 Bad Request')

        ip = _client_ip(environ)
        with self._lock:
            refusal = self._over_limit(None, ip)
        if refusal:
            return self._refuse(environ, start_response, refusal)

        header = environ.get('HTTP_AUTHORIZATION', '')
        decoded = None
        if header.startswith('Bearer '):
            decoded = FirebaseService.verify_token(header[len('Bearer '):])
        user_id = decoded.get('uid') if decoded else None
        if not user_id:
            return self._refuse(environ, start_response, '401 Unauthorized')

        entry = (user_id, ip)
        with self._lock:
            refusal = self._over_limit(user_id, ip)
            if not refusal:
                self._opening.append(entry)
        if refusal:
            return self._refuse(environ, start_response, refusal)
        try:
            environ[_UID_KEY] = user_id
            return self._handle_request(environ, start_response)
        finally:
            with self._lock:
                self._opening.remove(entry)

    def _wait(self, sid, environ, start_response):
        """A long-poll or a websocket upgrade: both keep a thread until they finish."""
        key = (sid, 'websocket' if 'HTTP_UPGRADE' in environ else 'polling')
        with self._lock:
            if sid not in self.sessions:
                refusal = '400 Bad Request'
            elif key in self.waiting or len(self.waiting) >= MAX_SOCKET_THREADS:
                refusal = '503 Service Unavailable'
            else:
                refusal = None
                self.waiting.add(key)
        if refusal:
            return self._refuse(environ, start_response, refusal)
        try:
            return self._handle_request(environ, start_response)
        finally:
            with self._lock:
                self.waiting.discard(key)


# ---------------------------------------------------------------------------
# Finnhub real-time price feed (WebSocket)
# ---------------------------------------------------------------------------

# symbol -> {user_id -> original_price}  (used to compute price_change per user)
symbol_to_users = defaultdict(dict)
symbol_to_users_lock = threading.Lock()

# throttle: only emit once per second per symbol to avoid flooding
_last_emitted = {}  # symbol -> (timestamp, price)
_EMIT_THROTTLE = 1.0


def _emit_finnhub_price(symbol, price):
    """Called from Finnhub WS thread. Emits price to all users watching symbol."""
    now = time.time()
    last_ts, _ = _last_emitted.get(symbol, (0, 0))
    if now - last_ts < _EMIT_THROTTLE:
        return
    _last_emitted[symbol] = (now, price)

    with symbol_to_users_lock:
        user_map = dict(symbol_to_users.get(symbol, {}))

    if not user_map:
        return

    ts = datetime.now().isoformat()
    for user_id, original_price in user_map.items():
        price_change = price_change_pct = 0.0
        if original_price and original_price > 0:
            price_change = price - original_price
            price_change_pct = (price_change / original_price) * 100
        try:
            socketio.emit('watchlist_updated', {
                'prices': [{
                    'symbol': symbol,
                    'price': price,
                    'price_change': round(price_change, 4),
                    'price_change_percent': round(price_change_pct, 4),
                    'change_percent': round(price_change_pct, 4),
                    'priceChangePercent': round(price_change_pct, 4),
                    'last_updated': ts,
                    '_fresh': True,
                }],
                'timestamp': ts,
            }, room=f"watchlist_{user_id}")
        except Exception as e:
            logger.debug("[Finnhub] Emit error for %s → %s: %s", symbol, user_id, e)


class FinnhubPriceFeed:
    """Persistent WebSocket client for Finnhub real-time trade data."""

    MAX_SYMBOLS = 50  # free tier limit
    PRICE_MAX_AGE = 60  # seconds a trade price counts as current

    def __init__(self):
        self.api_key = os.getenv('FINNHUB_API_KEY', '')
        self.available = bool(self.api_key and self.api_key != 'demo')
        self.ws = None
        self.connected = False
        self.subscribed = set()
        self.latest_prices = {}          # symbol -> (price, received_at), read by the poll loop
        self._lock = threading.Lock()

    def start(self):
        if not self.available:
            logger.info("[Finnhub] FINNHUB_API_KEY not set — WS feed disabled, using poll fallback")
            return
        t = threading.Thread(target=self._run_forever, daemon=True, name="FinnhubWSThread")
        t.start()
        logger.info("[Finnhub] WebSocket thread started")

    def _run_forever(self):
        backoff = 10
        while True:
            try:
                import websocket
                url = f"wss://ws.finnhub.io?token={self.api_key}"
                ws = websocket.WebSocketApp(
                    url,
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=self._on_error,
                    on_close=self._on_close,
                )
                self.ws = ws
                ws.run_forever(ping_interval=30, ping_timeout=10)
                backoff = 10  # reset on clean disconnect
            except Exception as e:
                logger.error("[Finnhub] WS connection error: %s", redact(e))
            self.connected = False
            self.latest_prices.clear()
            logger.info("[Finnhub] Reconnecting in %ss...", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)  # cap at 5 minutes

    def _on_open(self, ws):
        self.connected = True
        logger.info("[Finnhub] WebSocket connected")
        with self._lock:
            for sym in list(self.subscribed):
                self._send(ws, {"type": "subscribe", "symbol": sym})

    def _on_message(self, ws, raw):
        try:
            msg = json.loads(raw)
            if msg.get('type') != 'trade':
                return
            for trade in msg.get('data', []):
                symbol = trade.get('s')
                price = trade.get('p')
                if symbol and price and symbol in self.subscribed:
                    self.latest_prices[symbol] = (float(price), time.time())
                    _emit_finnhub_price(symbol, float(price))
        except Exception as e:
            logger.debug("[Finnhub] Message parse error: %s", e)

    def _on_error(self, ws, error):
        logger.warning("[Finnhub] WS error: %s", redact(error))
        if "429" in str(error):
            logger.warning("[Finnhub] Rate limited — will back off on next reconnect")

    def _on_close(self, ws, code, msg):
        self.connected = False
        self.latest_prices.clear()
        logger.info("[Finnhub] WS closed (code=%s)", code)

    def _send(self, ws, payload):
        try:
            ws.send(json.dumps(payload))
        except Exception:
            pass

    def subscribe_symbols(self, symbols):
        """Subscribe to new symbols (respects MAX_SYMBOLS cap)."""
        with self._lock:
            for sym in symbols:
                if sym in self.subscribed:
                    continue
                if len(self.subscribed) >= self.MAX_SYMBOLS:
                    logger.debug("[Finnhub] Cap reached (%s), skipping %s", self.MAX_SYMBOLS, sym)
                    break
                self.subscribed.add(sym)
                if self.ws and self.connected:
                    self._send(self.ws, {"type": "subscribe", "symbol": sym})

    def unsubscribe_symbol(self, symbol):
        """Unsubscribe from a symbol."""
        with self._lock:
            self.subscribed.discard(symbol)
            self.latest_prices.pop(symbol, None)
            _last_emitted.pop(symbol, None)
            if self.ws and self.connected:
                self._send(self.ws, {"type": "unsubscribe", "symbol": symbol})

    def fresh_price(self, symbol):
        """Return (price, received_at) if a trade arrived recently, else None."""
        entry = self.latest_prices.get(symbol)
        if not entry or time.time() - entry[1] > self.PRICE_MAX_AGE:
            return None
        return entry


finnhub_feed = FinnhubPriceFeed()


# sid -> Firebase UID proven by an ID token. The user_id a client sends is never trusted.
_socket_users = {}


def _forget_socket_user(sid):
    """Drop a connection's identity; release the user's state once no connection is left."""
    user_id = _socket_users.pop(sid, None)
    connected_users.pop(sid, None)
    if not user_id or user_id in _socket_users.values():
        return

    active_stocks.pop(user_id, None)
    active_stocks_timestamps.pop(user_id, None)
    with symbol_to_users_lock:
        orphaned = []
        for symbol, users in symbol_to_users.items():
            users.pop(user_id, None)
            if not users:
                orphaned.append(symbol)
        for symbol in orphaned:
            del symbol_to_users[symbol]
            finnhub_feed.unsubscribe_symbol(symbol)


def _socket_user(data):
    """Return the verified UID for this connection, or None.

    A join event carries a Firebase ID token; later events on the same connection
    reuse the identity it proved.
    """
    token = data.get('token') if isinstance(data, dict) else None
    if not token:
        return _socket_users.get(request.sid)

    decoded = FirebaseService.verify_token(token)
    user_id = decoded.get('uid') if decoded else None
    previous = _socket_users.get(request.sid)
    if previous and previous != user_id:
        leave_room(f"user_{previous}")
        leave_room(f"watchlist_{previous}")
        _forget_socket_user(request.sid)
    if not user_id:
        logger.warning("Rejected socket event with an invalid token")
        return None
    _socket_users[request.sid] = user_id
    connected_users[request.sid] = user_id
    return user_id


def _track_symbol(user_id, symbol):
    """Mark a symbol as being viewed, up to a per-user limit."""
    tracked = active_stocks[user_id]
    if symbol not in tracked and len(tracked) >= MAX_TRACKED_SYMBOLS_PER_USER:
        return
    tracked.add(symbol)
    active_stocks_timestamps[user_id][symbol] = time.time()


def _event_symbol(data):
    """The symbol named in a client event, or None. Keeps '-' and '^' (BRK-B, ^GSPC)."""
    symbol = data.get('symbol') if isinstance(data, dict) else None
    return symbol.upper() if is_safe_symbol(symbol) else None


def register_socketio_events():
    """Register all SocketIO event handlers"""

    SocketGate(socketio.server.eio).install()

    @socketio.on('connect')
    def handle_connect():
        logger.info("Client connected: %s", request.sid)
        try:
            cleanup_inactive_connections()
            limit_connections()
            connection_timestamps[request.sid] = time.time()
            # Network connections have passed SocketGate, which verified this UID
            user_id = request.environ.get(_UID_KEY)
            if user_id:
                _socket_users[request.sid] = user_id
                connected_users[request.sid] = user_id
            emit('connected', {'message': 'Connected to server'})
        except Exception as e:
            logger.error("Error in connect handler: %s", e)

    @socketio.on('disconnect')
    def handle_disconnect():
        logger.info("Client disconnected: %s", request.sid)
        connection_timestamps.pop(request.sid, None)
        _forget_socket_user(request.sid)

    @socketio.on('join_user_room')
    def handle_join_user_room(data):
        """Join user to their personal room for private updates"""
        try:
            user_id = _socket_user(data)
            if user_id:
                join_room(f"user_{user_id}")
                logger.info("User %s joined their room", user_id)
        except Exception as e:
            logger.error("Error joining user room: %s", e)

    @socketio.on('join_watchlist_updates')
    def handle_join_watchlist_updates(data):
        """Join user to watchlist updates room and subscribe symbols to Finnhub feed."""
        try:
            user_id = _socket_user(data)
            if not user_id:
                return
            join_room(f"watchlist_{user_id}")
            logger.info("User %s joined watchlist updates", user_id)

            # Build symbol→users index and subscribe to Finnhub WS
            try:
                service = get_watchlist_service_lazy()
                if service:
                    watchlist = service.get_watchlist(user_id, limit=None) or []
                    symbols = []
                    with symbol_to_users_lock:
                        for item in watchlist:
                            symbol = item.get('symbol') or item.get('id')
                            if symbol:
                                original_price = float(item.get('original_price') or 0)
                                symbol_to_users[symbol][user_id] = original_price
                                symbols.append(symbol)
                    if symbols:
                        finnhub_feed.subscribe_symbols(symbols)
                        logger.info("[Finnhub] Subscribed %s symbols for user %s", len(symbols), user_id)
            except Exception as e:
                logger.error("[Finnhub] Error loading watchlist for %s: %s", user_id, e)
        except Exception as e:
            logger.error("Error joining watchlist updates: %s", e)

    @socketio.on('join_market_updates')
    def handle_join_market_updates():
        """Join user to market updates room"""
        try:
            join_room("market_updates")
            logger.info("Client %s joined market updates", request.sid)
        except Exception as e:
            logger.error("Error joining market updates: %s", e)

    @socketio.on('join_news_updates')
    def handle_join_news_updates():
        """Join user to news updates room"""
        try:
            join_room("news_updates")
            logger.info("Client %s joined news updates", request.sid)
        except Exception as e:
            logger.error("Error joining news updates: %s", e)

    @socketio.on('track_stock_view')
    def handle_track_stock_view(data):
        """Track which stock a user is actively viewing for priority updates"""
        try:
            user_id = _socket_user(data)
            symbol = _event_symbol(data)

            if user_id and symbol:
                _track_symbol(user_id, symbol)
                logger.debug("User %s is viewing %s - adding to priority queue", user_id, symbol)
        except Exception as e:
            logger.error("Error tracking stock view: %s", e)

    @socketio.on('untrack_stock_view')
    def handle_untrack_stock_view(data):
        """Stop tracking a stock when user stops viewing it"""
        try:
            user_id = _socket_user(data)
            symbol = _event_symbol(data)

            if user_id and symbol:
                active_stocks[user_id].discard(symbol)
                active_stocks_timestamps[user_id].pop(symbol, None)
                logger.debug("User %s stopped viewing %s", user_id, symbol)
        except Exception as e:
            logger.error("Error untracking stock view: %s", e)

    @socketio.on('track_search_stock')
    def handle_track_search_stock(data):
        """Track stocks being searched for priority updates"""
        try:
            user_id = _socket_user(data)
            symbols = data.get('symbols', [])

            if user_id and isinstance(symbols, list):
                for symbol in symbols[:20]:
                    if is_safe_symbol(symbol):
                        _track_symbol(user_id, symbol.upper())
                logger.debug("User %s searching %s stocks - adding to priority queue", user_id, len(symbols))
        except Exception as e:
            logger.error("Error tracking search stocks: %s", e)


def update_stock_prices():
    """Memory-optimized background task to update stock prices"""
    logger.info("Starting memory-optimized price update task...")

    update_cycle_count = 0

    while True:
        update_cycle_count += 1
        try:
            cleanup_inactive_connections()

            if not connected_users:
                logger.info("No connected users, skipping price updates")
                time.sleep(60)
                continue

            logger.info("=" * 80)
            logger.info("[REALTIME UPDATE CYCLE #%s] - %s", update_cycle_count, datetime.now().strftime('%H:%M:%S'))
            logger.info("Updating prices for %s connected users...", len(connected_users))
            logger.info("=" * 80)

            all_symbols = set()
            user_watchlists = {}
            priority_symbols = set()

            current_time = time.time()
            for user_id in list(active_stocks_timestamps.keys()):
                expired_symbols = [
                    sym for sym, ts in active_stocks_timestamps[user_id].items()
                    if current_time - ts > ACTIVE_STOCK_TIMEOUT
                ]
                for sym in expired_symbols:
                    active_stocks[user_id].discard(sym)
                    active_stocks_timestamps[user_id].pop(sym, None)

            for user_id in set(connected_users.values()):
                if user_id:
                    try:
                        service = get_watchlist_service_lazy()
                        if service is None:
                            continue
                        watchlist = service.get_watchlist(user_id, limit=None)
                        if watchlist:
                            logger.info("[REALTIME] Loaded %s stocks for user %s", len(watchlist), user_id)
                            user_watchlists[user_id] = watchlist
                            for item in watchlist:
                                symbol = item.get('symbol') or item.get('id')
                                if isinstance(symbol, str) and symbol:
                                    all_symbols.add(symbol)
                                    logger.debug("  Added %s to update queue", symbol)
                                else:
                                    logger.debug("  Skipping item without symbol: %s", item.keys())
                        else:
                            logger.debug("[REALTIME] No watchlist found for user %s", user_id)

                        if user_id in active_stocks:
                            for symbol in active_stocks[user_id]:
                                priority_symbols.add(symbol)
                                all_symbols.add(symbol)
                    except Exception as e:
                        logger.error("Error getting watchlist for user %s: %s", user_id, e)
                        import traceback
                        traceback.print_exc()
                        continue

            updated_symbols = {}

            priority_to_fetch = [s for s in all_symbols if s in priority_symbols]
            regular_to_fetch = [s for s in all_symbols if s not in priority_symbols]
            all_symbols_to_fetch = priority_to_fetch + regular_to_fetch

            logger.info("[REALTIME] Total symbols to update: %s", len(all_symbols_to_fetch))
            logger.info("   Priority: %s, Regular: %s", len(priority_to_fetch), len(regular_to_fetch))
            if all_symbols_to_fetch:
                logger.debug("   Symbols: %s%s", ', '.join(list(all_symbols_to_fetch)[:20]), '...' if len(all_symbols_to_fetch) > 20 else '')

            # Use Finnhub cached prices first (set by WS thread) — avoids hitting Alpaca
            if finnhub_feed.available and finnhub_feed.latest_prices:
                for symbol in list(all_symbols_to_fetch):
                    price, received_at = finnhub_feed.fresh_price(symbol) or (None, None)
                    if price and price > 0:
                        updated_symbols[symbol] = {
                            'symbol': symbol,
                            'name': symbol,
                            'price': price,
                            'last_updated': datetime.fromtimestamp(received_at).isoformat(),
                            'is_priority': symbol in priority_symbols,
                        }
                logger.info("[REALTIME] Finnhub cache covered %s/%s symbols", len(updated_symbols), len(all_symbols_to_fetch))

            symbols_not_covered = [s for s in all_symbols_to_fetch if s not in updated_symbols]

            batch_failed_symbols = set()
            all_symbols_to_fetch = symbols_not_covered  # only fetch what Finnhub missed

            if all_symbols_to_fetch and USE_ALPACA_API and alpaca_api:
                try:
                    logger.info("[REALTIME] Batch updating %s symbols (%s priority) via Alpaca batch API...", len(all_symbols_to_fetch), len(priority_to_fetch))
                    batch_size = 50
                    for i in range(0, len(all_symbols_to_fetch), batch_size):
                        batch = all_symbols_to_fetch[i:i+batch_size]
                        batch_results = alpaca_api.get_batch_snapshots(batch)

                        batch_success_symbols = set()

                        for symbol, data in batch_results.items():
                            if data and 'price' in data and data.get('price') and data['price'] > 0:
                                stock_data = {
                                    'symbol': symbol,
                                    'name': data.get('name', symbol),
                                    'price': data['price'],
                                    'last_updated': datetime.now().isoformat(),
                                    'is_priority': symbol in priority_symbols
                                }
                                updated_symbols[symbol] = stock_data
                                batch_success_symbols.add(symbol)

                        for symbol in batch:
                            if symbol not in batch_success_symbols:
                                batch_failed_symbols.add(symbol)

                        if i + batch_size < len(all_symbols_to_fetch):
                            time.sleep(0.1)

                    logger.info("[REALTIME] Batch updated %s symbols (%s priority)", len(updated_symbols), len(priority_to_fetch))
                    if batch_failed_symbols:
                        logger.warning("[REALTIME] %s symbols failed in batch, will retry individually: %s", len(batch_failed_symbols), list(batch_failed_symbols)[:10])

                except Exception as e:
                    logger.error("[REALTIME] Batch update failed, falling back to individual calls: %s", e)
                    import traceback
                    logger.error("[REALTIME] Batch error traceback: %s", traceback.format_exc())
                    batch_failed_symbols = set(all_symbols_to_fetch)

            if batch_failed_symbols:
                symbols_needing_individual_fetch = batch_failed_symbols
            elif not (USE_ALPACA_API and alpaca_api):
                symbols_needing_individual_fetch = all_symbols_to_fetch
            else:
                symbols_needing_individual_fetch = []

            if symbols_needing_individual_fetch:
                priority_failed = [s for s in symbols_needing_individual_fetch if s in priority_symbols]
                regular_failed = [s for s in symbols_needing_individual_fetch if s not in priority_symbols]
                symbols_to_process = priority_failed + regular_failed

                logger.info("[REALTIME] Fetching %s symbols individually (%s priority)...", len(symbols_to_process), len(priority_failed))

                for symbol in symbols_to_process[:50]:
                    try:
                        delay = 0.05 if symbol in priority_symbols else 0.1
                        time.sleep(delay)

                        logger.debug("[REALTIME] Updating price for %s %s...", symbol, '(PRIORITY)' if symbol in priority_symbols else '')
                        stock, api_used = get_stock_alpaca_only(symbol)

                        if not stock or not stock.price or stock.price == 0:
                            logger.warning("[REALTIME] Alpaca failed for %s, trying Yahoo fallback...", symbol)
                            try:
                                stock = Stock(symbol, yahoo_finance_api)
                                stock.retrieve_data()
                                api_used = 'yahoo'
                                if stock and stock.price:
                                    logger.info("[REALTIME] Yahoo fallback successful for %s: $%.2f", symbol, stock.price)
                                else:
                                    logger.warning("[REALTIME] Yahoo fallback also failed for %s", symbol)
                                    continue
                            except Exception as yahoo_error:
                                logger.error("[REALTIME] Yahoo fallback failed for %s: %s", symbol, yahoo_error)
                                continue

                        logger.info("[REALTIME] Updated %s: $%.2f (Source: %s)", symbol, stock.price, api_used.upper() if api_used else 'ALPACA')

                        if stock.name and 'not found' not in stock.name.lower():
                            stock_data = {
                                'symbol': symbol,
                                'name': stock.name,
                                'price': stock.price,
                                'last_updated': datetime.now().isoformat(),
                                'is_priority': symbol in priority_symbols
                            }
                            updated_symbols[symbol] = stock_data

                    except Exception as e:
                        logger.error("Error updating %s: %s", symbol, e)
                        continue

            for user_id, watchlist in user_watchlists.items():
                try:
                    user_updates = []
                    for item in watchlist:
                        symbol = item.get('symbol') or item.get('id')

                        if symbol in updated_symbols:
                            stock_data = updated_symbols[symbol]

                            original_price = item.get('original_price', 0)
                            current_price = stock_data.get('price', 0)
                            price_change = 0
                            price_change_percent = 0

                            if original_price and original_price > 0 and current_price > 0:
                                price_change = current_price - original_price
                                price_change_percent = (price_change / original_price) * 100

                            user_updates.append({
                                **stock_data,
                                'price_change': price_change,
                                'price_change_percent': price_change_percent,
                                'change_percent': price_change_percent,
                                'priceChangePercent': price_change_percent,
                                'category': item.get('category', 'General'),
                                'priority': item.get('priority', 'medium'),
                                '_fresh': True
                            })
                        else:
                            logger.debug("[REALTIME] Symbol %s not in updated_symbols for user %s, may need fallback fetch", symbol, user_id)

                    if user_updates:
                        room_name = f"watchlist_{user_id}"
                        socketio.emit('watchlist_updated', {
                            'prices': user_updates,
                            'timestamp': datetime.now().isoformat(),
                            'cycle': update_cycle_count
                        }, room=room_name)
                        logger.info("[REALTIME] Sent %s stock updates to user %s (Cycle #%s)", len(user_updates), user_id, update_cycle_count)
                    else:
                        logger.debug("[REALTIME] No updates to send for user %s (watchlist has %s stocks, updated_symbols has %s symbols)", user_id, len(watchlist), len(updated_symbols))

                except Exception as e:
                    logger.error("Error sending updates to user %s: %s", user_id, e)
                    continue

            try:
                market_status = get_market_status()
                socketio.emit('market_status_updated', market_status, room="market_updates")
            except Exception as market_error:
                logger.error("Error updating market status: %s", market_error)

            cycle_end_time = time.time()
            cycle_duration = cycle_end_time - current_time
            logger.info("Update cycle completed in %.2f seconds", cycle_duration)

            if USE_ALPACA_API and alpaca_api and hasattr(alpaca_api, 'get_queue_stats'):
                try:
                    stats = alpaca_api.get_queue_stats()
                    logger.info("API Stats: %s/%s req/min | Total: %s | Rate limited: %s",
                               stats['requests_last_minute'], stats.get('can_request', 'N/A'),
                               stats['total_requests'], stats['rate_limited'])
                except:
                    pass

            logger.info("Sleeping for 30 seconds before next update...")
            logger.info("Next update at: %s", datetime.fromtimestamp(time.time() + 30).strftime('%H:%M:%S'))
            time.sleep(30)

        except Exception as e:
            logger.error("Error in price update loop: %s", e)
            gc.collect()
            logger.info("Sleeping for 3 minutes after error...")
            time.sleep(180)


def start_price_updates():
    """Start price update tasks: Finnhub WS (primary) + poll loop (fallback)"""
    logger.info("Starting price update tasks...")
    finnhub_feed.start()

    def cleanup_memory():
        """Enhanced periodic memory cleanup"""
        while True:
            time.sleep(300)
            try:
                cleanup_inactive_connections()
                collected = gc.collect()
                logger.info("Memory cleanup completed, collected %s objects", collected)
                try:
                    import psutil
                    process = psutil.Process()
                    memory_mb = process.memory_info().rss / 1024 / 1024
                    logger.info("Current memory usage: %.1f MB", memory_mb)
                except ImportError:
                    pass
            except Exception as e:
                logger.error("Memory cleanup error: %s", e)

    cleanup_thread = threading.Thread(target=cleanup_memory, daemon=True, name="MemoryCleanupThread")
    cleanup_thread.start()
    logger.info("Memory cleanup thread started")

    price_thread = threading.Thread(target=update_stock_prices, daemon=True, name="PriceUpdateThread")
    price_thread.start()
    logger.info("Memory-optimized price update background thread started")
