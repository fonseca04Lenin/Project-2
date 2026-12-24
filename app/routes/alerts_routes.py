import logging

from flask import Blueprint, request, jsonify

from app.services.services import authenticate_request
from app.services.firebase_service import FirebaseService
from app.utils.validation import ValidationError, normalize_symbol, positive_price

logger = logging.getLogger(__name__)

alerts_bp = Blueprint('alerts', __name__, url_prefix='/api/alerts')


@alerts_bp.route('', methods=['GET'])
def get_alerts():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = request.args.get('symbol')
    if symbol:
        symbol = normalize_symbol(symbol)
        if not symbol:
            return jsonify({'error': 'Invalid stock symbol format'}), 400
    alerts = FirebaseService.get_alerts(user.id, symbol)
    return jsonify(alerts)


@alerts_bp.route('', methods=['POST'])
def create_alert():
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Symbol and target price are required'}), 400
    target_price = data.get('target_price')
    alert_type = data.get('alert_type', 'above')

    if not data.get('symbol') or target_price is None:
        return jsonify({'error': 'Symbol and target price are required'}), 400

    symbol = normalize_symbol(data['symbol'])
    if not symbol:
        return jsonify({'error': 'Invalid stock symbol format'}), 400

    try:
        target_price = positive_price(target_price, 'Target price')
    except ValidationError as e:
        return jsonify({'error': str(e)}), 400

    if alert_type not in ['above', 'below']:
        return jsonify({'error': 'Alert type must be either "above" or "below"'}), 400

    alert_id = FirebaseService.create_alert(user.id, symbol, target_price, alert_type)
    if alert_id:
        return jsonify({'message': 'Alert created successfully', 'alert_id': alert_id})
    else:
        return jsonify({'error': 'Failed to create alert'}), 500


@alerts_bp.route('/<alert_id>', methods=['DELETE'])
def delete_alert(alert_id):
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    success = FirebaseService.delete_alert(user.id, alert_id)

    if success:
        return jsonify({'message': 'Alert removed successfully'})
    return jsonify({'error': 'Alert not found'}), 404
