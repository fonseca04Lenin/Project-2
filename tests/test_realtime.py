"""
Regression tests: socket connection gate, connection cleanup, stale prices,
circuit breaker, bounded caches and symbol validation.
"""
import json
import time
from unittest.mock import MagicMock, patch

import pytest

from app import socketio_events as ev
from app.extensions import socketio
from app.services import services
from app.services import stock as st

HANDSHAKE = "/socket.io/?EIO=4&transport=polling"


def _verify(token):
    return {"uid": token[len("token-"):]} if token.startswith("token-") else None


# ---------------------------------------------------------------- connection gate
class TestSocketGate:
    @pytest.fixture(autouse=True)
    def _setup(self, app):
        self.client = app.test_client()
        self.eio = socketio.server.eio
        self.gate = self.eio.handle_request.__self__
        with patch.object(ev.FirebaseService, "verify_token", side_effect=_verify):
            yield
        for sid in list(self.eio.sockets):
            self.close(sid)
        self.gate.sessions.clear()
        self.gate.waiting.clear()

    def close(self, sid):
        # wait=True would block: no client is draining the outgoing queue
        self.eio.sockets[sid].close(wait=False)

    def open(self, user="alice", ip="1.1.1.1", url=HANDSHAKE, **headers):
        headers = {"X-Forwarded-For": ip, **headers}
        if user:
            headers["Authorization"] = f"Bearer token-{user}"
        return self.client.get(url, headers=headers)

    def sid(self, response):
        return json.loads(response.get_data(as_text=True)[1:])["sid"]

    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer forged"}])
    def test_no_valid_token_creates_no_session(self, headers):
        assert self.open(user=None, **headers).status_code == 401
        assert not self.eio.sockets

    def test_websocket_cannot_be_the_first_request(self):
        r = self.open(url="/socket.io/?EIO=4&transport=websocket",
                      Upgrade="websocket", Connection="Upgrade")
        assert r.status_code == 400
        assert not self.eio.sockets

    def test_upgrade_of_an_unknown_session_is_refused(self):
        r = self.open(url="/socket.io/?EIO=4&transport=websocket&sid=nope",
                      Upgrade="websocket", Connection="Upgrade")
        assert r.status_code == 400

    def test_token_binds_the_connection_to_its_user(self):
        url = f"{HANDSHAKE}&sid={self.sid(self.open())}"
        self.client.post(url, data="40")
        assert "40" in self.client.get(url).get_data(as_text=True)
        assert "alice" in services.connected_users.values()

    def test_per_user_limit_and_slots_are_returned(self):
        sids = [self.sid(self.open(ip=f"10.0.0.{i}")) for i in range(ev.MAX_SOCKETS_PER_USER)]
        assert self.open(ip="10.0.0.99").status_code == 429
        self.close(sids[0])
        assert self.open(ip="10.0.0.99").status_code == 200

    def test_per_ip_limit_uses_the_rightmost_forwarded_address(self):
        for i in range(ev.MAX_SOCKETS_PER_IP):
            assert self.open(user=f"u{i}", ip=f"9.9.9.{i}, 2.2.2.2").status_code == 200
        assert self.open(user="extra", ip="8.8.8.8, 2.2.2.2").status_code == 429

    def test_total_limit(self):
        with patch.object(ev, "MAX_SOCKETS", 2):
            assert self.open("a", "1.0.0.1").status_code == 200
            assert self.open("b", "1.0.0.2").status_code == 200
            assert self.open("c", "1.0.0.3").status_code == 503

    def test_thread_holding_requests_are_limited(self):
        sid = self.sid(self.open())
        with patch.object(ev, "MAX_SOCKET_THREADS", 0):
            assert self.client.get(f"{HANDSHAKE}&sid={sid}").status_code == 503

    def test_one_waiting_poll_per_session(self):
        sid = self.sid(self.open())
        self.gate.waiting.add((sid, "polling"))
        assert self.client.get(f"{HANDSHAKE}&sid={sid}").status_code == 503


# ---------------------------------------------------------------- connection cleanup
def test_cleanup_keeps_old_connections_that_are_still_open():
    old = time.time() - services.CONNECTION_TIMEOUT - 10
    with patch.object(services, "connected_users", {"live": "alice", "gone": "alice", "solo": "bob"}), \
         patch.object(services, "connection_timestamps", {"live": old, "gone": old, "solo": old}), \
         patch.object(services, "active_stocks", {"alice": {"AAPL"}, "bob": {"MSFT"}}), \
         patch.object(services, "active_stocks_timestamps", {}), \
         patch.object(services, "_is_socket_connected", side_effect=lambda sid: sid == "live"):
        services.cleanup_inactive_connections()
        assert services.connected_users == {"live": "alice"}
        assert services.connection_timestamps["live"] > old
        assert services.active_stocks == {"alice": {"AAPL"}}


