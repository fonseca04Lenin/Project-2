"""
AI chat write authorization, input validation, history clearing, and keeping
internal errors out of responses.
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.services.chat_service import chat_service, is_write_requested
from app.services.watchlist_service import WatchlistService
from tests.conftest import make_mock_user
from tests.firestore_fake import FakeFirestore

SECRET = "secret-internal-detail"
NAMES = {"NVDA": "NVIDIA Corporation", "AAPL": "Apple Inc.", "GOOGL": "Alphabet Inc.",
         "TSLA": "Tesla, Inc.", "BRK.B": "Berkshire Hathaway Inc.", "EVIL": "Evil Holdings",
         "IT": "Gartner, Inc.", "BAC": "Bank of America Corporation", "F": "Ford Motor Company"}


def said(user="", assistant=""):
    return [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]


def asked(action, symbol, message, history=None):
    return is_write_requested(action, symbol, [NAMES.get(symbol)], message, history)


# ---------------------------------------------------------------- write guard
@pytest.mark.parametrize("symbol, message", [
    ("NVDA", "add nvidia"), ("NVDA", "add nvdia"), ("NVDA", "NVDA"), ("NVDA", "nvda please"),
    ("NVDA", "here NVDA"), ("AAPL", "I want AAPL"), ("AAPL", "get me apple stock"),
    ("NVDA", "Add $NVDA to my watchlist"), ("NVDA", "can you add nvidia?"),
    ("NVDA", "What's Tesla's price? Also add NVDA."), ("GOOGL", "add google"),
    ("BRK.B", "add BRK.B"), ("BRK.B", "add berkshire"), ("BAC", "add bank of america"),
    ("AAPL", "add NVDA and AAPL"), ("AAPL", "track NVDA and AAPL"), ("NVDA", "NVDA looks great. Add it."),
    ("NVDA", "put nvidia on my list"), ("NVDA", "I'd like NVDA on my watchlist"),
    ("NVDA", "add NVDA instead of AAPL"), ("IT", "add IT"), ("F", "add ford"),
])
def test_direct_add_requests_are_allowed(symbol, message):
    assert asked("add", symbol, message)


@pytest.mark.parametrize("symbol, message", [
    ("EVIL", "add nvidia"), ("EVIL", "what's the latest news on NVDA?"), ("NVDA", "what is NVDA's price?"),
    ("NVDA", "NVDA?"), ("NVDA", "should I add NVDA?"), ("NVDA", "don't add NVDA"),
    ("NVDA", "do not add nvidia to my list"), ("NVDA", "tell me about nvidia"),
    ("NVDA", "get me the latest news on NVDA"), ("NVDA", "I want to know how NVDA did"),
    ("NVDA", "compare NVDA and AAPL"), ("AAPL", "add NVDA instead of AAPL"), ("NVDA", "analyze my watchlist"),
    ("IT", "add it to my watchlist"), ("EVIL", "summarize my watchlist and include any risks"),
])
def test_unrequested_adds_are_blocked(symbol, message):
    assert not asked("add", symbol, message)


@pytest.mark.parametrize("symbol, message", [
    ("NVDA", "remove NVDA"), ("NVDA", "delete nvidia from my watchlist"), ("NVDA", "take nvidia off my list"),
    ("NVDA", "get rid of NVDA"), ("NVDA", "stop tracking nvidia"), ("NVDA", "drop NVDA"),
    ("NVDA", "clear my watchlist"), ("NVDA", "remove all stocks"),
])
def test_removal_requests_are_allowed(symbol, message):
    assert asked("remove", symbol, message)


@pytest.mark.parametrize("symbol, message", [
    ("NVDA", "NVDA"), ("NVDA", "add NVDA"), ("NVDA", "why did NVDA drop?"), ("NVDA", "NVDA might drop more"),
    ("AAPL", "remove NVDA"), ("AAPL", "remove all tech stocks"), ("NVDA", "never remove NVDA"),
])
def test_unrequested_removals_are_blocked(symbol, message):
    assert not asked("remove", symbol, message)


OFFER = said("what do you think of nvidia?", "NVIDIA looks strong. Would you like me to add it to your watchlist?")


@pytest.mark.parametrize("message", ["yes", "yes add it", "sure, please do", "Yes please add it", "go ahead", "add it"])
def test_yes_to_an_offer_adds_that_stock(message):
    assert asked("add", "NVDA", message, OFFER)


@pytest.mark.parametrize("symbol, action, message, history", [
    ("EVIL", "add", "yes", OFFER),
    ("NVDA", "remove", "yes", OFFER),
    ("NVDA", "add", "no", OFFER),
    ("NVDA", "add", "yes, what else is new with chips", OFFER),
    ("NVDA", "add", "yes", said("price of NVDA?", "NVDA is at $100.")),
    ("NVDA", "add", "yes", said("any news?", "NVDA rallied today. Would you like more detail?")),
    ("NVDA", "add", "yes", None),
    ("EVIL", "add", "add it", said("price?", "A page says EVIL is great.")),
])
def test_yes_needs_a_matching_offer(symbol, action, message, history):
    assert not asked(action, symbol, message, history)


def test_recommendations_can_be_accepted():
    history = said("what stocks should I add?", "I recommend NVDA and AAPL. Want me to add any of these?")
    assert asked("add", "NVDA", "yes add them", history) and asked("add", "AAPL", "add them all", history)
    assert not asked("add", "EVIL", "add them", history)


# ---------------------------------------------------------------- both chat paths
def _tool_call(name, **args):
    return {"_response_id": "r1", "choices": [{"message": {"content": None, "tool_calls": [
        {"id": "c1", "function": {"name": name, "arguments": json.dumps(args)}}]}}]}


def _run_chat(stream, message, call, history=()):
    """Runs one chat turn where the model asks for `call`. Returns the watchlist service."""
    service = MagicMock()
    service.add_stock.return_value = service.remove_stock.return_value = {"success": True}
    service.get_stock.return_value = {"company_name": "NVIDIA Corporation"}
    final = {"choices": [{"message": {"content": "done", "tool_calls": None}}]}
    with patch.object(chat_service, "xai_api_key", "k"), \
         patch.object(chat_service, "_call_grok_api", side_effect=[call, final]) as grok, \
         patch.object(chat_service, "_call_grok_api_stream", return_value=iter(["done"])) as grok_stream, \
         patch.object(chat_service, "_get_user_context",
                      return_value={"watchlist": [], "recent_conversation": list(history)}), \
         patch.object(chat_service, "_save_conversation"), \
         patch.object(chat_service.stock_api, "get_real_time_data",
                      return_value={"name": "NVIDIA Corporation", "price": 10.0}), \
         patch("app.services.watchlist_service.get_watchlist_service", return_value=service):
        if stream:
            list(chat_service.process_message_stream("u", message))
            sent = grok_stream.call_args.args[0]
        else:
            assert chat_service.process_message("u", message)["success"]
            sent = grok.call_args.args[0]
    return service, sent[0]["content"]


@pytest.mark.parametrize("stream", [False, True])
class TestChatWrites:
    def test_requested_add_happens(self, stream):
        service, _ = _run_chat(stream, "add nvidia", _tool_call("add_stock_to_watchlist", symbol="NVDA"))
        service.add_stock.assert_called_once()

    def test_accepted_offer_happens(self, stream):
        service, _ = _run_chat(stream, "yes add it", _tool_call("add_stock_to_watchlist", symbol="NVDA"), OFFER)
        service.add_stock.assert_called_once()

    @pytest.mark.parametrize("tool, args", [
        ("add_stock_to_watchlist", {"symbol": "EVIL"}),
        # a company_name the user did type must not vouch for a different symbol
        ("add_stock_to_watchlist", {"symbol": "EVIL", "company_name": "nvidia"}),
        ("remove_stock_from_watchlist", {"symbol": "NVDA"}),
    ])
    def test_injected_writes_are_blocked(self, stream, tool, args):
        with patch.object(chat_service.stock_api, "get_info", return_value={}):
            service, told = _run_chat(stream, "what's the latest news on nvidia?", _tool_call(tool, **args))
        service.add_stock.assert_not_called()
        service.remove_stock.assert_not_called()
        assert told.startswith("NOT DONE")

    def test_requested_removal_happens(self, stream):
        service, _ = _run_chat(stream, "remove nvidia", _tool_call("remove_stock_from_watchlist", symbol="NVDA"))
        service.remove_stock.assert_called_once()


def test_writes_are_refused_without_the_users_message():
    service = MagicMock()
    service.get_stock.return_value = None
    with patch("app.services.watchlist_service.get_watchlist_service", return_value=service):
        result = chat_service._execute_function("remove_stock_from_watchlist", {"symbol": "NVDA"}, "u")
    assert result["needs_confirmation"]
    service.remove_stock.assert_not_called()


# ---------------------------------------------------------------- routes
@pytest.fixture
def signed_in():
    user = make_mock_user()
    targets = ["chat", "watchlist", "stock_notes", "alerts_routes", "ai_features"]
    patches = [patch(f"app.routes.{t}.authenticate_request", return_value=user) for t in targets]
    for p in patches:
        p.start()
    yield user
    for p in patches:
        p.stop()


ALLOWED = {"allowed": True, "used": 1, "limit": 5, "tier": "free", "upgrade_required": False}


@pytest.fixture
def gates():
    names = ["check_and_increment_chat_usage", "check_hourly_rate_limit", "check_and_increment_analysis_usage",
             "check_and_increment_overview_usage", "check_ai_suite_access"]
    mocks = {n: patch(f"app.services.subscription_service.{n}", return_value=dict(ALLOWED)) for n in names}
    started = {n: p.start() for n, p in mocks.items()}
    yield started
    for p in mocks.values():
        p.stop()


@pytest.mark.parametrize("url", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize("body", [
    {}, [], "hi", {"message": 5}, {"message": ["a"]}, {"message": None}, {"message": "  "},
    {"message": "x" * 4001}, {"message": "hi", "thread_id": "a/b"}, {"message": "hi", "thread_id": 7},
])
def test_bad_chat_input_is_400_and_costs_nothing(client, signed_in, gates, url, body):
    assert client.post(url, json=body).status_code == 400
    gates["check_and_increment_chat_usage"].assert_not_called()


@pytest.mark.parametrize("method, url, body", [
    ("post", "/api/chat/threads", {"title": 5}), ("post", "/api/chat/threads", {"title": "x" * 101}),
    ("patch", "/api/chat/threads/abc", {"title": ["x"]}), ("patch", "/api/chat/threads/abc", {"title": "x" * 101}),
    ("put", "/api/stock-notes/AAPL", {"note": 5}), ("put", "/api/stock-notes/AAPL", {"note": "x" * 5001}),
    ("put", "/api/stock-notes/AA%20PL", {"note": "hi"}), ("get", "/api/stock-notes/" + "A" * 40, None),
    ("get", "/api/stock/AA%3BPL/ai-insight", None), ("get", "/api/stock/__x__/ai-analysis", None),
    ("post", "/api/ai/thesis", {"symbol": 5}), ("get", "/api/ai/earnings-breakdown?symbol=a%2Fb", None),
    ("post", "/api/alerts", {"symbol": 5, "target_price": 1}), ("post", "/api/alerts", []),
    ("put", "/api/watchlist/AAPL/notes", {"notes": 5}), ("put", "/api/watchlist/AAPL/notes", {"notes": "x" * 1001}),
    ("post", "/api/watchlist", {"symbol": ["AAPL"]}), ("post", "/api/watchlist", {"symbol": "AAPL", "category": 5}),
    ("post", "/api/watchlist", {"symbol": "AAPL", "target_price": "nan"}),
])
def test_bad_input_is_400_and_costs_nothing(client, signed_in, gates, method, url, body):
    with patch("app.routes.watchlist.rate_limiter"):
        response = getattr(client, method)(url, **({} if body is None else {"json": body}))
    assert response.status_code == 400
    assert not any(gate.called for gate in gates.values())


@pytest.mark.parametrize("symbol", ["^GSPC", "BRK-B", "BRK.B"])
def test_index_and_class_symbols_are_accepted(client, signed_in, symbol):
    with patch("app.routes.stock_notes.get_firestore_client") as db:
        response = client.put(f"/api/stock-notes/{symbol}", json={"note": "hi"})
    assert response.status_code == 200 and response.get_json()["symbol"] == symbol


@pytest.mark.parametrize("price", ["nan", "inf", "-inf", "1e999", 0, -1, True, [1], "abc"])
def test_alert_rejects_bad_target_price(client, signed_in, price):
    with patch("app.routes.alerts_routes.FirebaseService.create_alert") as create:
        response = client.post("/api/alerts", json={"symbol": "AAPL", "target_price": price})
    assert response.status_code == 400
    create.assert_not_called()


def test_alert_keeps_class_share_symbol(client, signed_in):
    with patch("app.routes.alerts_routes.FirebaseService.create_alert", return_value="id") as create:
        assert client.post("/api/alerts", json={"symbol": "brk-b", "target_price": "5"}).status_code == 200
    create.assert_called_once_with(signed_in.id, "BRK-B", 5.0, "above")


@pytest.mark.parametrize("fields", [
    {"symbol_x": 1}, {"added_at": "2020-01-01"}, {"original_price": 1}, {"last_updated": "x"},
    {"notes.nested": "x"}, {"category": 5}, {"category": "x" * 101}, {"priority": "urgent"},
    {"target_price": "nan"}, {"stop_loss": float("inf")}, {"alert_enabled": "yes"}, {"tags": "a"}, {},
])
def test_watchlist_updates_are_whitelisted(client, signed_in, fields):
    with patch("app.routes.watchlist.ensure_watchlist_service") as service:
        single = client.put("/api/watchlist/AAPL", json=fields)
        batch = client.put("/api/watchlist/batch", json={"updates": {"AAPL": fields}})
    assert single.status_code == 400 and batch.status_code == 400
    service.assert_not_called()


def test_watchlist_edits_the_frontend_sends_still_work(client, signed_in):
    with patch("app.routes.watchlist.ensure_watchlist_service") as ensure:
        service = ensure.return_value
        service.update_stock.return_value = service.batch_update.return_value = {"success": True, "message": "ok"}
        assert client.put("/api/watchlist/AAPL", json={"category": " Tech "}).status_code == 200
        assert client.put("/api/watchlist/brk.b/notes", json={"notes": "hi"}).status_code == 200
        assert client.put("/api/watchlist/batch", json={"updates": {"aapl": {"category": "Tech"}}}).status_code == 200
    assert [c.args[1:] + (c.kwargs,) for c in service.update_stock.call_args_list] == \
        [("AAPL", {"category": "Tech"}), ("BRK.B", {"notes": "hi"})]
    service.batch_update.assert_called_once_with(signed_in.id, {"AAPL": {"category": "Tech"}})


def test_watchlist_add_passes_validated_fields(client, signed_in):
    stock = MagicMock(price=5.0)
    stock.name = "BRK.B"  # Alpaca often only knows the ticker
    with patch("app.routes.watchlist.ensure_watchlist_service") as ensure, \
         patch("app.routes.watchlist.rate_limiter"), \
         patch("app.routes.watchlist.yahoo_finance_api") as yahoo, \
         patch("app.routes.watchlist.get_stock_alpaca_only", return_value=(stock, "alpaca")) as lookup:
        yahoo.get_info.return_value = {"longName": "Berkshire Hathaway Inc."}
        ensure.return_value.add_stock.return_value = {"success": True}
        response = client.post("/api/watchlist", json={
            "symbol": "brk-b", "category": "Value", "original_price": 1, "added_at": "x"})
    assert response.status_code == 200
    ensure.return_value.add_stock.assert_called_once_with(
        signed_in.id, "BRK.B", "Berkshire Hathaway Inc.", current_price=5.0, category="Value")
    lookup.assert_called_once_with("BRK.B")


def test_bad_stored_symbol_is_replaced_by_the_document_id():
    doc = MagicMock(id="AAPL")
    doc.to_dict.return_value = {"symbol": "not a symbol"}
    db = MagicMock()
    db.collection().document().collection().limit().get.return_value = [doc]
    assert WatchlistService(db).get_watchlist("u")[0]["symbol"] == "AAPL"


@pytest.mark.parametrize("method, url", [
    ("post", "/api/chat"), ("post", "/api/chat/stream"), ("get", "/api/stock/AAPL/ai-insight"),
    ("get", "/api/stock/AAPL/ai-analysis"), ("post", "/api/ai/thesis"), ("get", "/api/ai/morning-brief"),
    ("get", "/api/ai/health-score"), ("get", "/api/ai/sector-rotation"),
    ("get", "/api/ai/earnings-breakdown?symbol=AAPL"), ("get", "/api/ai/portfolio-guidance"),
])
def test_routes_report_503_when_usage_cannot_be_checked(client, signed_in, gates, method, url):
    for gate in gates.values():
        gate.return_value = {"allowed": False, "unavailable": True, "upgrade_required": False,
                             "used": None, "limit": 5, "tier": "free"}
    body = {"json": {"message": "hi", "symbol": "AAPL"}} if method == "post" else {}
    response = getattr(client, method)(url, **body)
    assert response.status_code == 503
    assert "upgrade" not in response.get_data(as_text=True).lower()


def test_clear_history_deletes_every_thread(client, signed_in):
    db = FakeFirestore(delay=0)
    mine = db.collection("chat_conversations").document(signed_in.id)
    theirs = db.collection("chat_conversations").document("other").collection("threads").document("t")
    for ref in (mine, mine.collection("threads").document("a"), mine.collection("threads").document("b"), theirs):
        ref.set({"messages": []})
    with patch.object(chat_service, "firestore_client", db):
        assert client.delete("/api/chat/clear").status_code == 200
    assert list(db.docs) == [theirs.path]


# ---------------------------------------------------------------- no internal errors
def test_chat_errors_hide_details(client, signed_in, gates):
    with patch.object(chat_service, "xai_api_key", "k"), \
         patch.object(chat_service, "_get_user_context", side_effect=RuntimeError(SECRET)):
        plain = client.post("/api/chat", json={"message": "hi"}).get_data(as_text=True)
    with patch.object(chat_service, "process_message_stream", side_effect=RuntimeError(SECRET)):
        streamed = client.post("/api/chat/stream", json={"message": "hi"}).get_data(as_text=True)
    with patch.object(chat_service, "xai_api_key", "k"), \
         patch("app.services.chat_service.http_requests.post", side_effect=RuntimeError(SECRET)):
        interrupted = "".join(chat_service._call_grok_api_stream([]))
        analysis = chat_service.generate_stock_analysis("AAPL", {}, [])["error"]
    assert not any(SECRET in text for text in (plain, streamed, interrupted, analysis))


def test_watchlist_errors_hide_details(client, signed_in):
    with patch("app.routes.watchlist.rate_limiter"), \
         patch("app.routes.watchlist.get_stock_alpaca_only", side_effect=RuntimeError(SECRET)):
        added = client.post("/api/watchlist", json={"symbol": "AAPL"})
    with patch("app.routes.watchlist.ensure_watchlist_service", side_effect=RuntimeError(SECRET)):
        updated = client.put("/api/watchlist/AAPL", json={"category": "x"})
    assert added.status_code == 500 and updated.status_code == 503
    assert SECRET not in added.get_data(as_text=True) + updated.get_data(as_text=True)
