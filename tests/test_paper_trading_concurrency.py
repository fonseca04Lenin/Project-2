"""
Concurrency, ordering and input tests for paper trading, run against an
in-memory Firestore that behaves like the real one where it matters here:
transactions are serialisable (conflicting commits abort and retry), reads must
precede writes, and where() + order_by() on different fields needs an index.
"""
import copy
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services import paper_trading_service as service_module
from app.services.paper_trading_service import PaperTradingService, STARTING_BALANCE

LATENCY = 0.002  # widens the window between a read and the write that follows it


class Aborted(Exception):
    pass


def _stored(value):
    """Firestore hands timestamps back as timezone-aware UTC."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class Snapshot:
    def __init__(self, ref, data):
        self.reference = ref
        self.id = ref.id
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return copy.deepcopy(self._data)


class DocRef:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def collection(self, name):
        return Query(self.db, self.path + (name,))

    def get(self, transaction=None):
        time.sleep(LATENCY)
        with self.db.lock:
            if transaction:
                transaction.check_can_read()
                transaction.doc_reads.setdefault(self.path, self.db.versions.get(self.path, 0))
            return Snapshot(self, copy.deepcopy(self.db.docs.get(self.path)))

    def set(self, data):
        self.db.apply([('set', self.path, data)])

    def update(self, data):
        self.db.apply([('update', self.path, data)])

    def delete(self):
        self.db.apply([('delete', self.path, None)])


class Query:
    def __init__(self, db, path, filters=(), order=None, count=None):
        self.db, self.path = db, path
        self.filters, self.order, self.count = filters, order, count

    def document(self, doc_id):
        return DocRef(self.db, self.path + (doc_id,))

    def where(self, filter):
        return Query(self.db, self.path, self.filters + (filter,), self.order, self.count)

    def order_by(self, field, direction='ASCENDING'):
        return Query(self.db, self.path, self.filters, (field, direction), self.count)

    def limit(self, count):
        return Query(self.db, self.path, self.filters, self.order, count)

    def matches(self):
        """Paths of the matching documents. Caller holds the lock."""
        if self.order and any(f.field != self.order[0] for f in self.filters):
            raise RuntimeError('query requires a composite index')
        ops = {'==': lambda a, b: a == b, '<': lambda a, b: a < b}
        paths = sorted(
            p for p, data in self.db.docs.items()
            if p[:-1] == self.path
            and all(f.field in data and ops[f.op](data[f.field], f.value) for f in self.filters)
        )
        if self.order:
            field, direction = self.order
            paths = sorted(
                (p for p in paths if field in self.db.docs[p]),
                key=lambda p: self.db.docs[p][field],
                reverse=direction == 'DESCENDING',
            )
        return paths[:self.count]

    def stream(self, transaction=None):
        time.sleep(LATENCY)
        with self.db.lock:
            paths = self.matches()
            if transaction:
                transaction.check_can_read()
                transaction.query_reads.append((self, self.db.state_of(paths)))
            return iter([
                Snapshot(DocRef(self.db, p), copy.deepcopy(self.db.docs[p])) for p in paths
            ])


class Transaction:
    def __init__(self, db, max_attempts=5):
        self.db, self.max_attempts = db, max_attempts
        self.begin()

    def begin(self):
        self.doc_reads, self.query_reads, self.writes = {}, [], []

    def check_can_read(self):
        if self.writes:
            raise RuntimeError('read after write in a transaction')

    def set(self, ref, data):
        self.writes.append(('set', ref.path, copy.deepcopy(data)))

    def update(self, ref, data):
        self.writes.append(('update', ref.path, copy.deepcopy(data)))

    def delete(self, ref):
        self.writes.append(('delete', ref.path, None))

    def commit(self):
        time.sleep(LATENCY)
        with self.db.lock:
            stale = any(self.db.versions.get(p, 0) != v for p, v in self.doc_reads.items())
            stale = stale or any(self.db.state_of(q.matches()) != seen for q, seen in self.query_reads)
            if stale:
                self.db.aborts += 1
                raise Aborted()
            self.db.apply(self.writes)


def transactional(operation):
    def run(transaction):
        for _ in range(transaction.max_attempts):
            transaction.begin()
            result = operation(transaction)
            try:
                transaction.commit()
                return result
            except Aborted:
                continue
        raise ValueError('Failed to commit transaction: too much contention')
    return run


class FakeDb:
    def __init__(self):
        self.docs, self.versions = {}, {}
        self.lock = threading.RLock()
        self.aborts = 0

    def collection(self, name):
        return Query(self, (name,))

    def transaction(self, **kwargs):
        return Transaction(self, **kwargs)

    def state_of(self, paths):
        return [(p, self.versions.get(p, 0)) for p in paths]

    def apply(self, writes):
        """Apply writes atomically."""
        with self.lock:
            for op, path, _ in writes:
                if op == 'update' and path not in self.docs:
                    raise KeyError(f'no document to update: {path}')
            for op, path, data in writes:
                if op == 'delete':
                    self.docs.pop(path, None)
                else:
                    data = {k: _stored(copy.deepcopy(v)) for k, v in data.items()}
                    self.docs[path] = {**self.docs[path], **data} if op == 'update' else data
                self.versions[path] = self.versions.get(path, 0) + 1


FAKE_FIRESTORE = SimpleNamespace(
    transactional=transactional,
    FieldFilter=lambda field, op, value: SimpleNamespace(field=field, op=op, value=value),
    Query=SimpleNamespace(DESCENDING='DESCENDING', ASCENDING='ASCENDING'),
)


@pytest.fixture
def db():
    with patch.object(service_module, 'firestore', FAKE_FIRESTORE):
        yield FakeDb()


@pytest.fixture
def svc(db):
    return PaperTradingService(db_client=db)


def concurrently(count, call):
    barrier = threading.Barrier(count)

    def run(_):
        barrier.wait()
        return call()

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


def buy(svc, quantity, price=100.0, symbol='AAPL', **kwargs):
    return svc.place_order('u1', symbol, symbol, 'buy', quantity, kwargs.pop('order_type', 'market'), price, **kwargs)


def sell(svc, quantity, price=100.0, symbol='AAPL', **kwargs):
    return svc.place_order('u1', symbol, symbol, 'sell', quantity, kwargs.pop('order_type', 'market'), price, **kwargs)


def cash(svc):
    return svc.get_or_create_portfolio('u1')['cash_balance']


def shares(svc):
    return {p['symbol']: p['shares'] for p in svc.get_positions('u1')}


def collection(db, name):
    return [data for path, data in db.docs.items() if path[:-1] == ('users', 'u1', name)]


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------

class TestConcurrency:
    def test_concurrent_buys_cannot_overspend(self, svc, db):
        svc.get_or_create_portfolio('u1')

        results = concurrently(10, lambda: buy(svc, 900))

        assert sum(r['success'] for r in results) == 1
        assert cash(svc) == pytest.approx(10_000)
        assert shares(svc) == {'AAPL': 900}
        assert len(collection(db, 'paper_orders')) == 1
        assert len(collection(db, 'paper_trades')) == 1

    def test_concurrent_first_orders_on_new_account(self, svc):
        results = concurrently(10, lambda: buy(svc, 900))

        assert sum(r['success'] for r in results) == 1
        assert cash(svc) == pytest.approx(10_000)

    def test_concurrent_sells_cannot_oversell(self, svc):
        buy(svc, 100)

        results = concurrently(10, lambda: sell(svc, 50))

        assert sum(r['success'] for r in results) == 2
        assert shares(svc) == {}
        assert cash(svc) == pytest.approx(STARTING_BALANCE)

    def test_concurrent_small_buys_all_recorded(self, svc):
        results = concurrently(10, lambda: buy(svc, 10))

        assert all(r['success'] for r in results)
        assert cash(svc) == pytest.approx(90_000)
        assert shares(svc) == {'AAPL': 100}

    def test_pending_order_fills_once(self, svc, db):
        order = buy(svc, 10, price=120.0, order_type='limit', limit_price=100.0)
        assert order['status'] == 'pending'

        concurrently(10, lambda: svc.process_pending_orders('u1', {'AAPL': 99.0}))

        assert len(collection(db, 'paper_trades')) == 1
        assert shares(svc) == {'AAPL': 10}
        assert cash(svc) == pytest.approx(99_000)

    def test_cancel_and_fill_cannot_both_win(self, svc, db):
        for _ in range(10):
            db.docs.clear()
            order = buy(svc, 10, price=120.0, order_type='limit', limit_price=100.0)
            calls = iter([
                lambda: svc.cancel_order('u1', order['order_id']),
                lambda: svc.process_pending_orders('u1', {'AAPL': 99.0}),
            ])
            results = concurrently(2, lambda: next(calls)())

            cancelled = any(r and r['success'] for r in results)
            status = collection(db, 'paper_orders')[0]['status']
            assert status == ('cancelled' if cancelled else 'filled')
            assert len(collection(db, 'paper_trades')) == (0 if cancelled else 1)

    def test_reset_stays_consistent_with_orders_in_flight(self, svc, db):
        for _ in range(5):
            db.docs.clear()
            buy(svc, 100)
            buy(svc, 10, price=120.0, order_type='limit', limit_price=100.0)
            calls = iter([lambda: svc.reset_portfolio('u1')] + [lambda: buy(svc, 10)] * 3)

            results = concurrently(4, lambda: next(calls)())

            assert all(r['success'] for r in results)
            # whatever landed after the reset is fully accounted for, nothing else
            trades = collection(db, 'paper_trades')
            assert cash(svc) == pytest.approx(STARTING_BALANCE - sum(t['total_value'] for t in trades))
            assert shares(svc).get('AAPL', 0) == sum(t['quantity'] for t in trades)
            assert len(collection(db, 'paper_orders')) == len(trades)

    def test_contention_exhaustion_is_reported_without_internals(self, svc, db):
        with patch.object(Transaction, 'commit', side_effect=Aborted()):
            result = buy(svc, 1)

        assert result == {'success': False, 'message': 'Order failed. Please try again.'}


# ---------------------------------------------------------------------------
# Input validation and fill prices
# ---------------------------------------------------------------------------

BAD_NUMBERS = ['nan', 'inf', '-inf', float('nan'), float('inf'), 1e300, 10 ** 400, True, False, -1, 0, None, 'abc', [1]]


class TestInputs:
    @pytest.mark.parametrize('bad', BAD_NUMBERS)
    def test_bad_quantity_rejected(self, svc, db, bad):
        assert buy(svc, bad)['success'] is False
        assert cash(svc) == STARTING_BALANCE
        assert collection(db, 'paper_orders') == []

    @pytest.mark.parametrize('bad', BAD_NUMBERS)
    def test_bad_limit_price_rejected(self, svc, db, bad):
        assert buy(svc, 1, order_type='limit', limit_price=bad)['success'] is False
        assert collection(db, 'paper_orders') == []

    @pytest.mark.parametrize('bad', [float('nan'), float('inf')])
    def test_bad_market_price_rejected(self, svc, bad):
        assert buy(svc, 1, price=bad)['success'] is False

    def test_corrupted_nan_cash_cannot_buy(self, svc, db):
        svc.get_or_create_portfolio('u1')
        db.docs[('users', 'u1', 'paper_portfolio', 'main')]['cash_balance'] = math.nan

        assert buy(svc, 1)['success'] is False

    def test_marketable_buy_limit_fills_at_market(self, svc):
        result = buy(svc, 10, price=100.0, order_type='limit', limit_price=5000.0)

        assert result['fill_price'] == 100.0
        assert cash(svc) == pytest.approx(99_000)

    def test_marketable_sell_limit_fills_at_market(self, svc):
        buy(svc, 10)
        result = sell(svc, 10, price=100.0, order_type='limit', limit_price=5.0)

        assert result['fill_price'] == 100.0
        assert cash(svc) == pytest.approx(STARTING_BALANCE)

    def test_marketable_limit_is_checked_against_market_cost(self, svc):
        # 900 x $5000 is unaffordable, 900 x the $100 market price is not
        assert buy(svc, 900, order_type='limit', limit_price=5000.0)['success'] is True

    def test_resting_order_fills_at_its_limit(self, svc, db):
        buy(svc, 10, price=120.0, order_type='limit', limit_price=100.0)
        svc.process_pending_orders('u1', {'AAPL': 90.0})

        assert collection(db, 'paper_trades')[0]['price'] == 100.0

    def test_fractional_sells_leave_no_residue(self, svc):
        buy(svc, 0.1)
        buy(svc, 0.2)

        assert sell(svc, 0.3)['success'] is True
        assert shares(svc) == {}

    def test_more_than_fifty_pending_orders_are_all_considered(self, svc, db):
        for _ in range(55):
            buy(svc, 1, price=20.0, order_type='limit', limit_price=10.0)
        buy(svc, 1, price=20.0, symbol='MSFT', order_type='limit', limit_price=15.0)

        svc.process_pending_orders('u1', {'MSFT': 12.0})

        assert shares(svc) == {'MSFT': 1}


# ---------------------------------------------------------------------------
# Newest-N reads
# ---------------------------------------------------------------------------

def seed(db, name, field, count, **extra):
    """Documents whose ids sort oldest first, plus the 'start' doc reset writes."""
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(count):
        db.collection('users').document('u1').collection(name).document(f'{i:05d}').set(
            {field: base + timedelta(minutes=i), 'n': i, **extra}
        )


class TestNewestFirst:
    def test_history_keeps_advancing(self, svc, db):
        seed(db, 'paper_history', 'timestamp', 150)
        db.collection('users').document('u1').collection('paper_history').document('start').set(
            {'timestamp': datetime(2025, 1, 1, tzinfo=timezone.utc), 'n': -1}
        )

        assert [h['n'] for h in svc.get_portfolio_history('u1', limit=120)] == list(range(30, 150))

    def test_history_includes_start_when_it_fits(self, svc):
        svc.reset_portfolio('u1')
        buy(svc, 1)

        history = svc.get_portfolio_history('u1')
        assert len(history) == 2
        assert history[0]['id'] == 'start'

    def test_orders_are_newest(self, svc, db):
        seed(db, 'paper_orders', 'created_at', 80, status='filled')

        assert [o['n'] for o in svc.get_orders('u1', limit=5)] == [79, 78, 77, 76, 75]

    def test_orders_by_status_are_newest_without_composite_index(self, svc, db):
        seed(db, 'paper_orders', 'created_at', 80, status='filled')

        assert [o['n'] for o in svc.get_orders('u1', limit=3, status='filled')] == [79, 78, 77]

    def test_trades_are_newest(self, svc, db):
        seed(db, 'paper_trades', 'timestamp', 80)

        assert [t['n'] for t in svc.get_trades('u1', limit=3)] == [79, 78, 77]

    def test_analytics_uses_newest_trades(self, svc, db):
        seed(db, 'paper_trades', 'timestamp', 600, side='sell', realized_pnl=1)
        db.docs[('users', 'u1', 'paper_trades', '00599')]['realized_pnl'] = 1000

        assert svc.get_analytics('u1')['realized_pnl'] == 1499


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@pytest.fixture
def client(svc):
    from flask import Flask
    from app.routes import paper_trading as routes

    app = Flask(__name__)
    app.register_blueprint(routes.paper_trading_bp)
    prices = {'AAPL': 100.0, 'MSFT': 50.0}

    def quote(symbol):
        price = prices.get(symbol)
        return (SimpleNamespace(price=price, name=symbol) if price else None), 'fake'

    with patch.object(routes, 'authenticate_request', return_value=SimpleNamespace(id='u1')), \
         patch.object(routes, '_get_service', return_value=svc), \
         patch.object(routes, 'get_stock_with_fallback', side_effect=quote):
        client = app.test_client()
        client.prices = prices
        yield client


class TestRoutes:
    @pytest.mark.parametrize('path', ['orders', 'trades', 'history'])
    @pytest.mark.parametrize('limit', ['abc', '-5', '0', '1.5', '99999'])
    def test_bad_limit_does_not_500(self, client, path, limit):
        assert client.get(f'/api/paper-trading/{path}?limit={limit}').status_code == 200

    @pytest.mark.parametrize('body', [
        {'symbol': 'AAPL', 'side': 'buy', 'quantity': 'nan'},
        {'symbol': 'AAPL', 'side': 'buy', 'quantity': True},
        {'symbol': 'AAPL', 'side': 'buy', 'quantity': 1, 'order_type': 'limit', 'limit_price': 'inf'},
        {'symbol': 5, 'side': 'buy', 'quantity': 1},
        [1, 2],
    ])
    def test_bad_order_body_is_400(self, client, body):
        assert client.post('/api/paper-trading/orders', json=body).status_code == 400

    def test_market_order_ignores_stray_limit_price(self, client, db):
        body = {'symbol': 'aapl', 'side': 'buy', 'quantity': '2', 'limit_price': 'nan'}

        assert client.post('/api/paper-trading/orders', json=body).status_code == 201
        assert collection(db, 'paper_orders')[0]['limit_price'] is None

    def test_pending_order_on_unheld_symbol_fills_on_portfolio_load(self, client):
        body = {'symbol': 'MSFT', 'side': 'buy', 'quantity': 2, 'order_type': 'limit', 'limit_price': 40}
        assert client.post('/api/paper-trading/orders', json=body).get_json()['status'] == 'pending'
        client.prices['MSFT'] = 39.0

        portfolio = client.get('/api/paper-trading/portfolio').get_json()

        assert [p['symbol'] for p in portfolio['positions']] == ['MSFT']
        assert portfolio['cash_balance'] == 99_920

    def test_errors_do_not_leak_exception_text(self, client, db):
        with patch.object(db, 'transaction', side_effect=RuntimeError('secret-internal-detail')):
            responses = [
                client.post('/api/paper-trading/reset'),
                client.delete('/api/paper-trading/orders/x'),
                client.post('/api/paper-trading/orders', json={'symbol': 'AAPL', 'side': 'buy', 'quantity': 1}),
            ]

        for response in responses:
            assert response.status_code >= 400
            assert 'secret-internal-detail' not in response.get_data(as_text=True)