# ---------------------------------------------------------------- live prices
class TestFinnhubPrices:
    def feed(self):
        feed = ev.FinnhubPriceFeed()
        feed.subscribed.add("AAPL")
        feed._on_message(None, json.dumps({"type": "trade", "data": [{"s": "AAPL", "p": 10}]}))
        return feed

    def test_price_expires(self):
        feed = self.feed()
        price, received_at = feed.fresh_price("AAPL")
        assert price == 10
        with patch.object(ev.time, "time", return_value=received_at + feed.PRICE_MAX_AGE + 1):
            assert feed.fresh_price("AAPL") is None

    def test_unsubscribe_and_disconnect_drop_prices(self):
        feed = self.feed()
        feed.unsubscribe_symbol("AAPL")
        assert feed.fresh_price("AAPL") is None
        feed = self.feed()
        feed._on_close(None, 1006, None)
        assert feed.fresh_price("AAPL") is None


# ---------------------------------------------------------------- circuit breaker
def _boom():
    raise RuntimeError("down")


def test_breaker_counts_only_consecutive_failures():
    breaker = st.ImprovedCircuitBreaker(failure_threshold=3)
    for _ in range(5):
        for _ in range(2):
            with pytest.raises(RuntimeError):
                breaker.call(_boom, endpoint_key="k")
        breaker.call(lambda: 1, endpoint_key="k")
    assert breaker.get_state("k") == "CLOSED"
    for _ in range(3):
        with pytest.raises(RuntimeError):
            breaker.call(_boom, endpoint_key="k")
    assert breaker.get_state("k") == "OPEN"


# ---------------------------------------------------------------- bounded storage
def test_caches_and_breaker_states_are_bounded():
    cache = st.SmartCache(maxsize=3)
    for i in range(10):
        cache.set(i, i)
    assert list(cache.cache) == [7, 8, 9]

    breaker = st.ImprovedCircuitBreaker()
    breaker._states.maxsize = 3
    for i in range(10):
        breaker.get_state(f"seen-{i}")
        breaker.call(lambda: 1, endpoint_key=f"ok-{i}")
    assert breaker.endpoint_states == {}
    for i in range(10):
        with pytest.raises(RuntimeError):
            breaker.call(_boom, endpoint_key=f"bad-{i}")
    assert len(breaker.endpoint_states) == 3


# ---------------------------------------------------------------- symbols
def _alpaca():
    return st.ImprovedAlpacaAPI(api_key="k", secret_key="s")


def test_batch_sends_only_symbols_alpaca_accepts():
    api = _alpaca()
    response = MagicMock(status_code=200)
    response.json.return_value = {"AAPL": {"latestTrade": {"p": 1.5}}}
    with patch.object(st.requests, "get", return_value=response) as get, \
         patch.object(api, "_get_company_name", return_value="Apple"):
        result = api.get_batch_snapshots(["AAPL", "^GSPC", "BRK-B", "BRK.B", "a/b", None])
    assert get.call_args.kwargs["params"] == {"symbols": "AAPL,BRK.B"}
    assert list(result) == ["AAPL"]


@pytest.mark.parametrize("symbol", ["../account", "A?x=1", "A#", "A B", "A%2F"])
def test_unsafe_symbols_never_reach_an_upstream_url(symbol):
    with patch.object(st.requests, "get") as get, patch.object(st.yf, "Ticker") as ticker:
        assert _alpaca().get_real_time_data(symbol) is None
        assert _alpaca().get_info(symbol) == {}
        assert st.StocktwitsAPI().get_stock_messages(symbol)["messages"] == []
        assert st.StocktwitsAPI().get_symbol_sentiment(symbol) is None
        assert st.YahooFinanceAPI().get_real_time_data(symbol) is None
        assert st.YahooFinanceAPI().get_ohlcv_data(symbol, "2026-01-01", "2026-02-01") is None
        assert st.FinancialModelingPrepAPI().get_company_profile(symbol) == {}
    get.assert_not_called()
    ticker.assert_not_called()


@pytest.mark.parametrize("symbol", ["AAPL", "^GSPC", "BRK-B", "BTC-USD", "EURUSD=X", "0700.HK", "M&M.NS"])
def test_real_symbols_are_still_accepted(symbol):
    assert st.is_safe_symbol(symbol)


@pytest.mark.parametrize("symbol", ["brk-b", "^GSPC"])
def test_socket_events_keep_punctuated_symbols(symbol):
    assert ev._event_symbol({"symbol": symbol}) == symbol.upper()


def test_api_keys_are_not_logged(caplog, capsys):
    error = st.requests.ConnectionError(
        "Max retries exceeded with url: /api/v1/news?category=general&token=abc123secret (Caused by X)")
    with patch.object(st.requests, "get", side_effect=error):
        st.NewsAPI().get_market_news()
        st.NewsAPI().get_company_news("AAPL")
        st.FinnhubAPI().get_company_profile("AAPL")
        st.FinnhubAPI().get_price_target("AAPL")
    out = capsys.readouterr().out + caplog.text
    assert "token=***" in out
    assert "abc123secret" not in out
