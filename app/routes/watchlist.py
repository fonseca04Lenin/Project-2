import logging
from datetime import datetime

from flask import Blueprint, request, jsonify, Response

from app.utils.timeouts import run_with_timeout, LookupTimeout
from app.utils.validation import (
    ValidationError, normalize_symbol, validate_watchlist_fields,
    MAX_BATCH_UPDATES, WATCHLIST_EDITABLE_FIELDS,
)

from app.services.services import (
    authenticate_request, ensure_watchlist_service, rate_limiter,
    get_stock_alpaca_only,
    yahoo_finance_api, company_info_service,
)
from app.services.stock import to_alpaca_symbol

logger = logging.getLogger(__name__)

watchlist_bp = Blueprint('watchlist', __name__, url_prefix='/api/watchlist')


def _bad_request(message):
    return jsonify({'error': message}), 400


def _unavailable():
    logger.exception("Watchlist service unavailable")
    return jsonify({'error': 'Watchlist service unavailable'}), 503


@watchlist_bp.route('', methods=['GET', 'OPTIONS'])
def get_watchlist_route():
    """Lightweight watchlist endpoint with current prices"""
    if request.method == 'OPTIONS':
        response = jsonify()
        origin = request.headers.get('Origin', '')
        if origin:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Access-Control-Allow-Credentials'] = 'true'
            response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
            response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With, Accept, Origin, X-User-ID, Cache-Control, X-Request-Source'
            response.headers['Access-Control-Max-Age'] = '86400'
        return response

    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    if not rate_limiter.is_allowed(user.id):
        logger.warning("Rate limit exceeded for user: %s", user.id)
        return jsonify({'error': 'Rate limit exceeded. Please try again later.'}), 429

    try:
        try:
            service = ensure_watchlist_service()
        except Exception:
            logger.exception("Failed to initialize watchlist service")
            return jsonify({'error': 'Service unavailable'}), 503

        try:
            watchlist = service.get_watchlist(user.id, limit=100)
        except Exception:
            logger.exception("Firestore query error fetching watchlist for %s", user.id)
            watchlist = []

        cleaned = []
        for item in watchlist:
            try:
                cleaned_item = {}
                for key, value in item.items():
                    if isinstance(value, datetime):
                        cleaned_item[key] = value.isoformat()
                    elif hasattr(value, 'timestamp'):
                        cleaned_item[key] = value.timestamp()
                    elif hasattr(value, '__dict__'):
                        continue
                    else:
                        cleaned_item[key] = value
                cleaned.append(cleaned_item)
            except Exception:
                logger.exception("Skipping malformed watchlist item")

        try:
            return jsonify(cleaned)
        except Exception:
            logger.exception("Error serializing watchlist to JSON")
            return Response('[]', mimetype='application/json', status=500)

    except Exception:
        logger.exception("Unhandled error in get_watchlist_route")
        return jsonify({'error': 'Internal server error', 'items': []}), 500


