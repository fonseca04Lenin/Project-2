"""
Regression tests: live-connection auth, session handling, duplicate
subscriptions, invented market data, and AI chat tool results.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app import socketio_events as ev
from app.extensions import socketio
from app.services import subscription_service as subs
from tests.conftest import make_mock_user


def _verify(token):
    return {"alice-token": {"uid": "alice"}, "bob-token": {"uid": "bob"}}.get(token)


# ---------------------------------------------------------------- live connection
class TestSocketAuth:
    @pytest.fixture(autouse=True)
    def _setup(self, app):
        self.app = app
        service = MagicMock()
        service.get_watchlist.return_value = [{"symbol": "AAPL", "original_price": 100}]
        with patch.object(ev.FirebaseService, "verify_token", side_effect=_verify), \
             patch.object(ev, "get_watchlist_service_lazy", return_value=service):
            self.clients = []
            yield
            for c in self.clients:
                if c.is_connected():
                    c.disconnect()

    def connect(self):
        c = socketio.test_client(self.app)
        c.get_received()
        self.clients.append(c)
        return c

    def prices_received(self, client, uid="alice"):
        socketio.emit("watchlist_updated", {"prices": []}, room=f"watchlist_{uid}")
        return [m for m in client.get_received() if m["name"] == "watchlist_updated"]

    @pytest.mark.parametrize("payload", [
        {"user_id": "alice"}, {"user_id": "alice", "token": "forged"}, {}, None, "alice",
    ])
    def test_claiming_a_user_id_gets_nothing(self, payload):
        c = self.connect()
        c.emit("join_user_room", payload)
        c.emit("join_watchlist_updates", payload)
        assert self.prices_received(c) == []
        assert "alice" not in ev.connected_users.values()

    def test_valid_token_receives_own_updates_only(self):
        c = self.connect()
        c.emit("join_watchlist_updates", {"token": "bob-token", "user_id": "alice"})
        assert self.prices_received(c, "alice") == []
        assert len(self.prices_received(c, "bob")) == 1

    def test_switching_user_leaves_the_old_room(self):
        c = self.connect()
        c.emit("join_watchlist_updates", {"token": "alice-token"})
        c.emit("join_watchlist_updates", {"token": "bob-token"})
        assert self.prices_received(c, "alice") == []
        assert len(self.prices_received(c, "bob")) == 1

    def test_closing_one_tab_keeps_the_other_live(self):
        a, b = self.connect(), self.connect()
        a.emit("join_watchlist_updates", {"token": "alice-token"})
        b.emit("join_watchlist_updates", {"token": "alice-token"})
        a.disconnect()
        assert "alice" in ev.symbol_to_users["AAPL"]
        b.disconnect()
        assert "AAPL" not in ev.symbol_to_users

    def test_ai_chat_is_not_reachable_over_the_socket(self):
        c = self.connect()
        with patch("app.services.chat_service.chat_service.process_message") as process:
            c.emit("chat_message", {"user_id": "alice", "message": "hi"})
        process.assert_not_called()
        assert c.get_received() == []


# ---------------------------------------------------------------- sessions
class TestSession:
    def _login(self, client):
        user = make_mock_user(uid="alice")
        with patch("app.auth.FirebaseService.authenticate_with_token", return_value=user):
            client.post("/api/auth/login", json={"idToken": "alice-token"})
        return user

    def _whoami(self, client, user, headers=None):
        seen = []
        with patch("app.auth.FirebaseService.get_user_by_id", return_value=user), \
             patch("app.services.services.FirebaseService.verify_token", side_effect=_verify), \
             patch("app.routes.alerts_routes.FirebaseService.get_alerts",
                   side_effect=lambda uid, sym: seen.append(uid) or []):
            status = client.get("/api/alerts", headers=headers or {}).status_code
        return status, seen

    def test_post_logout_ends_the_session(self, client):
        user = self._login(client)
        assert self._whoami(client, user) == (200, ["alice"])
        assert client.post("/api/auth/logout").status_code == 200
        assert self._whoami(client, user) == (401, [])

    def test_token_beats_a_leftover_session(self, client):
        user = self._login(client)
        assert self._whoami(client, user, {"Authorization": "Bearer bob-token"}) == (200, ["bob"])

    def test_bad_token_does_not_fall_back_to_the_session(self, client):
        user = self._login(client)
        assert self._whoami(client, user, {"Authorization": "Bearer forged"}) == (401, [])


# ---------------------------------------------------------------- billing
def _sub(status="active", price="price_pro_monthly", sid="sub_1"):
    return {"id": sid, "status": status, "items": {"data": [{"id": "si_1", "price": {"id": price}}]}}


class TestCheckout:
    def run(self, existing, customer="cus_1", price="price_elite_monthly", portal_error=False):
        stripe = MagicMock()
        stripe.Subscription.list.return_value = {"data": existing}
        stripe.checkout.Session.list.return_value = {"data": [{"id": "cs_old"}]}
        stripe.checkout.Session.create.return_value = SimpleNamespace(url="checkout")
        portal = [RuntimeError("not enabled")] if portal_error else []
        stripe.billing_portal.Session.create.side_effect = portal + [SimpleNamespace(url="portal")]
        db = MagicMock()
        doc = db.collection().document().get()
        doc.exists = True
        doc.to_dict.return_value = {"stripe_customer_id": customer} if customer else {}
        with patch.object(subs, "_stripe", return_value=stripe), patch.object(subs, "_get_db", return_value=db):
            url = subs.create_checkout_session("u", "u@x.com", price, "ok", "no")
        return url, stripe

    def test_new_customer_gets_checkout_with_trial(self):
        url, stripe = self.run([], customer=None)
        assert url == "checkout"
        assert stripe.checkout.Session.create.call_args.kwargs["subscription_data"]["trial_period_days"] == 7

    @pytest.mark.parametrize("status", ["active", "trialing"])
    def test_upgrade_changes_the_existing_subscription(self, status):
        url, stripe = self.run([_sub(status)])
        assert url == "portal"
        stripe.checkout.Session.create.assert_not_called()
        flow = stripe.billing_portal.Session.create.call_args.kwargs["flow_data"]["subscription_update_confirm"]
        assert flow == {"subscription": "sub_1", "items": [{"id": "si_1", "price": "price_elite_monthly", "quantity": 1}]}

    @pytest.mark.parametrize("existing", [
        [_sub("past_due")], [_sub("unpaid")], [_sub(), _sub(sid="sub_2")], [_sub(price="price_elite_monthly")],
    ])
    def test_other_live_subscriptions_open_the_portal(self, existing):
        url, stripe = self.run(existing)
        assert url == "portal"
        stripe.checkout.Session.create.assert_not_called()
        assert "flow_data" not in stripe.billing_portal.Session.create.call_args.kwargs

    def test_portal_without_plan_switching_still_never_starts_a_second_subscription(self):
        url, stripe = self.run([_sub()], portal_error=True)
        assert url == "portal"
        stripe.checkout.Session.create.assert_not_called()

    def test_returning_customer_gets_no_second_trial(self):
        url, stripe = self.run([_sub("canceled")])
        assert url == "checkout"
        assert "trial_period_days" not in stripe.checkout.Session.create.call_args.kwargs["subscription_data"]
        stripe.checkout.Session.expire.assert_called_once_with("cs_old")

    def test_database_error_stops_checkout(self):
        with patch.object(subs, "_stripe"), patch.object(subs, "_get_db", side_effect=RuntimeError("down")):
            with pytest.raises(RuntimeError):
                subs.create_checkout_session("u", "u@x.com", "price_pro_monthly", "ok", "no")

    @pytest.mark.parametrize("ended, written", [("sub_old", False), ("sub_new", True)])
    def test_old_subscription_ending_keeps_newer_access(self, ended, written):
        db = MagicMock()
        ref = db.collection().document()
        ref.get().exists = True
        ref.get().to_dict.return_value = {"stripe_subscription_id": "sub_new", "subscription_status": "active"}
        event = {**_sub("canceled", sid=ended), "metadata": {"firebase_uid": "u"}}
        with patch.object(subs, "_get_db", return_value=db):
            subs._sync_subscription(event)
        assert ref.set.called is written


# ---------------------------------------------------------------- market data
class TestNoInventedData:
    @pytest.mark.parametrize("failure", [{"return_value": []}, {"side_effect": RuntimeError("down")}])
    def test_missing_sources_return_nothing(self, client, failure):
        with patch("app.routes.market.finnhub_api") as fh:
            for name in ("get_insider_transactions", "get_recommendation_trends", "get_earnings_calendar"):
                getattr(fh, name).configure_mock(**failure)
            assert client.get("/api/market/insider-trading/ZZZZQ").get_json() == []
            assert client.get("/api/market/earnings").get_json() == []
            ratings = client.get("/api/market/analyst-ratings/ZZZZQ").get_json()
        assert ratings["analysts"] == [] and ratings["consensus_rating"] is None and ratings["price_target_avg"] is None

    def test_real_insider_trades_still_show(self, client):
        rows = [{"name": "Jane", "change": -5, "transactionPrice": 10, "transactionDate": "2026-12-01"},
                {"name": "Grant", "change": 0, "transactionDate": "2026-12-02"}]
        with patch("app.routes.market.finnhub_api") as fh:
            fh.get_insider_transactions.return_value = rows
            got = client.get("/api/market/insider-trading/AAPL").get_json()
        assert [(r["filer_name"], r["transaction_type"], r["shares"]) for r in got] == [("Jane", "SELL", 5)]

    def test_market_analysis_without_data_skips_the_ai(self, client):
        with patch("yfinance.download", side_effect=RuntimeError("down")), patch("requests.post") as post:
            got = client.get("/api/market/analysis").get_json()
        post.assert_not_called()
        assert got["analysis"] is None and got["fallback"] is True
        assert got["data"] == {"topMovers": [], "sectorPerformance": [], "upcomingEvents": []}

    def test_news_failure_returns_no_headlines(self):
        from app.services.stock import NewsAPI
        with patch("app.services.stock.requests.get", side_effect=RuntimeError("down")):
            assert NewsAPI().get_market_news() == []


# ---------------------------------------------------------------- AI chat
class TestChatTools:
    @pytest.fixture
    def chat(self):
        from app.services.chat_service import chat_service
        return chat_service

    def ask(self, chat, name, args):
        return chat._format_function_result(chat._execute_function(name, args, "u"), name)

    QUOTES = {"AAPL": {"name": "Apple", "price": 337.45, "change_percent": -0.35},
              "MSFT": {"name": "Microsoft", "price": 437.26, "change_percent": 1.2}}

    def test_price_reaches_the_ai(self, chat):
        with patch.object(chat, "_get_quotes", return_value=self.QUOTES):
            text = self.ask(chat, "get_stock_price", {"symbol": "aapl"})
        assert "337.45" in text and "-0.35" in text

    def test_comparison_reaches_the_ai(self, chat):
        with patch.object(chat, "_get_quotes", return_value=self.QUOTES), \
             patch.object(chat.stock_api, "get_info", return_value={"trailingPE": 31.5}):
            text = self.ask(chat, "compare_stocks", {"symbols": ["AAPL", "MSFT", "NOPE"]})
        assert all(x in text for x in ("337.45", "437.26", "31.5", "NOPE"))

    def test_news_reaches_the_ai(self, chat):
        with patch.object(chat.news_api, "get_company_news", return_value=[{"title": "Big launch"}]):
            assert "Big launch" in self.ask(chat, "get_market_news", {"symbols": ["AAPL"]})
        with patch.object(chat.news_api, "get_company_news", return_value=[]):
            assert self.ask(chat, "get_market_news", {"symbols": ["AAPL"]}).startswith("FAILED")

    def test_watchlist_tools_and_missing_prices(self, chat):
        service = MagicMock()
        service.get_watchlist.return_value = [{"symbol": "AAPL", "notes": "keep"}, {"symbol": "XYZ"}]
        with patch("app.services.watchlist_service.get_watchlist_service", return_value=service), \
             patch.object(chat, "_get_quotes", return_value=self.QUOTES), \
             patch.object(chat, "_get_conversation_history", return_value=[]):
            details = self.ask(chat, "get_watchlist_details", {})
            analysis = self.ask(chat, "analyze_watchlist", {})
            prompt = chat._build_system_prompt("u", chat._get_user_context("u"))
        assert "337.45" in details and "keep" in details and "null" in details
        assert "Average portfolio change: -0.35%" in analysis and "No price available for: 1" in analysis
        assert "Flat: 0" in analysis
        assert "337.45" in prompt

    def test_quotes_use_previous_close_and_omit_failures(self, chat):
        alpaca = MagicMock()
        alpaca.get_batch_snapshots.return_value = {"AAPL": {"name": "Apple", "price": 110.0, "prev_close": 100.0}}
        with patch("app.services.services.alpaca_api", alpaca), \
             patch("app.services.services.get_stock_with_fallback", return_value=(None, "none")):
            quotes = chat._get_quotes(["AAPL", "BRK-B"])
        assert quotes == {"AAPL": {"name": "Apple", "price": 110.0, "change_percent": 10.0}}
        alpaca.get_batch_snapshots.assert_called_once_with(["AAPL"])
