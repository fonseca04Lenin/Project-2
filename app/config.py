import os
import secrets
import logging
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def _secret_key() -> str:
    """Returns SECRET_KEY or generates a secure one-time key with a loud warning."""
    val = os.environ.get('SECRET_KEY')
    if val:
        return val
    generated = secrets.token_hex(32)
    logger.critical(
        "SECRET_KEY is not set! Using a randomly generated key — "
        "all sessions will be invalidated on every restart. "
        "Set SECRET_KEY in your environment immediately."
    )
    return generated


def _is_production() -> bool:
    return (os.environ.get('FLASK_ENV') == 'production'
            or os.environ.get('RAILWAY_ENVIRONMENT') is not None)


class Config:
    IS_PRODUCTION = _is_production()

    SECRET_KEY = _secret_key()

    # Firebase
    FIREBASE_CREDENTIALS_PATH = os.environ.get('FIREBASE_CREDENTIALS_PATH', 'firebase-credentials.json')
    FIREBASE_PROJECT_ID = os.environ.get('FIREBASE_PROJECT_ID', '')

    # API keys (validated lazily where used)
    NEWS_API_KEY = os.environ.get('NEWS_API_KEY', '')
    YOUTUBE_API_KEY = os.environ.get('YOUTUBE_API_KEY', '')
    XAI_API_KEY = os.environ.get('XAI_API_KEY', '')

    # App
    DEBUG = os.environ.get('DEBUG', 'False').lower() == 'true'
    PORT = int(os.environ.get('PORT', 5000))
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)

    # Request limits. 1 MB covers the profile picture upload (700k base64 characters).
    MAX_CONTENT_LENGTH = 1024 * 1024

    # Reverse proxies in front of the app (Railway: 1). Used to find the client's IP.
    TRUSTED_PROXY_HOPS = int(os.environ.get('TRUSTED_PROXY_HOPS', 1))

    # Session cookie. The frontend can be on a different site from the API
    # (aistocksage.com calling *.up.railway.app), so production needs SameSite=None,
    # which browsers only accept with Secure. Local http development keeps Lax.
    # Cross-site POSTs are rejected by the Origin check in app/__init__.py.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = IS_PRODUCTION
    SESSION_COOKIE_SAMESITE = 'None' if IS_PRODUCTION else 'Lax'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = IS_PRODUCTION
    REMEMBER_COOKIE_SAMESITE = SESSION_COOKIE_SAMESITE