@watchlist_bp.route('', methods=['POST'])
def add_to_watchlist():
    """Lightweight watchlist POST endpoint with direct Firestore operations"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    if not rate_limiter.is_allowed(user.id):
        logger.warning("Rate limit exceeded for user: %s", user.id)
        return jsonify({'error': 'Rate limit exceeded. Please try again later.'}), 429

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data.get('symbol'):
        return _bad_request('Please provide a stock symbol')

    symbol = normalize_symbol(data['symbol'])
    if not symbol:
        return _bad_request('Invalid stock symbol format')

    symbol = to_alpaca_symbol(symbol)

    fields = {k: data[k] for k in WATCHLIST_EDITABLE_FIELDS if data.get(k) not in (None, '')}
    try:
        fields = validate_watchlist_fields(fields) if fields else {}
    except ValidationError as e:
        return _bad_request(str(e))
    company_name = fields.pop('company_name', None)

    try:
        logger.info("POST watchlist request - User: %s, Symbol: %s, Company: %s", user.id, symbol, company_name)

        current_price = None
        try:
            logger.debug("[WATCHLIST] Using Alpaca-only for adding stock to watchlist: %s", symbol)
            stock, api_used = get_stock_alpaca_only(symbol)
            if stock and stock.price and stock.price > 0:
                current_price = stock.price
                logger.info("Current price for %s from Alpaca: $%s", symbol, current_price)
            else:
                logger.warning("Could not get current price for %s from Alpaca (no Yahoo fallback)", symbol)
                return jsonify({'error': f'Stock "{symbol}" not available via Alpaca API. Please check the symbol or try again later.'}), 404
        except Exception as price_error:
            logger.error("Error getting current price for %s from Alpaca: %s", symbol, price_error)
            return jsonify({'error': f'Failed to fetch stock data for {symbol}. Please try again later.'}), 500

        if not company_name:
            company_name = _lookup_company_name(symbol, stock.name)

        service = ensure_watchlist_service()

        result = service.add_stock(
            user.id,
            symbol,
            company_name,
            current_price=current_price,
            **fields
        )

        if result['success']:
            logger.info("Successfully added %s to watchlist", symbol)
            return jsonify(result)
        else:
            logger.warning("Failed to add %s: %s", symbol, result['message'])
            return jsonify({'error': result['message']}), 400

    except Exception as e:
        logger.error("Error adding stock to watchlist: %s", e)
        return jsonify({'error': f'Failed to add {symbol} to watchlist'}), 500


def _lookup_company_name(symbol, alpaca_name):
    """Company name for a new watchlist entry. Alpaca's data API often only
    knows the ticker, so ask Yahoo, and keep the ticker if that fails."""
    if alpaca_name and alpaca_name != symbol:
        return alpaca_name[:100]
    try:
        info = run_with_timeout(lambda: yahoo_finance_api.get_info(symbol), 5, f"company name {symbol}") or {}
        name = info.get('longName') or info.get('shortName')
    except Exception as e:
        logger.warning("Company name lookup failed for %s: %s", symbol, type(e).__name__)
        name = None
    return name[:100] if isinstance(name, str) and name.strip() else symbol


@watchlist_bp.route('/<symbol>', methods=['DELETE'])
def remove_from_watchlist(symbol):
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    try:
        service = ensure_watchlist_service()
        symbol = symbol.upper()
        result = service.remove_stock(user.id, symbol)
    except RuntimeError:
        return _unavailable()

    if result['success']:
        return jsonify({'message': result['message']})

    return jsonify({'error': result['message']}), 404


@watchlist_bp.route('/<symbol>', methods=['PUT'])
def update_watchlist_stock(symbol):
    """Update a stock in the watchlist with new details"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return _bad_request('Invalid stock symbol format')

    data = request.get_json(silent=True)
    if isinstance(data, dict):
        data.pop('symbol', None)
    try:
        updates = validate_watchlist_fields(data)
    except ValidationError as e:
        return _bad_request(str(e))

    try:
        service = ensure_watchlist_service()
        result = service.update_stock(user.id, symbol, **updates)
    except RuntimeError:
        return _unavailable()

    if result['success']:
        return jsonify({
            'message': result['message'],
            'item': result.get('item')
        })

    return jsonify({'error': result['message']}), 400


@watchlist_bp.route('/<symbol>/notes', methods=['PUT'])
def update_watchlist_notes(symbol):
    """Update notes for a specific stock in the watchlist"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return _bad_request('Invalid stock symbol format')
    data = request.get_json(silent=True)

    if not isinstance(data, dict) or 'notes' not in data:
        return jsonify({'error': 'Notes field is required'}), 400

    try:
        notes = validate_watchlist_fields({'notes': data['notes']})['notes']
    except ValidationError as e:
        return _bad_request(str(e))

    try:
        service = ensure_watchlist_service()
        result = service.update_stock(user.id, symbol, notes=notes)
    except RuntimeError:
        return _unavailable()

    if result['success']:
        return jsonify({
            'message': result['message'],
            'notes': notes
        })

    return jsonify({'error': result['message']}), 400


@watchlist_bp.route('/categories', methods=['GET'])
def get_watchlist_categories():
    """Get all categories used by the user"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    try:
        service = ensure_watchlist_service()
        categories = service.get_categories(user.id)
    except RuntimeError:
        return _unavailable()
    return jsonify({'categories': categories})


@watchlist_bp.route('/stats', methods=['GET'])
def get_watchlist_stats():
    """Get statistics about user's watchlist"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    try:
        service = ensure_watchlist_service()
        stats = service.get_watchlist_stats(user.id)
    except RuntimeError:
        return _unavailable()
    return jsonify(stats)


@watchlist_bp.route('/clear', methods=['DELETE'])
def clear_watchlist():
    """Clear all stocks from user's watchlist"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    try:
        service = ensure_watchlist_service()
        result = service.clear_watchlist(user.id)
    except RuntimeError:
        return _unavailable()

    if result['success']:
        return jsonify({'message': result['message']})

    return jsonify({'error': result['message']}), 500


