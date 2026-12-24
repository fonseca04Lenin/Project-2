"""
Paper Trading Service
Simulates real trading using live market prices with virtual money.
Data stored in Firestore under users/{user_id}/ following the same pattern as watchlist_service.py.
"""

import logging
import math
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional, Any

from firebase_admin import firestore

logger = logging.getLogger(__name__)

STARTING_BALANCE = 100_000.00
COMMISSION = 0.00  # Zero commission (like modern brokers)
MAX_POSITION_PCT = 0.50  # Max 50% of portfolio in a single position
MAX_QUANTITY = 1_000_000_000
MAX_PRICE = 1_000_000_000
SHARE_EPSILON = 1e-9  # float residue left over after fractional-share sells
MAX_TXN_ATTEMPTS = 10


def parse_positive_number(value, maximum: float) -> Optional[float]:
    """Return value as a finite float in (0, maximum], or None if it isn't one."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number <= 0 or number > maximum:
        return None
    return number


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_portfolio(now: datetime) -> Dict[str, Any]:
    return {
        'cash_balance': STARTING_BALANCE,
        'initial_balance': STARTING_BALANCE,
        'created_at': now,
        'updated_at': now,
    }


class PaperTradingService:
    """
    Manages paper trading portfolios per user in Firestore.

    Firestore layout under users/{user_id}/:
        paper_portfolio          <- single document (cash, initial_balance, etc.)
        paper_positions/{symbol} <- one doc per open position
        paper_orders/{order_id}  <- every order (filled + pending + cancelled)
        paper_trades/{trade_id}  <- immutable ledger of filled executions
        paper_history/{YYYY-MM-DD} <- daily/per-trade portfolio value snapshots

    Every change to money, shares or order status happens in a Firestore
    transaction. Placing, filling and resetting all read and write the portfolio
    document, so they are serialised per user, across processes.
    """

    def __init__(self, db_client=None):
        self.db = db_client or firestore.client()

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _portfolio_ref(self, user_id: str):
        return self.db.collection('users').document(user_id).collection('paper_portfolio').document('main')

    def _positions_ref(self, user_id: str):
        return self.db.collection('users').document(user_id).collection('paper_positions')

    def _orders_ref(self, user_id: str):
        return self.db.collection('users').document(user_id).collection('paper_orders')

    def _trades_ref(self, user_id: str):
        return self.db.collection('users').document(user_id).collection('paper_trades')

    def _history_ref(self, user_id: str):
        return self.db.collection('users').document(user_id).collection('paper_history')

    def _run_transaction(self, operation):
        """Run operation(transaction), retried on contention. It must read before it writes."""
        transaction = self.db.transaction(max_attempts=MAX_TXN_ATTEMPTS)
        return firestore.transactional(operation)(transaction)

    def _read_account(self, transaction, user_id: str):
        """Return (portfolio, {symbol: position}) as seen by the transaction."""
        doc = self._portfolio_ref(user_id).get(transaction=transaction)
        portfolio = doc.to_dict() if doc.exists else _new_portfolio(_now())
        positions = {
            d.id: d.to_dict()
            for d in self._positions_ref(user_id).stream(transaction=transaction)
        }
        return portfolio, positions

    def _serialize(self, data: Dict) -> Dict:
        """Convert datetime objects to ISO strings for JSON serialisation."""
        result = {}
        for k, v in data.items():
            if isinstance(v, datetime):
                result[k] = v.isoformat()
            else:
                result[k] = v
        return result

    # ------------------------------------------------------------------ #
    # Portfolio                                                            #
    # ------------------------------------------------------------------ #

    def get_or_create_portfolio(self, user_id: str) -> Dict[str, Any]:
        """Return portfolio doc, creating it with $100k if it doesn't exist yet."""
        try:
            ref = self._portfolio_ref(user_id)
            doc = ref.get()
            if doc.exists:
                return doc.to_dict()

            # First time — initialise portfolio. Re-check inside a transaction so a
            # slow creator cannot overwrite a balance that has already been traded.
            def create(transaction):
                current = ref.get(transaction=transaction)
                if current.exists:
                    return current.to_dict()
                portfolio = _new_portfolio(_now())
                transaction.set(ref, portfolio)
                return portfolio

            portfolio = self._run_transaction(create)
            logger.info("Initialised paper portfolio for user %s", user_id)
            return portfolio
        except Exception as e:
            logger.error("Error get_or_create_portfolio for %s: %s", user_id, e)
            raise

    def get_positions(self, user_id: str) -> List[Dict[str, Any]]:
        """Return all open positions as a list of dicts."""
        try:
            docs = self._positions_ref(user_id).stream()
            positions = []
            for doc in docs:
                data = doc.to_dict()
                data['symbol'] = doc.id
                positions.append(data)
            return positions
        except Exception as e:
            logger.error("Error getting positions for %s: %s", user_id, e)
            return []

    def get_portfolio_summary(self, user_id: str, price_map: Dict[str, float] = None) -> Dict[str, Any]:
        """
        Return full portfolio summary including live P&L.
        price_map: {symbol: current_price} — caller must supply current prices.
        """
        try:
            portfolio = self.get_or_create_portfolio(user_id)
            positions = self.get_positions(user_id)
            price_map = price_map or {}

            cash = portfolio.get('cash_balance', STARTING_BALANCE)
            initial = portfolio.get('initial_balance', STARTING_BALANCE)

            enriched_positions = []
            positions_value = 0.0
            unrealized_pnl = 0.0

            for pos in positions:
                symbol = pos['symbol']
                shares = pos.get('shares', 0)
                avg_cost = pos.get('avg_cost', 0)
                current_price = price_map.get(symbol, pos.get('last_price', avg_cost))

                market_value = shares * current_price
                cost_basis = shares * avg_cost
                pnl = market_value - cost_basis
                pnl_pct = (pnl / cost_basis * 100) if cost_basis > 0 else 0.0

                positions_value += market_value
                unrealized_pnl += pnl

                enriched_positions.append({
                    'symbol': symbol,
                    'company_name': pos.get('company_name', symbol),
                    'shares': shares,
                    'avg_cost': avg_cost,
                    'current_price': current_price,
                    'market_value': market_value,
                    'cost_basis': cost_basis,
                    'unrealized_pnl': pnl,
                    'unrealized_pnl_pct': pnl_pct,
                    'opened_at': pos.get('opened_at', ''),
                })

            total_value = cash + positions_value
            total_return = total_value - initial
            total_return_pct = (total_return / initial * 100) if initial > 0 else 0.0

            return {
                'cash_balance': cash,
                'initial_balance': initial,
                'positions_value': positions_value,
                'total_value': total_value,
                'total_return': total_return,
                'total_return_pct': total_return_pct,
                'unrealized_pnl': unrealized_pnl,
                'positions': enriched_positions,
                'created_at': portfolio.get('created_at', ''),
            }
        except Exception as e:
            logger.error("Error getting portfolio summary for %s: %s", user_id, e)
            raise

    # ------------------------------------------------------------------ #
    # Orders                                                               #
    # ------------------------------------------------------------------ #

    def place_order(
        self,
        user_id: str,
        symbol: str,
        company_name: str,
        side: str,            # 'buy' | 'sell'
        quantity: float,
        order_type: str,      # 'market' | 'limit'
        current_price: float,
        limit_price: float = None,
    ) -> Dict[str, Any]:
        """
        Place a paper trading order.

        Market orders fill immediately at current_price.
        Limit orders:
          - BUY  limit: store as pending if current_price > limit_price, else fill immediately
          - SELL limit: store as pending if current_price < limit_price, else fill immediately
        A limit order that is marketable when placed fills at current_price, which
        is never worse than the limit.
        """
        try:
            symbol = symbol.upper()
            side = side.lower()

            if side not in ('buy', 'sell'):
                return {'success': False, 'message': 'Side must be buy or sell'}
            quantity = parse_positive_number(quantity, MAX_QUANTITY)
            if quantity is None:
                return {
                    'success': False,
                    'message': f'Quantity must be greater than zero and at most {MAX_QUANTITY:,}',
                }
            current_price = parse_positive_number(current_price, MAX_PRICE)
            if current_price is None:
                return {'success': False, 'message': 'Invalid current price'}

            is_fillable = True
            if order_type == 'limit':
                limit_price = parse_positive_number(limit_price, MAX_PRICE)
                if limit_price is None:
                    return {'success': False, 'message': 'Limit price required for limit orders'}
                if side == 'buy' and current_price > limit_price:
                    is_fillable = False
                elif side == 'sell' and current_price < limit_price:
                    is_fillable = False
            else:
                limit_price = None

            fill_price = current_price if is_fillable else None
            total_value = quantity * fill_price if is_fillable else None
            order_id = str(uuid.uuid4())

            def submit(transaction):
                portfolio, positions = self._read_account(transaction, user_id)
                now = _now()

                if is_fillable:
                    validation = self._validate_order(
                        symbol, side, quantity, fill_price,
                        portfolio.get('cash_balance', 0), positions.get(symbol),
                    )
                    if not validation['valid']:
                        return validation['message']

                transaction.set(self._orders_ref(user_id).document(order_id), {
                    'symbol': symbol,
                    'company_name': company_name,
                    'side': side,
                    'order_type': order_type,
                    'quantity': quantity,
                    'limit_price': limit_price,
                    'fill_price': fill_price,
                    'total_value': total_value,
                    'status': 'filled' if is_fillable else 'pending',
                    'created_at': now,
                    'filled_at': now if is_fillable else None,
                })

                if is_fillable:
                    self._apply_fill(
                        transaction, user_id, portfolio, positions, order_id,
                        symbol, company_name, side, quantity, fill_price, now,
                    )
                else:
                    # Touch the portfolio so a concurrent reset cannot miss this order.
                    transaction.set(self._portfolio_ref(user_id), {**portfolio, 'updated_at': now})
                return None

            rejection = self._run_transaction(submit)
            if rejection:
                return {'success': False, 'message': rejection}

            return {
                'success': True,
                'order_id': order_id,
                'status': 'filled' if is_fillable else 'pending',
                'message': (
                    f'{"Bought" if side == "buy" else "Sold"} {quantity} share(s) of {symbol} at ${fill_price:.2f}'
                    if is_fillable
                    else f'Limit order placed — will fill when {symbol} reaches ${limit_price:.2f}'
                ),
                'fill_price': fill_price,
                'total_value': total_value,
            }

        except Exception as e:
            logger.error("Error placing order for %s: %s", user_id, e)
            return {'success': False, 'message': 'Order failed. Please try again.'}

    def _validate_order(
        self, symbol: str, side: str, quantity: float, price: float,
        cash: float, position: Optional[Dict],
    ) -> Dict:
        total_cost = quantity * price

        if side == 'buy':
            # isfinite: a NaN balance compares False both ways and must not allow buys
            if not math.isfinite(cash) or cash < total_cost:
                return {
                    'valid': False,
                    'message': f'Insufficient cash. Need ${total_cost:,.2f}, have ${cash:,.2f}',
                }
            return {'valid': True}

        # sell — check position exists with enough shares
        if position is None:
            return {'valid': False, 'message': f'No position in {symbol} to sell'}
        held = position.get('shares', 0)
        if not math.isfinite(held) or quantity > held + SHARE_EPSILON:
            return {
                'valid': False,
                'message': f'Cannot sell {quantity} shares — only holding {held}',
            }
        return {'valid': True}

    def _apply_fill(
        self, transaction, user_id: str, portfolio: Dict, positions: Dict[str, Dict],
        order_id: str, symbol: str, company_name: str,
        side: str, quantity: float, fill_price: float, now: datetime
    ):
        """
        Queue the position, cash, trade and snapshot writes for one fill.
        portfolio and positions must have been read in this transaction.
        """
        pos_ref = self._positions_ref(user_id).document(symbol)
        cash = portfolio.get('cash_balance', 0)
        total_value = quantity * fill_price
        realized_pnl = 0.0
        pos = positions.get(symbol)

        if side == 'buy':
            cash -= total_value
            if pos is not None:
                old_shares = pos.get('shares', 0)
                old_avg = pos.get('avg_cost', fill_price)
                new_shares = old_shares + quantity
                new_avg = ((old_shares * old_avg) + (quantity * fill_price)) / new_shares
                changes = {
                    'shares': new_shares,
                    'avg_cost': new_avg,
                    'last_price': fill_price,
                    'last_updated': now,
                }
                transaction.update(pos_ref, changes)
                positions[symbol] = {**pos, **changes}
            else:
                positions[symbol] = {
                    'symbol': symbol,
                    'company_name': company_name,
                    'shares': quantity,
                    'avg_cost': fill_price,
                    'last_price': fill_price,
                    'opened_at': now,
                    'last_updated': now,
                }
                transaction.set(pos_ref, positions[symbol])

        else:  # sell
            cash += total_value
            avg_cost = pos.get('avg_cost', fill_price)
            realized_pnl = (fill_price - avg_cost) * quantity
            new_shares = pos.get('shares', 0) - quantity

            if new_shares <= SHARE_EPSILON:
                transaction.delete(pos_ref)
                del positions[symbol]
            else:
                changes = {
                    'shares': new_shares,
                    'last_price': fill_price,
                    'last_updated': now,
                }
                transaction.update(pos_ref, changes)
                positions[symbol] = {**pos, **changes}

        # Update cash
        transaction.set(self._portfolio_ref(user_id), {**portfolio, 'cash_balance': cash, 'updated_at': now})

        # Write trade record (immutable ledger)
        trade_id = str(uuid.uuid4())
        transaction.set(self._trades_ref(user_id).document(trade_id), {
            'symbol': symbol,
            'company_name': company_name,
            'side': side,
            'quantity': quantity,
            'price': fill_price,
            'total_value': total_value,
            'realized_pnl': realized_pnl,
            'order_id': order_id,
            'timestamp': now,
        })

        # Save snapshot for history chart, using last_price as best estimate
        positions_value = sum(
            p.get('shares', 0) * p.get('last_price', p.get('avg_cost', 0)) for p in positions.values()
        )
        snapshot_id = now.strftime('%Y%m%d_%H%M%S_') + str(uuid.uuid4())[:8]
        transaction.set(self._history_ref(user_id).document(snapshot_id), {
            'total_value': cash + positions_value,
            'cash_balance': cash,
            'positions_value': positions_value,
            'timestamp': now,
            'date': now.strftime('%Y-%m-%d'),
        })

    # ------------------------------------------------------------------ #
    # Pending limit order processing                                       #
    # ------------------------------------------------------------------ #

    def _pending_orders(self, user_id: str) -> List:
        """All pending order snapshots, oldest first."""
        docs = (
            self._orders_ref(user_id)
            .where(filter=firestore.FieldFilter('status', '==', 'pending'))
            .stream()
        )
        return sorted(docs, key=lambda d: d.to_dict().get('created_at'))

    def get_pending_symbols(self, user_id: str) -> List[str]:
        """Symbols that have a pending order, so the caller can price them."""
        try:
            return sorted({d.to_dict().get('symbol') for d in self._pending_orders(user_id)})
        except Exception as e:
            logger.error("Error getting pending symbols for %s: %s", user_id, e)
            return []

    def process_pending_orders(self, user_id: str, price_map: Dict[str, float]):
        """
        Check pending limit orders against current prices and fill any that qualify.
        Called automatically when the portfolio endpoint is hit.

        A resting order fills at its limit price, as it would have when the market
        first crossed it; prices are only sampled when this runs.
        """
        try:
            filled_count = 0

            for doc in self._pending_orders(user_id):
                order = doc.to_dict()
                current_price = parse_positive_number(price_map.get(order.get('symbol')), MAX_PRICE)

                if current_price is None:
                    continue
                if not self._limit_reached(order, current_price):
                    continue

                try:
                    if self._fill_pending_order(user_id, doc.id):
                        filled_count += 1
                except Exception as e:
                    logger.error("Error filling pending order %s for %s: %s", doc.id, user_id, e)

            if filled_count:
                logger.info("Filled %d pending limit orders for user %s", filled_count, user_id)

        except Exception as e:
            logger.error("Error processing pending orders for %s: %s", user_id, e)

    def _limit_reached(self, order: Dict, current_price: float) -> bool:
        limit_price = parse_positive_number(order.get('limit_price'), MAX_PRICE)
        if limit_price is None:
            return False
        if order.get('side') == 'buy':
            return current_price <= limit_price
        if order.get('side') == 'sell':
            return current_price >= limit_price
        return False

    def _fill_pending_order(self, user_id: str, order_id: str) -> bool:
        """Fill one order if it is still pending. Cancels it if it can no longer be filled."""
        order_ref = self._orders_ref(user_id).document(order_id)

        def fill(transaction):
            doc = order_ref.get(transaction=transaction)
            if not doc.exists:
                return False
            order = doc.to_dict()
            if order.get('status') != 'pending':
                return False
            portfolio, positions = self._read_account(transaction, user_id)
            now = _now()

            symbol = order.get('symbol')
            side = order.get('side')
            limit_price = order.get('limit_price')
            quantity = parse_positive_number(order.get('quantity'), MAX_QUANTITY)
            if quantity is None:
                validation = {'valid': False, 'message': 'Invalid quantity'}
            else:
                validation = self._validate_order(
                    symbol, side, quantity, limit_price,
                    portfolio.get('cash_balance', 0), positions.get(symbol),
                )
            if not validation['valid']:
                transaction.update(order_ref, {'status': 'cancelled', 'cancel_reason': validation['message']})
                return False

            transaction.update(order_ref, {
                'status': 'filled',
                'fill_price': limit_price,
                'total_value': quantity * limit_price,
                'filled_at': now,
            })
            self._apply_fill(
                transaction, user_id, portfolio, positions, order_id,
                symbol, order.get('company_name', symbol), side, quantity, limit_price, now,
            )
            return True

        return self._run_transaction(fill)

    def cancel_order(self, user_id: str, order_id: str) -> Dict[str, Any]:
        """Cancel a pending order."""
        try:
            doc_ref = self._orders_ref(user_id).document(order_id)

            def cancel(transaction):
                doc = doc_ref.get(transaction=transaction)
                if not doc.exists:
                    return {'success': False, 'message': 'Order not found'}
                order = doc.to_dict()
                if order.get('status') != 'pending':
                    return {'success': False, 'message': f'Cannot cancel order with status "{order.get("status")}"'}
                transaction.update(doc_ref, {'status': 'cancelled', 'cancelled_at': _now()})
                return {'success': True, 'message': 'Order cancelled'}

            return self._run_transaction(cancel)
        except Exception as e:
            logger.error("Error cancelling order %s: %s", order_id, e)
            return {'success': False, 'message': 'Failed to cancel order'}

    # ------------------------------------------------------------------ #
    # Reads                                                                #
    # ------------------------------------------------------------------ #

    def _newest(self, query, field: str, limit: int) -> List[Dict]:
        """The newest `limit` documents by `field`, newest first."""
        docs = query.order_by(field, direction=firestore.Query.DESCENDING).limit(limit).stream()
        results = []
        for doc in docs:
            data = doc.to_dict()
            data['id'] = doc.id
            results.append(self._serialize(data))
        return results

    def get_orders(self, user_id: str, limit: int = 50, status: str = None) -> List[Dict]:
        """Return order history, most recent first."""
        try:
            query = self._orders_ref(user_id)
            if not status:
                return self._newest(query, 'created_at', limit)

            # where() on one field plus order_by() on another needs a composite
            # index, so filter in Firestore and order here.
            orders = []
            for doc in query.where(filter=firestore.FieldFilter('status', '==', status)).stream():
                data = doc.to_dict()
                data['id'] = doc.id
                orders.append(self._serialize(data))
            orders.sort(key=lambda x: x.get('created_at', ''), reverse=True)
            return orders[:limit]
        except Exception as e:
            logger.error("Error getting orders for %s: %s", user_id, e)
            return []

    def get_trades(self, user_id: str, limit: int = 50) -> List[Dict]:
        """Return trade history, most recent first."""
        try:
            return self._newest(self._trades_ref(user_id), 'timestamp', limit)
        except Exception as e:
            logger.error("Error getting trades for %s: %s", user_id, e)
            return []

    def get_portfolio_history(self, user_id: str, limit: int = 100) -> List[Dict]:
        """Return portfolio value snapshots for the history chart."""
        try:
            # newest snapshots, returned oldest first for the chart
            return self._newest(self._history_ref(user_id), 'timestamp', limit)[::-1]
        except Exception as e:
            logger.error("Error getting portfolio history for %s: %s", user_id, e)
            return []

    def get_analytics(self, user_id: str) -> Dict[str, Any]:
        """Compute performance analytics from trade history."""
        try:
            trades = self.get_trades(user_id, limit=500)
            sells = [t for t in trades if t.get('side') == 'sell']

            if not sells:
                return {
                    'total_trades': len(trades),
                    'total_sells': 0,
                    'win_rate': 0,
                    'realized_pnl': 0,
                    'avg_win': 0,
                    'avg_loss': 0,
                    'best_trade': None,
                    'worst_trade': None,
                }

            realized_pnl = sum(t.get('realized_pnl', 0) for t in sells)
            wins = [t for t in sells if t.get('realized_pnl', 0) > 0]
            losses = [t for t in sells if t.get('realized_pnl', 0) < 0]

            avg_win = sum(t['realized_pnl'] for t in wins) / len(wins) if wins else 0
            avg_loss = sum(t['realized_pnl'] for t in losses) / len(losses) if losses else 0

            best = max(sells, key=lambda t: t.get('realized_pnl', 0)) if sells else None
            worst = min(sells, key=lambda t: t.get('realized_pnl', 0)) if sells else None

            return {
                'total_trades': len(trades),
                'total_sells': len(sells),
                'win_rate': len(wins) / len(sells) * 100 if sells else 0,
                'realized_pnl': realized_pnl,
                'avg_win': avg_win,
                'avg_loss': avg_loss,
                'best_trade': best,
                'worst_trade': worst,
            }
        except Exception as e:
            logger.error("Error computing analytics for %s: %s", user_id, e)
            return {}

    # ------------------------------------------------------------------ #
    # Reset                                                                #
    # ------------------------------------------------------------------ #

    def reset_portfolio(self, user_id: str) -> Dict[str, Any]:
        """Wipe all paper trading data and restart with $100k."""
        try:
            def restart(transaction):
                # Everything that could still move money goes atomically with the
                # new balance. Reading the portfolio conflicts with in-flight orders.
                self._portfolio_ref(user_id).get(transaction=transaction)
                positions = list(self._positions_ref(user_id).stream(transaction=transaction))
                pending = list(
                    self._orders_ref(user_id)
                    .where(filter=firestore.FieldFilter('status', '==', 'pending'))
                    .stream(transaction=transaction)
                )
                now = _now()
                for doc in positions + pending:
                    transaction.delete(doc.reference)
                transaction.set(self._portfolio_ref(user_id), _new_portfolio(now))
                # Save opening snapshot
                transaction.set(self._history_ref(user_id).document('start'), {
                    'total_value': STARTING_BALANCE,
                    'cash_balance': STARTING_BALANCE,
                    'positions_value': 0.0,
                    'timestamp': now,
                    'date': now.strftime('%Y-%m-%d'),
                })
                return now

            reset_at = self._run_transaction(restart)

            # The ledgers can be too large for one transaction. Only delete what
            # predates the reset, so orders placed since then are kept.
            for ref, field in (
                (self._orders_ref(user_id), 'created_at'),
                (self._trades_ref(user_id), 'timestamp'),
                (self._history_ref(user_id), 'timestamp'),
            ):
                for doc in ref.where(filter=firestore.FieldFilter(field, '<', reset_at)).stream():
                    doc.reference.delete()

            logger.info("Reset paper portfolio for user %s", user_id)
            return {'success': True, 'message': f'Portfolio reset to ${STARTING_BALANCE:,.2f}'}
        except Exception as e:
            logger.error("Error resetting portfolio for %s: %s", user_id, e)
            return {'success': False, 'message': 'Failed to reset portfolio'}


# Singleton
_paper_trading_service: Optional[PaperTradingService] = None


def get_paper_trading_service(db_client=None) -> PaperTradingService:
    global _paper_trading_service
    if _paper_trading_service is None:
        _paper_trading_service = PaperTradingService(db_client)
    return _paper_trading_service
