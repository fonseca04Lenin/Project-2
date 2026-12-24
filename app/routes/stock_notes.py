import logging
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify

from app.services.services import authenticate_request
from app.services.firebase_service import get_firestore_client
from app.utils.validation import ValidationError, clean_text, normalize_symbol, MAX_STOCK_NOTE_LENGTH

logger = logging.getLogger(__name__)

stock_notes_bp = Blueprint('stock_notes', __name__, url_prefix='/api/stock-notes')


@stock_notes_bp.route('/<symbol>', methods=['GET'])
def get_note(symbol):
    """Get the user's note for a specific stock"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return jsonify({'error': 'Invalid stock symbol format'}), 400
    db = get_firestore_client()
    if not db:
        return jsonify({'error': 'Database unavailable'}), 503

    doc = db.collection('stock_notes').document(user.id).collection('notes').document(symbol).get()
    if doc.exists:
        data = doc.to_dict()
        return jsonify({'symbol': symbol, 'note': data.get('note', ''), 'updated_at': data.get('updated_at', '')})

    return jsonify({'symbol': symbol, 'note': '', 'updated_at': ''})


@stock_notes_bp.route('/<symbol>', methods=['PUT'])
def upsert_note(symbol):
    """Create or update the user's note for a specific stock"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return jsonify({'error': 'Invalid stock symbol format'}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or 'note' not in data:
        return jsonify({'error': 'note field is required'}), 400

    try:
        note = clean_text(data['note'], 'Note', MAX_STOCK_NOTE_LENGTH)
    except ValidationError as e:
        return jsonify({'error': str(e)}), 400

    db = get_firestore_client()
    if not db:
        return jsonify({'error': 'Database unavailable'}), 503

    now = datetime.now(timezone.utc).isoformat()
    db.collection('stock_notes').document(user.id).collection('notes').document(symbol).set({
        'note': note,
        'symbol': symbol,
        'updated_at': now,
    })

    return jsonify({'symbol': symbol, 'note': note, 'updated_at': now})


@stock_notes_bp.route('/<symbol>', methods=['DELETE'])
def delete_note(symbol):
    """Delete the user's note for a specific stock"""
    user = authenticate_request()
    if not user:
        return jsonify({'error': 'Authentication required'}), 401

    symbol = normalize_symbol(symbol)
    if not symbol:
        return jsonify({'error': 'Invalid stock symbol format'}), 400
    db = get_firestore_client()
    if not db:
        return jsonify({'error': 'Database unavailable'}), 503

    db.collection('stock_notes').document(user.id).collection('notes').document(symbol).delete()
    return jsonify({'message': 'Note deleted'})