@watchlist_bp.route('/batch', methods=['PUT'])
def batch_update_watchlist():
    """Batch update multiple stocks in watchlist"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('updates'), dict) or not data['updates']:
        return jsonify({'error': 'Updates data required'}), 400
    if len(data['updates']) > MAX_BATCH_UPDATES:
        return _bad_request(f'Too many updates (max {MAX_BATCH_UPDATES})')

    updates = {}
    try:
        for raw_symbol, fields in data['updates'].items():
            symbol = normalize_symbol(raw_symbol)
            if not symbol:
                raise ValidationError('Invalid stock symbol format')
            updates[symbol] = validate_watchlist_fields(fields)
    except ValidationError as e:
        return _bad_request(str(e))

    try:
        service = ensure_watchlist_service()
        result = service.batch_update(user.id, updates)
    except RuntimeError:
        return _unavailable()

    if result['success']:
        return jsonify({'message': result['message']})

    return jsonify({'error': result['message']}), 500


@watchlist_bp.route('/<symbol>/details')
def get_watchlist_stock_details(symbol):
    """Get detailed information for a stock in user's watchlist including watchlist-specific data"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return _bad_request('Invalid stock symbol format')

    try:
        logger.info("Getting watchlist details for symbol: %s, user: %s", symbol, user.id)

        try:
            service = ensure_watchlist_service()
            watchlist_item = service.get_stock(user.id, symbol)
        except RuntimeError:
            return _unavailable()
        if not watchlist_item:
            logger.warning("Stock %s not found in watchlist for user %s", symbol, user.id)
            return jsonify({'error': f'Stock "{symbol}" not found in watchlist'}), 404

        logger.info("Found watchlist item for %s", symbol)

        logger.debug("[WATCHLIST] Using Alpaca-only for watchlist details: %s", symbol)
        try:
            stock, api_used = run_with_timeout(lambda: get_stock_alpaca_only(symbol), 8, f"watchlist details {symbol}")
        except LookupTimeout:
            return jsonify({'error': f'Price data for "{symbol}" is taking too long. Please try again.'}), 504
        if not stock:
            return jsonify({'error': f'Stock "{symbol}" not available via Alpaca API. Please check the symbol or try again later.'}), 404

        info = yahoo_finance_api.get_info(symbol)
        company_info = company_info_service.get_comprehensive_info(symbol, yahoo_info=info)

        if not stock.name or 'not found' in stock.name.lower():
            return jsonify({'error': f'Stock "{symbol}" not found'}), 404

        percentage_change = None
        price_change = None
        original_price = watchlist_item.get('original_price')
        current_price = stock.price

        if not original_price and current_price:
            logger.info("Setting current price as original price for legacy stock %s", symbol)
            try:
                service = ensure_watchlist_service()
                service.update_stock(user.id, symbol, original_price=current_price)
                original_price = current_price
            except RuntimeError:
                logger.warning("Could not update original price - service unavailable")

        if original_price and current_price and original_price > 0:
            price_change = current_price - original_price
            percentage_change = (price_change / original_price) * 100

        added_at = watchlist_item.get('added_at')
        if isinstance(added_at, datetime):
            date_added_str = added_at.strftime('%B %d, %Y')
        else:
            date_added_str = 'Unknown'

        return jsonify({
            'symbol': stock.symbol,
            'name': stock.name,
            'ceo': company_info.get('ceo', '-'),
            'description': company_info.get('description', '-'),
            'price': stock.price,
            'marketCap': company_info.get('marketCap', '-'),
            'peRatio': company_info.get('peRatio', '-'),
            'dividendYield': company_info.get('dividendYield', '-'),
            'website': company_info.get('website', '-'),
            'headquarters': company_info.get('headquarters', '-'),
            'high52Week': info.get('fiftyTwoWeekHigh') if info else None,
            'low52Week': info.get('fiftyTwoWeekLow') if info else None,
            'volume': info.get('volume') or info.get('regularMarketVolume') if info else None,
            'sector': info.get('sector', '-') if info else '-',
            'industry': info.get('industry', '-') if info else '-',
            # Watchlist-specific data
            'date_added': date_added_str,
            'original_price': original_price,
            'price_change': price_change,
            'percentage_change': percentage_change,
            'category': watchlist_item.get('category', 'General'),
            'notes': watchlist_item.get('notes', ''),
            'priority': watchlist_item.get('priority', 'medium'),
            'target_price': watchlist_item.get('target_price'),
            'stop_loss': watchlist_item.get('stop_loss')
        })

    except Exception as e:
        logger.error("Error getting watchlist stock details for %s: %s", symbol, e)
        return jsonify({'error': f'Failed to get stock details for {symbol}'}), 500
