"""
Unit tests for PaperTradingService business logic.

Firestore is replaced by a mock db_client or the in-memory fake, or
higher-level service methods are patched, so tests focus on logic.
"""
import pytest
from unittest.mock import MagicMock

from app.services.paper_trading_service import PaperTradingService, STARTING_BALANCE
from tests.test_paper_trading_concurrency import db, svc  # noqa: F401 (fixtures)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_svc(portfolio_data=None):
    """Return a PaperTradingService with a mock Firestore client."""
    mock_db = MagicMock()

    portfolio_doc = MagicMock()
    portfolio_doc.exists = portfolio_data is not None
    portfolio_doc.to_dict.return_value = portfolio_data or {}

    doc_ref = MagicMock()
    doc_ref.get.return_value = portfolio_doc
    mock_db.collection.return_value.document.return_value.collection.return_value.document.return_value = doc_ref

    svc = PaperTradingService(db_client=mock_db)
    return svc, mock_db


# ---------------------------------------------------------------------------
# Portfolio creation
# ---------------------------------------------------------------------------

class TestGetOrCreatePortfolio:
    def test_creates_portfolio_when_missing(self, svc, db):
        result = svc.get_or_create_portfolio("user1")

        assert ('users', 'user1', 'paper_portfolio', 'main') in db.docs
        assert result["cash_balance"] == STARTING_BALANCE
        assert result["initial_balance"] == STARTING_BALANCE

    def test_returns_existing_portfolio(self):
        existing = {"cash_balance": 75_000.0, "initial_balance": 100_000.0}
        svc, mock_db = make_svc(portfolio_data=existing)
        ref = mock_db.collection.return_value.document.return_value.collection.return_value.document.return_value

        result = svc.get_or_create_portfolio("user1")

        ref.set.assert_not_called()
        assert result["cash_balance"] == 75_000.0


# ---------------------------------------------------------------------------
# Order validation
# ---------------------------------------------------------------------------

class TestValidateOrder:
    def _validate(self, side, quantity, cash=50_000.0, position=None):
        svc = PaperTradingService(db_client=MagicMock())
        return svc._validate_order("AAPL", side, quantity, 100.0, cash, position)

    def test_buy_with_sufficient_cash_is_valid(self):
        assert self._validate("buy", 10, cash=5_000.0)["valid"] is True

    def test_buy_with_insufficient_cash_is_invalid(self):
        result = self._validate("buy", 100, cash=500.0)
        assert result["valid"] is False
        assert "Insufficient cash" in result["message"]
        assert "10,000.00" in result["message"]

    def test_sell_without_any_position_is_invalid(self):
        result = self._validate("sell", 10)
        assert result["valid"] is False
        assert "No position in AAPL" in result["message"]

    def test_sell_more_than_held_is_invalid(self):
        result = self._validate("sell", 10, position={"shares": 5})
        assert result["valid"] is False
        assert "10" in result["message"]
        assert "5" in result["message"]

    def test_sell_exact_shares_is_valid(self):
        assert self._validate("sell", 10, position={"shares": 10})["valid"] is True


# ---------------------------------------------------------------------------
# Place order
# ---------------------------------------------------------------------------

class TestPlaceOrder:
    @pytest.fixture
    def svc(self, svc):
        """A service on the fake Firestore, holding some AAPL to sell."""
        svc.place_order("u1", "AAPL", "Apple", "buy", 20, "market", 100.0)
        svc._apply_fill = MagicMock(wraps=svc._apply_fill)
        return svc

    def test_invalid_side_returns_error(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "short", 10, "market", 150.0)
        assert result["success"] is False
        assert "buy or sell" in result["message"]

    def test_zero_quantity_returns_error(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 0, "market", 150.0)
        assert result["success"] is False
        assert "greater than zero" in result["message"]

    def test_invalid_price_returns_error(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10, "market", 0)
        assert result["success"] is False

    def test_market_buy_fills_immediately(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10, "market", 150.0)

        assert result["success"] is True
        assert result["status"] == "filled"
        assert result["fill_price"] == 150.0
        assert result["total_value"] == 1500.0
        svc._apply_fill.assert_called_once()

    def test_market_sell_fills_immediately(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "sell", 5, "market", 200.0)

        assert result["success"] is True
        assert result["status"] == "filled"
        svc._apply_fill.assert_called_once()

    def test_limit_buy_becomes_pending_when_price_above_limit(self, svc):
        # current price 155 > limit 150 → should NOT fill
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10, "limit", 155.0, limit_price=150.0)

        assert result["success"] is True
        assert result["status"] == "pending"
        assert result["fill_price"] is None
        svc._apply_fill.assert_not_called()

    def test_limit_buy_fills_when_price_at_or_below_limit(self, svc):
        # current price 145 <= limit 150 → fills immediately
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10, "limit", 145.0, limit_price=150.0)

        assert result["success"] is True
        assert result["status"] == "filled"
        svc._apply_fill.assert_called_once()

    def test_limit_sell_becomes_pending_when_price_below_limit(self, svc):
        # current price 145 < limit 150 → pending
        result = svc.place_order("u1", "AAPL", "Apple", "sell", 5, "limit", 145.0, limit_price=150.0)

        assert result["success"] is True
        assert result["status"] == "pending"
        svc._apply_fill.assert_not_called()

    def test_limit_order_without_limit_price_returns_error(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10, "limit", 150.0)

        assert result["success"] is False
        assert "Limit price required" in result["message"]

    def test_validation_failure_blocks_order(self, svc):
        result = svc.place_order("u1", "AAPL", "Apple", "buy", 10_000, "market", 200.0)
        assert result["success"] is False
        assert "Insufficient cash" in result["message"]
        svc._apply_fill.assert_not_called()


