"""
Abuse protection for public endpoints: per-client rate limits, a small
single-flight TTL cache for expensive upstream calls, and symbol validation.

Everything is held in memory, which is enough for the single gunicorn worker.
"""
import ipaddress
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from functools import wraps

from flask import request, jsonify

logger = logging.getLogger(__name__)

# AAPL, BRK-B, BRK.B, ^GSPC, EUR=X, GC=F, BTC-USD, RELIANCE.NS,
# and Indian listings with a second separator: BAJAJ-AUTO.NS, M&M.NS
_SYMBOL_RE = re.compile(r'\^?[A-Z0-9]{1,10}([.\-=][A-Z0-9]{1,4})?'
                        r'|[A-Z0-9]{1,10}[&\-][A-Z0-9]{1,10}\.(NS|BO)')


def is_valid_symbol(symbol) -> bool:
    return isinstance(symbol, str) and bool(_SYMBOL_RE.fullmatch(symbol.upper()))


def invalid_symbol_response():
    return jsonify({'error': 'Invalid stock symbol format'}), 400


# ---------------------------------------------------------------------------
# Rate limiting (token bucket per client and endpoint group)
# ---------------------------------------------------------------------------
_MAX_BUCKETS = 20_000
_buckets = OrderedDict()
_buckets_lock = threading.Lock()


def _client_key() -> str:
    """The client's address. ProxyFix has already applied the proxy's X-Forwarded-For.
    IPv6 clients usually hold a whole /64, so they are limited per /64."""
    addr = request.remote_addr or 'unknown'
    try:
        if ipaddress.ip_address(addr).version == 6:
            return str(ipaddress.ip_network(f'{addr}/64', strict=False))
    except ValueError:
        pass
    return addr


def _take_token(key, limit, window) -> float:
    """Spend one token. Returns 0 if allowed, else seconds until the next one."""
    rate = limit / window
    now = time.monotonic()
    with _buckets_lock:
        tokens, last = _buckets.pop(key, (limit, now))
        tokens = min(limit, tokens + (now - last) * rate)
        wait = 0 if tokens >= 1 else (1 - tokens) / rate
        _buckets[key] = (tokens - 1 if tokens >= 1 else tokens, now)
        if len(_buckets) > _MAX_BUCKETS:
            _buckets.popitem(last=False)
    return wait


def rate_limit(group, limit, window=60):
    """Allow `limit` requests per `window` seconds per client, in bursts up to `limit`."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if request.method != 'OPTIONS':
                client = _client_key()
                wait = _take_token((group, client), limit, window)
                if wait:
                    logger.warning("Rate limit hit: %s by %s", group, client)
                    response = jsonify({'error': 'Too many requests. Please slow down and try again.'})
                    response.headers['Retry-After'] = str(math.ceil(wait))
                    return response, 429
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# Single-flight TTL cache
# ---------------------------------------------------------------------------
class CacheBusy(Exception):
    """Too many requests are already waiting on a slow upstream call."""


# Waiting requests each hold a server thread (there are 50), so cap them across all caches.
_MAX_WAITERS = 20
_waiters = threading.BoundedSemaphore(_MAX_WAITERS)


class TTLCache:
    """Bounded cache where concurrent misses for a key share one call to `loader`.

    A loader returns None for "failed": that is remembered for `failure_ttl`
    so a broken upstream isn't retried on every request, and any older value
    keeps being served.
    """
    _instances = []

    def __init__(self, ttl, max_entries=100, failure_ttl=60, wait_timeout=60):
        self.ttl = ttl
        self.failure_ttl = failure_ttl
        self.max_entries = max_entries
        self.wait_timeout = wait_timeout
        self._data = OrderedDict()  # key -> (expires_at, value)
        self._flights = {}          # key -> Future
        self._lock = threading.Lock()
        TTLCache._instances.append(self)

    def clear(self):
        with self._lock:
            self._data.clear()

    def get_or_load(self, key, loader):
        with self._lock:
            entry = self._data.get(key)
            if entry and time.monotonic() < entry[0]:
                self._data.move_to_end(key)
                return entry[1]
            flight = self._flights.get(key)
            if flight is None:
                flight = self._flights[key] = Future()
                leader = True
            elif entry and entry[1] is not None:
                return entry[1]  # slightly old beats waiting
            else:
                leader = False

        if not leader:
            if not _waiters.acquire(blocking=False):
                raise CacheBusy(key)
            try:
                return flight.result(timeout=self.wait_timeout)
            except FutureTimeoutError:
                raise CacheBusy(key)
            finally:
                _waiters.release()

        try:
            value = loader()
        except BaseException as e:
            with self._lock:
                del self._flights[key]
            flight.set_exception(e)
            raise

        with self._lock:
            ttl = self.ttl
            if value is None:
                ttl = self.failure_ttl
                if entry:
                    value = entry[1]
            self._data[key] = (time.monotonic() + ttl, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
            del self._flights[key]
        flight.set_result(value)
        return value


def reset():
    """Forget all rate limits and cached values (used by tests)."""
    with _buckets_lock:
        _buckets.clear()
    for cache in TTLCache._instances:
        cache.clear()
