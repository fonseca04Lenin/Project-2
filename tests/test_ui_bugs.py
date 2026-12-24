"""Regressions for bugs found by testing the live site."""

from unittest.mock import MagicMock, patch

from app.services.stock import CompanyInfoService, to_alpaca_symbol, to_yahoo_symbol
from app.socketio_events import _emit_finnhub_price, symbol_to_users, _last_emitted


def test_live_price_does_not_report_since_added_change_as_day_change():
    symbol_to_users['UITEST']['u1'] = 100.0
    _last_emitted.pop('UITEST', None)
    try:
        with patch('app.socketio_events.socketio') as sio:
            _emit_finnhub_price('UITEST', 50.0)
        row = sio.emit.call_args[0][1]['prices'][0]
        assert row['price'] == 50.0
        assert not {'change_percent', 'priceChangePercent', 'price_change_percent'} & set(row)
    finally:
        symbol_to_users.pop('UITEST', None)


def test_yahoo_dividend_yield_is_already_a_percentage():
    fmt = CompanyInfoService._format_dividend_yield
    assert fmt(MagicMock(), 0.89) == '0.89%'
    assert fmt(MagicMock(), 3.4) == '3.40%'
    assert fmt(MagicMock(), 0) is None
    assert fmt(MagicMock(), None) is None


def test_share_class_symbols_are_converted_for_each_provider():
    assert to_alpaca_symbol('BRK-B') == 'BRK.B'
    assert to_yahoo_symbol('BRK.B') == 'BRK-B'
    for untouched in ('AAPL', 'BTC-USD', '^GSPC', 'VOD.L', 'EUR=X'):
        assert to_alpaca_symbol(untouched) == untouched
        assert to_yahoo_symbol(untouched) == untouched