# ---------------------------------------------------------------------------
# Cancel order
# ---------------------------------------------------------------------------

class TestCancelOrder:
    def _place_pending(self, svc):
        return svc.place_order("u1", "AAPL", "Apple", "buy", 1, "limit", 155.0, limit_price=150.0)["order_id"]

    def test_cancel_pending_order_succeeds(self, svc):
        order_id = self._place_pending(svc)

        assert svc.cancel_order("u1", order_id)["success"] is True
        assert svc.get_orders("u1")[0]["status"] == "cancelled"

    def test_cancel_nonexistent_order_returns_error(self, svc):
        result = svc.cancel_order("u1", "ghost-order")
        assert result["success"] is False
        assert "not found" in result["message"]

    def test_cancel_filled_order_returns_error(self, svc):
        order_id = svc.place_order("u1", "AAPL", "Apple", "buy", 1, "market", 150.0)["order_id"]

        result = svc.cancel_order("u1", order_id)
        assert result["success"] is False
        assert "filled" in result["message"]


# ---------------------------------------------------------------------------
# Portfolio summary
# ---------------------------------------------------------------------------

class TestGetPortfolioSummary:
    def test_empty_portfolio_shows_starting_balance(self):
        svc = PaperTradingService(db_client=MagicMock())
        svc.get_or_create_portfolio = MagicMock(
            return_value={"cash_balance": STARTING_BALANCE, "initial_balance": STARTING_BALANCE}
        )
        svc.get_positions = MagicMock(return_value=[])

        result = svc.get_portfolio_summary("u1")
        assert result["cash_balance"] == STARTING_BALANCE
        assert result["positions_value"] == 0.0
        assert result["total_value"] == STARTING_BALANCE
        assert result["total_return"] == 0.0
        assert result["total_return_pct"] == 0.0

    def test_unrealized_pnl_calculated_correctly(self):
        svc = PaperTradingService(db_client=MagicMock())
        svc.get_or_create_portfolio = MagicMock(
            return_value={"cash_balance": 90_000.0, "initial_balance": 100_000.0}
        )
        svc.get_positions = MagicMock(return_value=[
            {"symbol": "AAPL", "shares": 10, "avg_cost": 100.0, "last_price": 100.0},
        ])

        # Current price is 150, avg cost was 100 → unrealized PnL = 500
        result = svc.get_portfolio_summary("u1", price_map={"AAPL": 150.0})
        assert result["unrealized_pnl"] == pytest.approx(500.0)
        assert result["positions_value"] == pytest.approx(1500.0)
        assert result["total_value"] == pytest.approx(91_500.0)


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

class TestGetAnalytics:
    def test_no_trades_returns_zeroed_stats(self):
        svc = PaperTradingService(db_client=MagicMock())
        svc.get_trades = MagicMock(return_value=[])

        result = svc.get_analytics("u1")
        assert result["total_trades"] == 0
        assert result["win_rate"] == 0
        assert result["realized_pnl"] == 0

    def test_win_rate_calculated_correctly(self):
        svc = PaperTradingService(db_client=MagicMock())
        svc.get_trades = MagicMock(return_value=[
            {"side": "buy",  "realized_pnl": 0},
            {"side": "sell", "realized_pnl": 200.0},
            {"side": "sell", "realized_pnl": -50.0},
            {"side": "sell", "realized_pnl": 100.0},
        ])

        result = svc.get_analytics("u1")
        assert result["total_sells"] == 3
        # 2 wins out of 3 sells
        assert result["win_rate"] == pytest.approx(200 / 3)
        assert result["realized_pnl"] == pytest.approx(250.0)

    def test_best_and_worst_trade_identified(self):
        svc = PaperTradingService(db_client=MagicMock())
        svc.get_trades = MagicMock(return_value=[
            {"side": "sell", "realized_pnl": 500.0, "symbol": "AAPL"},
            {"side": "sell", "realized_pnl": -200.0, "symbol": "TSLA"},
            {"side": "sell", "realized_pnl": 100.0, "symbol": "MSFT"},
        ])

        result = svc.get_analytics("u1")
        assert result["best_trade"]["realized_pnl"] == 500.0
        assert result["worst_trade"]["realized_pnl"] == -200.0
