"""
Abuse protection on the public API: rate limits, shared caching of paid upstream
calls, secret leaks, input validation, request size and cross-site requests.
No test here reaches the network.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.config import Config
from app.utils import rate_limit as rl
from tests.conftest import make_mock_user

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "fake-youtube-key-123"


@pytest.fixture(autouse=True)
def _fresh_limits_and_caches():
    rl.reset()
    yield
    rl.reset()


def _in_parallel(app, path, n=8):
    results = []

    def get():
        with app.test_client() as c:
            results.append(c.get(path))

    threads = [threading.Thread(target=get) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    return results


def _youtube_ok():
    response = MagicMock(status_code=200)
    response.json.return_value = {"items": [{"id": {"videoId": "abc"}, "snippet": {"title": "T"}}]}
    return response


@pytest.fixture
def youtube_key():
    with patch.object(Config, "YOUTUBE_API_KEY", FAKE_KEY):
        yield


# ---------------------------------------------------------------- rate limits
class TestRateLimits:
    def hit(self, client, **kwargs):
        return client.get("/api/youtube/search", **kwargs)  # no "q": cheap 400

    def test_limit_returns_429_with_retry_after_and_cors(self, client):
        assert [self.hit(client).status_code for _ in range(20)] == [400] * 20
        blocked = self.hit(client, headers={"Origin": "https://aistocksage.com"})
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert blocked.headers["Access-Control-Allow-Origin"] == "https://aistocksage.com"

    def test_each_client_has_its_own_limit(self, client):
        for _ in range(21):
            self.hit(client, headers={"X-Forwarded-For": "203.0.113.1"})
        assert self.hit(client, headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 400

    def test_forged_forwarded_for_cannot_dodge_the_limit(self, client):
        # The proxy appends the real address after whatever the client sent
        codes = [self.hit(client, headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"}).status_code
                 for i in range(21)]
        assert codes[-1] == 429

    def test_a_large_watchlist_is_not_limited(self, client):
        with patch("app.routes.stock_data._timed_price_lookup", return_value=(None, None)):
            codes = {client.get("/api/company/AAPL").status_code for _ in range(210)}
        assert codes == {404}

    def test_limit_refills_over_time(self):
        with patch.object(rl.time, "monotonic", return_value=100.0):
            assert rl._take_token("k", 2, 60) == 0
            assert rl._take_token("k", 2, 60) == 0
            assert rl._take_token("k", 2, 60) > 0
        with patch.object(rl.time, "monotonic", return_value=131.0):
            assert rl._take_token("k", 2, 60) == 0


# ---------------------------------------------------------------- caching
class TestSharedUpstreamCalls:
    def test_concurrent_analysis_requests_make_one_paid_call(self, app):
        def slow_post(*args, **kwargs):
            time.sleep(0.2)
            response = MagicMock()
            response.json.return_value = {"choices": [{"message": {"content": "Up today."}}]}
            return response

        movers = [{"symbol": "AAPL", "change": 1.0, "price": 10.0, "sector": "Technology"}]
        with patch("app.routes.market._load_top_movers", return_value=movers), \
             patch("app.routes.market._load_sector_performance", return_value=[]), \
             patch.dict(os.environ, {"XAI_API_KEY": "fake"}), \
             patch("requests.post", side_effect=slow_post) as post:
            responses = _in_parallel(app, "/api/market/analysis")
            with app.test_client() as c:
                responses.append(c.get("/api/market/analysis"))

        assert post.call_count == 1
        assert [r.get_json()["analysis"] for r in responses] == ["Up today."] * 9

    def test_failed_analysis_is_not_retried_on_every_request(self, client):
        movers = [{"symbol": "AAPL", "change": 1.0, "price": 10.0, "sector": "Technology"}]
        with patch("app.routes.market._load_top_movers", return_value=movers), \
             patch("app.routes.market._load_sector_performance", return_value=[]), \
             patch.dict(os.environ, {"XAI_API_KEY": "fake"}), \
             patch("requests.post", side_effect=RuntimeError("down")) as post:
            bodies = [client.get("/api/market/analysis").get_json() for _ in range(3)]
        assert post.call_count == 1
        assert all(b["fallback"] is True and b["data"]["topMovers"] == movers for b in bodies)

    def test_concurrent_cold_location_requests_fetch_once(self, app):
        calls = []

        def slow_fetch():
            calls.append(1)
            time.sleep(0.2)
            return {"companies": [{"symbol": "AAPL"}], "count": 1}

        with patch("app.routes.map_companies._fetch_company_locations", side_effect=slow_fetch):
            responses = _in_parallel(app, "/api/companies/locations")
        assert len(calls) == 1
        assert [r.get_json()["count"] for r in responses] == [1] * 8

    def test_screener_is_cached_and_hides_error_details(self, client):
        with patch("yfinance.download", side_effect=RuntimeError("secret-detail")) as download:
            responses = [client.get("/api/screener/daily-price-jumps") for _ in range(3)]
        assert download.call_count == 1
        assert {r.status_code for r in responses} == {502}
        assert b"secret-detail" not in responses[0].data

    def test_unknown_screener_is_rejected_before_any_download(self, client):
        with patch("yfinance.download") as download:
            assert client.get("/api/screener/nope").status_code == 400
        download.assert_not_called()

    def test_cache_is_bounded(self):
        cache = rl.TTLCache(ttl=60, max_entries=3)
        for i in range(10):
            cache.get_or_load(i, lambda: i)
        assert len(cache._data) == 3

    def test_cache_keeps_the_old_value_when_a_refresh_fails(self):
        cache = rl.TTLCache(ttl=0, failure_ttl=60)
        assert cache.get_or_load("k", lambda: "old") == "old"
        assert cache.get_or_load("k", lambda: None) == "old"


# ---------------------------------------------------------------- YouTube
class TestYouTube:
    def test_key_is_sent_in_a_header_and_results_are_cached(self, client, youtube_key):
        with patch("requests.get", return_value=_youtube_ok()) as get:
            first = client.get("/api/youtube/search?q=Tim%20Cook")
            second = client.get("/api/youtube/search?q=tim%20cook")
        assert get.call_count == 1
        assert get.call_args.kwargs["headers"] == {"X-Goog-Api-Key": FAKE_KEY}
        assert FAKE_KEY not in str(get.call_args.kwargs["params"])
        assert first.get_json()["videos"] == second.get_json()["videos"] != []

    def test_errors_never_expose_the_key(self, client, youtube_key, caplog):
        error = RuntimeError(f"failed: https://www.googleapis.com/youtube/v3/search?key={FAKE_KEY}")
        with patch("requests.get", side_effect=error):
            resp = client.get("/api/youtube/search?q=x")
        assert resp.status_code == 200 and resp.get_json()["videos"] == []
        assert FAKE_KEY not in resp.get_data(as_text=True)
        assert FAKE_KEY not in caplog.text

    @pytest.mark.parametrize("value", ["abc", "", "-5", "9999", "1.5", "9" * 5000])
    def test_bad_max_results_is_clamped(self, client, youtube_key, value):
        with patch("requests.get", return_value=_youtube_ok()) as get:
            assert client.get(f"/api/youtube/search?q=x&max_results={value}").status_code == 200
        assert 1 <= get.call_args.kwargs["params"]["maxResults"] <= 10


# ---------------------------------------------------------------- symbols
class TestSymbols:
    @pytest.mark.parametrize("symbol", ["AAPL", "^GSPC", "BRK-B", "BRK.B", "EUR=X", "btc-usd", "RELIANCE.NS",
                                        "BAJAJ-AUTO.NS", "M&M.NS"])
    def test_real_symbols_are_accepted(self, symbol):
        assert rl.is_valid_symbol(symbol)

    @pytest.mark.parametrize("symbol", ["", "A" * 30, "AAPL&token=x", "A B", "..", "AAPL\n", "<x>", "A?b", None, 5])
    def test_junk_is_rejected(self, symbol):
        assert not rl.is_valid_symbol(symbol)

    @pytest.mark.parametrize("path", [
        "/api/company/{}", "/api/company/{}/network", "/api/chart/{}", "/api/news/company/{}",
        "/api/stocktwits/{}", "/api/stocktwits/{}/sentiment",
        "/api/market/insider-trading/{}", "/api/market/analyst-ratings/{}",
    ])
    def test_routes_reject_junk_before_calling_upstream(self, client, path):
        with patch("app.routes.stock_data._timed_price_lookup") as price, \
             patch("app.routes.news_social.news_api") as news, \
             patch("app.routes.news_social.stocktwits_api") as social, \
             patch("app.routes.market.finnhub_api") as finnhub, \
             patch("yfinance.Ticker") as ticker:
            resp = client.get(path.format("AAPL%26token%3Dx"))
        assert resp.status_code == 400
        for upstream in (price, ticker):
            upstream.assert_not_called()
        assert not (news.method_calls or social.method_calls or finnhub.method_calls)


# ---------------------------------------------------------------- request size and bad input
class TestInput:
    def test_oversized_body_is_refused(self, client):
        resp = client.post("/api/auth/login", data=b"x" * (1024 * 1024 + 1), content_type="application/json")
        assert resp.status_code == 413

    def test_largest_profile_picture_fits(self, client):
        body = {"profile_picture": "data:image/" + "a" * 699_000}
        with patch("app.routes.core.authenticate_request", return_value=None):
            assert client.post("/api/user/profile-picture", json=body).status_code == 401

    @pytest.mark.parametrize("path", ["/api/auth/register", "/api/auth/login", "/api/auth/set-username", "/api/search"])
    @pytest.mark.parametrize("body", ["", "[1]", "not json", "null"])
    def test_malformed_bodies_get_400(self, client, path, body):
        assert client.post(path, data=body, content_type="application/json").status_code == 400

    def test_registration_errors_are_generic(self, client):
        with patch("app.auth.FirebaseService.authenticate_with_token", side_effect=RuntimeError("secret-detail")):
            resp = client.post("/api/auth/register", json={"name": "a", "email": "a@b.c", "idToken": "t"})
        assert resp.status_code == 400 and b"secret-detail" not in resp.data

    @pytest.mark.parametrize("username", ["<script>", "a b c", "ab/cd", "héllo", 12345])
    def test_odd_usernames_are_refused(self, client, username):
        with patch("app.auth.FirebaseService.set_user_username") as save, \
             patch("app.auth.FirebaseService.authenticate_with_token", return_value=make_mock_user()):
            resp = client.post("/api/auth/set-username", json={"idToken": "t", "username": username})
        assert resp.status_code == 400
        save.assert_not_called()


# ---------------------------------------------------------------- cookies and cross-site requests
class TestCrossSite:
    PORTAL = "/api/billing/portal"

    def post(self, client, path=PORTAL, cookie=True, **headers):
        if cookie:
            client.set_cookie("session", "signed-in")
        with patch("app.routes.billing.authenticate_request", return_value=None):
            return client.post(path, headers={k.replace("_", "-"): v for k, v in headers.items()})

    @pytest.mark.parametrize("headers", [
        {"Origin": "https://evil.example"}, {"Origin": "null"},
        {"Origin": "https://aistocksage.com.evil.example"}, {"Referer": "https://evil.example/page"},
    ])
    def test_cross_site_post_with_cookie_is_blocked(self, client, headers):
        assert self.post(client, **headers).status_code == 403

    @pytest.mark.parametrize("headers", [
        {"Origin": "https://aistocksage.com"}, {"Origin": "https://www.aistocksage.com"},
        {"Origin": "http://localhost"}, {},
    ])
    def test_our_own_origins_pass(self, client, headers):
        assert self.post(client, **headers).status_code == 401  # reached the route

    def test_bearer_and_cookieless_requests_are_unaffected(self, client):
        assert self.post(client, cookie=False, Origin="https://evil.example").status_code == 401
        assert self.post(client, Origin="https://evil.example", Authorization="Bearer t").status_code == 401

    def test_stripe_webhook_is_unaffected(self, client):
        with patch("app.services.subscription_service.handle_stripe_webhook", return_value=True):
            resp = self.post(client, "/api/billing/webhook", Origin="https://evil.example",
                             Stripe_Signature="sig")
        assert resp.status_code == 200

    @pytest.mark.parametrize("env,expected", [
        ({"RAILWAY_ENVIRONMENT": "production"}, "True True None"),
        ({}, "False True Lax"),
    ])
    def test_cookie_settings(self, env, expected):
        base = {k: v for k, v in os.environ.items() if k not in ("RAILWAY_ENVIRONMENT", "FLASK_ENV")}
        code = ("from app.config import Config as C;"
                "print(C.SESSION_COOKIE_SECURE, C.SESSION_COOKIE_HTTPONLY, C.SESSION_COOKIE_SAMESITE)")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**base, **env},
                             capture_output=True, text=True, check=True).stdout.strip()
        assert out == expected

    def test_app_uses_the_cookie_settings(self, app):
        assert app.config["SESSION_COOKIE_SAMESITE"] == Config.SESSION_COOKIE_SAMESITE
        assert app.config["MAX_CONTENT_LENGTH"] == 1024 * 1024
