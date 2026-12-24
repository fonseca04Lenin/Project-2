"""
Utility functions for input validation and sanitization
"""
import re

def sanitize_input(input_string: str, max_length: int = 100) -> str:
    """
    Sanitize user input to prevent injection attacks and XSS
    
    Args:
        input_string: The input string to sanitize
        max_length: Maximum allowed length
        
    Returns:
        Sanitized string
    """
    if not isinstance(input_string, str):
        return ''
    
    # Remove potentially dangerous characters
    # Allow alphanumeric, spaces, hyphens, underscores, and common punctuation
    sanitized = re.sub(r'[^a-zA-Z0-9\s\-_.,!?@#$%&*()+=:;]', '', input_string)
    
    # Trim and limit length
    sanitized = sanitized.strip()[:max_length]
    
    return sanitized

def sanitize_stock_symbol(symbol: str) -> str:
    """
    Sanitize stock symbol (letters, numbers, dots only)
    
    Args:
        symbol: Stock symbol to sanitize
        
    Returns:
        Sanitized symbol in uppercase
    """
    if not isinstance(symbol, str):
        return ''
    
    # Remove everything except letters, numbers, and dots
    sanitized = re.sub(r'[^A-Za-z0-9.]', '', symbol)
    
    # Uppercase and limit length
    sanitized = sanitized.upper()[:10]
    
    return sanitized

def sanitize_search_query(query: str, max_length: int = 100) -> str:
    """
    Sanitize search query
    
    Args:
        query: Search query to sanitize
        max_length: Maximum allowed length
        
    Returns:
        Sanitized query
    """
    if not isinstance(query, str):
        return ''
    
    # Allow more characters for search queries
    # Alphanumeric, spaces, hyphens, apostrophes, commas, periods
    sanitized = re.sub(r'[^a-zA-Z0-9\s\-\',.]', '', query)
    
    # Trim whitespace and limit length
    sanitized = ' '.join(sanitized.split())
    sanitized = sanitized[:max_length]
    
    return sanitized

def sanitize_email(email: str) -> str:
    """
    Basic email sanitization (for display purposes only, not validation)
    
    Args:
        email: Email address
        
    Returns:
        Sanitized email
    """
    if not isinstance(email, str):
        return ''
    
    # Basic sanitization - remove dangerous characters
    sanitized = re.sub(r'[^a-zA-Z0-9@._-]', '', email)
    
    return sanitized.lower()

def sanitize_username(username: str) -> str:
    """
    Sanitize username
    
    Args:
        username: Username to sanitize
        
    Returns:
        Sanitized username
    """
    if not isinstance(username, str):
        return ''
    
    # Allow letters, numbers, underscores, hyphens
    sanitized = re.sub(r'[^a-zA-Z0-9_-]', '', username)
    
    # Limit length
    sanitized = sanitized[:20]
    
    return sanitized

def validate_stock_symbol(symbol: str) -> bool:
    """
    Validate if a string is a valid stock symbol
    
    Args:
        symbol: Stock symbol to validate
        
    Returns:
        True if valid, False otherwise
    """
    if not isinstance(symbol, str) or not symbol.strip():
        return False
    
    # Check length
    if len(symbol) > 10:
        return False
    
    # Check pattern (letters, numbers, dots only)
    if not re.match(r'^[A-Z0-9.]+$', symbol.upper()):
        return False
    
    return True

def validate_search_length(query: str, min_length: int = 2, max_length: int = 100) -> bool:
    """
    Validate search query length
    
    Args:
        query: Search query
        min_length: Minimum length
        max_length: Maximum length
        
    Returns:
        True if valid, False otherwise
    """
    if not isinstance(query, str):
        return False
    
    query_length = len(query.strip())
    
    return min_length <= query_length <= max_length


# ---------------------------------------------------------------------------
# Strict validators: reject bad input instead of silently rewriting it
# ---------------------------------------------------------------------------

# AAPL, BRK.B, BRK-B, ^GSPC, BTC-USD, RELIANCE.NS, EURUSD=X. Symbols become
# Firestore document IDs and cache keys, so nothing else gets through.
_SYMBOL_RE = re.compile(r'\^?[A-Z0-9]{1,10}([.\-=][A-Z0-9]{1,4})?')
_THREAD_ID_RE = re.compile(r'[A-Za-z0-9_-]{1,64}')

MAX_SYMBOL_LENGTH = 15
MAX_CHAT_MESSAGE_LENGTH = 4000
MAX_THREAD_TITLE_LENGTH = 100
MAX_STOCK_NOTE_LENGTH = 5000
MAX_PRICE = 1e12
MAX_BATCH_UPDATES = 500


class ValidationError(ValueError):
    """Bad client input. The message is safe to return to the client."""


def normalize_symbol(value):
    """Upper-cased symbol, or None if the value is not a valid one."""
    if not isinstance(value, str):
        return None
    symbol = value.strip().lstrip('$').upper()
    if len(symbol) > MAX_SYMBOL_LENGTH or not _SYMBOL_RE.fullmatch(symbol):
        return None
    return symbol


def is_valid_thread_id(value) -> bool:
    return isinstance(value, str) and bool(_THREAD_ID_RE.fullmatch(value))


def clean_text(value, field: str, max_length: int, required: bool = False) -> str:
    """Stripped string, checked for type and length."""
    if not isinstance(value, str):
        raise ValidationError(f'{field} must be text')
    value = value.strip()
    if required and not value:
        raise ValidationError(f'{field} cannot be empty')
    if len(value) > max_length:
        raise ValidationError(f'{field} is too long (max {max_length} characters)')
    return value


def positive_price(value, field: str) -> float:
    """A finite number above zero. Rejects booleans, nan and inf."""
    error = ValidationError(f'{field} must be a positive number')
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise error
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise error
    if not 0 < number <= MAX_PRICE:  # also False for nan
        raise error
    return number


# The only watchlist fields a client may set. symbol, added_at, original_price
# and last_updated belong to the server.
WATCHLIST_EDITABLE_FIELDS = (
    'company_name', 'category', 'notes', 'priority', 'tags',
    'target_price', 'stop_loss', 'alert_enabled',
)


def _watchlist_value(field: str, value):
    if field == 'company_name':
        return clean_text(value, field, 100, required=True)
    if field == 'category':
        return clean_text(value, field, 100) or 'General'
    if field == 'notes':
        return clean_text(value, field, 1000)
    if field == 'priority':
        if value not in ('low', 'medium', 'high'):
            raise ValidationError('priority must be low, medium or high')
        return value
    if field == 'tags':
        if not isinstance(value, list) or len(value) > 20:
            raise ValidationError('tags must be a list of at most 20 items')
        return [clean_text(tag, 'tag', 30, required=True) for tag in value]
    if field in ('target_price', 'stop_loss'):
        return None if value is None else positive_price(value, field)
    if not isinstance(value, bool):  # alert_enabled
        raise ValidationError(f'{field} must be true or false')
    return value


def validate_watchlist_fields(fields) -> dict:
    """Checks a client's watchlist edit and returns the cleaned values."""
    if not isinstance(fields, dict) or not fields:
        raise ValidationError('No fields to update')
    if any(field not in WATCHLIST_EDITABLE_FIELDS for field in fields):
        raise ValidationError('Only these fields can be changed: ' + ', '.join(WATCHLIST_EDITABLE_FIELDS))
    return {field: _watchlist_value(field, value) for field, value in fields.items()}
