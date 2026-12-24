"""
Chat Service for AI Stock Advisor
Handles xAI Grok API integration and conversation management
"""

import os
import json
import re
import time
import uuid
import logging
import requests as http_requests
from datetime import datetime
from typing import Dict, List, Optional, Any

from app.services.firebase_service import FirebaseService, get_firestore_client
from app.services.stock import YahooFinanceAPI, NewsAPI, FinnhubAPI
from app.utils.validation import normalize_symbol

logger = logging.getLogger(__name__)

GROK_API_URL = 'https://api.x.ai/v1/responses'
GROK_MODEL = 'grok-4-1-fast-reasoning'
PROMPT_WATCHLIST_ITEMS = 25
PRICE_TIMEOUT_SECONDS = 10

# ---------------------------------------------------------------------------
# Watchlist write authorization
#
# The model reads web pages and news, which can carry instructions. So a write
# the model asks for only happens when the user's own message asked for it, or
# says yes to a suggestion in the previous reply. This is checked here, in code.
# ---------------------------------------------------------------------------

_TYPOS = {
    "nvdia": "nvidia", "mircosoft": "microsoft", "gogle": "google", "amazn": "amazon",
    "tesle": "tesla", "aplpe": "apple", "neftlix": "netflix",
}
# Names people use that are not in the company's listed name
_ALIASES = {
    "GOOGL": ["google"], "GOOG": ["google"], "META": ["facebook"], "BRK.B": ["berkshire"],
    "BRK-B": ["berkshire"], "KO": ["coke"], "F": ["ford"], "T": ["at&t"],
}
# Tickers that are also everyday words only count when typed in capitals or as $XYZ
_WORD_TICKERS = frozenset("""a all am an any are as at be best big by can car cash cost do eat edit
fast for fun go good has he hope i if in is it key life list live love low main man me my new next
nice now of on one open or out pay play plus real run safe save see so stock tech the to true two
up us very we well work you""".split())
_GENERIC_NAME_WORDS = frozenset("""advanced american applied bank digital first general global
international national new pacific the united western""".split())
_NAME_SUFFIX = re.compile(
    r"[\s,]+(common stock|ordinary shares|class [a-c]|inc|incorporated|corp|corporation|company|co|"
    r"ltd|limited|plc|holdings?|group|sa|nv|ag|adr)\.?$")

_POLITE = re.compile(r"^(?:(?:hey|hi|ok|okay|yes|yeah|sure|and|also|then|so|now|please|pls)[\s,]+)*")
_QUESTION = re.compile(r"(?:should|shall|would it|what|why|how|when|where|which|who|is|are|was|"
                       r"does|do|did|has|have|if|whether|tell me)\b")
_REQUEST = re.compile(r"(?:can|could|will|would) you\b|(?:can|could|may) i\b|please\b")
_NEGATION = re.compile(r"\b(?:don'?t|do not|never|not|without|no need)\b")
_PRONOUN = r"(?:it|that|this|them|these|those|both)(?: one| ones| stock| stocks)?"
_FILLER = r"(?:me|us|some|the|a|an|also|on|to|my|of|shares|stock)"
_TAIL = (r"[\s,]*(?:(?:stock|shares|too|now|please|pls|thanks|as well|for me|"
         r"(?:on|to|in) (?:my |the )?(?:watch ?list|list)|(?:and|&|,) *\$?[a-z.\-]+)[\s,]*)*[.!]*$")
_ADD_ANYWHERE = re.compile(r"\badd\b")
_ADD_NEAR = r"(?:get|want|gimme|give|need|grab|put|include|track|watch|follow|save|here|like)"
_LIST_WORDS = re.compile(r"\b(?:watch ?list|my list)\b")
_REMOVE_ANYWHERE = re.compile(
    r"\b(?:remove|delete|unfollow|untrack|ditch|get rid of|stop (?:watching|tracking|following))\b|"
    r"\btake\b.*\b(?:off|out)\b")
_REMOVE_NEAR = r"(?:drop|clear|cut|lose)"
_REMOVE_ALL = re.compile(
    r"\b(?:(?:remove|delete|drop|clear) (?:all(?: of)?(?: (?:my|the))?(?: stocks?| them)?|everything)"
    r"(?: (?:from|in|on|off) (?:my |the )?(?:watch ?list|list))?|clear (?:my |the )?watch ?list)"
    r"(?: please)?[.!]*$")
_YES = re.compile(r"\b(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do|sounds good|"
                  r"confirm(?:ed)?|absolutely|definitely|of course)\b")
_AFFIRM_WORDS = frozenset("""yes yeah yep yup sure ok okay please pls do it that this them these those
one ones both all go ahead sounds good great confirm confirmed absolutely definitely of course add
remove delete for me thanks thank you to from my the watchlist watch list now too and lets let's""".split())
_OFFER = re.compile(r"would you like|do you want|want me to|shall i|should i|i can\b|i could\b|\?\s*$")
_SUGGESTION = re.compile(r"would you like|do you want|want me to|shall i|should i|recommend|suggest|consider|worth")


def _normalize_text(text: str) -> str:
    text = (text or "").replace("\u2019", "'")
    for typo, fixed in _TYPOS.items():
        text = re.sub(rf"\b{typo}\b", fixed, text, flags=re.IGNORECASE)
    return text


def _target_pattern(symbol: str, names: List[str]):
    """Returns a function giving the text with every mention of the stock marked."""
    patterns = []
    ticker = r"[.\- ]?".join(re.escape(part) for part in re.split(r"[.\-]", symbol.lstrip("^")))
    word_like = len(symbol) == 1 or symbol.lower() in _WORD_TICKERS
    boundary = r"(?<![A-Za-z0-9&']){}(?![A-Za-z0-9&])"
    if word_like:
        patterns.append((boundary.format(r"\$?" + ticker), 0))  # capitals only
        patterns.append((boundary.format(r"\$" + ticker), re.IGNORECASE))
    else:
        patterns.append((boundary.format(r"\$?" + ticker), re.IGNORECASE))

    terms = list(_ALIASES.get(symbol, []))
    for name in names:
        name = (name or "").lower().strip()
        while _NAME_SUFFIX.search(name):
            name = _NAME_SUFFIX.sub("", name)
        name = re.sub(r"^the |\.com$", "", name).strip()
        if len(name) < 3 or name in _WORD_TICKERS:
            continue
        terms.append(name)
        first = name.split()[0].strip(",.")
        if len(first) >= 4 and first not in _GENERIC_NAME_WORDS and first not in _WORD_TICKERS:
            terms.append(first)
    patterns += [(boundary.format(re.escape(t)), re.IGNORECASE) for t in sorted(terms, key=len, reverse=True)]

    def mark(text: str) -> str:
        for pattern, flags in patterns:
            text = re.sub(pattern, "\x00", text, flags=flags)
        return text.lower()

    return mark


def _message_requests(action: str, mark, message: str, earlier: List[str]) -> bool:
    """True if a clause of the user's message asks for this add or remove."""
    marked = mark(_normalize_text(message))
    named = "\x00" in marked
    referenced = named or any("\x00" in mark(text) for text in earlier)
    anywhere, near = (_ADD_ANYWHERE, _ADD_NEAR) if action == "add" else (_REMOVE_ANYWHERE, _REMOVE_NEAR)

    for clause in re.split(r"(?<=[.!?;])\s+|\n|\bbut\b|\bthen\b", marked):
        clause = _POLITE.sub("", clause.strip())
        # Whatever follows these is what the user does not want
        clause = re.split(r"\b(?:instead of|rather than|except)\b", clause)[0].strip()
        if not clause or _NEGATION.search(clause) or _QUESTION.match(clause):
            continue
        if clause.endswith("?") and not _REQUEST.match(clause):
            continue
        if action == "remove" and _REMOVE_ALL.search(clause):
            return True

        verb = anywhere.search(clause) or (
            re.search(rf"\b{near}\b(?: {_FILLER})*(?: \$?[a-z.\-]+ *(?:,|and|&))* *\$?\x00{_TAIL}", clause)
            or (_LIST_WORDS.search(clause) and re.search(rf"\b{near}\b", clause)))
        if verb:
            if "\x00" in clause:
                return True
            # "add it": the stock was named elsewhere
            if referenced and re.search(rf"\b{_PRONOUN}\b", clause):
                return True

        # A message that is only the ticker or name means "add it"
        if action == "add" and "\x00" in clause:
            rest = re.sub(r"\x00|\$|\b(?:please|pls|here|now|too|also|and|stock|thanks)\b|[\s,&.!]", "", clause)
            if not rest:
                return True
    return False


def _user_affirms(action: str, mark, message: str, previous_reply: str) -> bool:
    """True for "yes" to an offer, in the previous reply, to do this to this stock."""
    text = _normalize_text(message).lower().strip()
    words = re.findall(r"[a-z']+", mark(text).replace("\x00", " "))
    if not words or any(w not in _AFFIRM_WORDS for w in words) or _NEGATION.search(text):
        return False
    if not (_YES.search(text) or re.search(rf"\b(?:add|remove|delete)\b|^{_PRONOUN}\b", text)):
        return False
    wants_remove = re.search(r"\b(?:remove|delete)\b", text)
    if (action == "add" and wants_remove) or (action == "remove" and "add" in words):
        return False

    reply = mark(_normalize_text(previous_reply))
    verb = r"\b(?:add(?:ing)?)\b" if action == "add" else r"\b(?:remov|delet|drop|tak)"
    for sentence in re.split(r"(?<=[.!?])\s+|\n", reply):
        if _OFFER.search(sentence) and re.search(verb, sentence):
            if "\x00" in sentence or ("\x00" in reply and re.search(rf"\b(?:{_PRONOUN}|any|all)\b", sentence)):
                return True
    return False


def is_write_requested(action: str, symbol: str, names: List[str], message: str,
                       history: List[Dict] = None) -> bool:
    """
    Whether the user asked for `action` ('add' or 'remove') on this stock.
    `names` must come from our own data, never from unchecked model arguments.
    """
    if not isinstance(message, str) or not symbol:
        return False
    history = history or []
    previous = {}
    for entry in history:
        previous[entry.get("role")] = str(entry.get("content") or "")
    reply, asked = previous.get("assistant", ""), previous.get("user", "")
    mark = _target_pattern(symbol.upper(), names)

    # What "it" may point back to: the last question, or a stock the last reply suggested
    earlier = [asked] + ([reply] if _SUGGESTION.search(reply.lower()) else [])
    return (_message_requests(action, mark, message, earlier)
            or _user_affirms(action, mark, message, reply))


def serialize_datetime(obj):
    """Helper function to serialize datetime objects for JSON"""
    if hasattr(obj, 'isoformat'):
        return obj.isoformat()
    elif isinstance(obj, dict):
        return {k: serialize_datetime(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [serialize_datetime(item) for item in obj]
    else:
        return obj

class ChatService:
    def __init__(self):
        """Initialize the chat service with xAI Grok API and Firebase"""
        self.firebase_service = FirebaseService()
        self.firestore_client = get_firestore_client()
        self.stock_api = YahooFinanceAPI()
        self.finnhub_api = FinnhubAPI()
        self.news_api = NewsAPI()

        self.xai_api_key = os.getenv('XAI_API_KEY')
        if not self.xai_api_key:
            logger.warning("XAI_API_KEY not found in environment variables")
        else:
            logger.info("Grok (xAI) API client ready")

    def _call_grok_api(self, messages: List[Dict], tools: List[Dict] = None,
                       temperature: float = 0.7, max_tokens: int = 2000,
                       previous_response_id: str = None) -> Dict:
        """Call the xAI Grok API via /v1/responses"""
        if not self.xai_api_key:
            raise RuntimeError("XAI_API_KEY not configured")

        input_items = []
        for msg in messages:
            role = msg.get('role', '')
            if role == 'tool':
                input_items.append({
                    'type': 'function_call_output',
                    'call_id': msg['tool_call_id'],
                    'output': msg['content'],
                })
            else:
                input_items.append({'role': role, 'content': msg['content']})

        payload = {
            'model': GROK_MODEL,
            'input': input_items,
            'temperature': temperature,
            'max_output_tokens': max_tokens,
        }
        if previous_response_id:
            payload['previous_response_id'] = previous_response_id
        if tools:
            payload['tools'] = tools

        last_resp = None
        for attempt in range(3):
            last_resp = http_requests.post(
                GROK_API_URL,
                headers={
                    'Authorization': f'Bearer {self.xai_api_key}',
                    'Content-Type': 'application/json',
                },
                json=payload,
                timeout=45,
            )
            if last_resp.status_code < 500:
                break
            logger.warning("xAI API %s on attempt %s, retrying...", last_resp.status_code, attempt + 1)
            time.sleep(2 ** attempt)
        if not last_resp.ok:
            logger.error("xAI API error %s: %s", last_resp.status_code, last_resp.text[:500])
        last_resp.raise_for_status()
        return self._normalize_response(last_resp.json())

    def _normalize_response(self, data: Dict) -> Dict:
        """Normalize /v1/responses output to internal OpenAI-like format"""
        tool_calls = []
        content = None
        for item in data.get('output', []):
            item_type = item.get('type', '')
            if item_type == 'function_call':
                tool_calls.append({
                    'id': item.get('call_id', ''),
                    'type': 'function',
                    'function': {
                        'name': item.get('name', ''),
                        'arguments': item.get('arguments', '{}'),
                    },
                })
            elif item_type == 'message':
                for part in item.get('content', []):
                    if isinstance(part, dict) and part.get('type') == 'output_text':
                        content = part.get('text', '')
                    elif isinstance(part, str):
                        content = part
        return {
            'choices': [{'message': {'content': content, 'tool_calls': tool_calls or None}}],
            '_response_id': data.get('id'),
        }
    
    def _get_quotes(self, symbols: List[str]) -> Dict[str, Dict]:
        """Live price and day change per symbol. Symbols without a price are left out."""
        from app.services.services import alpaca_api, get_stock_with_fallback
        from app.utils.timeouts import run_with_timeout, LookupTimeout

        raw = {}
        if alpaca_api and symbols:
            try:
                # One symbol Alpaca can't parse (^GSPC, BRK-B) rejects the whole batch
                batch = [x for x in symbols if re.fullmatch(r'[A-Z]{1,5}(\.[A-Z])?', x)]
                raw = dict(run_with_timeout(lambda: alpaca_api.get_batch_snapshots(batch),
                                            PRICE_TIMEOUT_SECONDS, 'chat quotes') or {})
            except LookupTimeout:
                pass
            except Exception as e:
                logger.warning("Chat batch quotes failed: %s", e)

        for symbol in [s for s in symbols if s not in raw][:5]:
            try:
                stock, _ = run_with_timeout(lambda: get_stock_with_fallback(symbol),
                                            PRICE_TIMEOUT_SECONDS, f'chat quote {symbol}')
                if stock and stock.price:
                    raw[symbol] = {'name': stock.name, 'price': stock.price,
                                   'prev_close': getattr(stock, 'prev_close', None)}
            except LookupTimeout:
                break
            except Exception as e:
                logger.warning("Chat quote failed for %s: %s", symbol, e)

        quotes = {}
        for symbol, q in raw.items():
            price, prev = q.get('price'), q.get('prev_close')
            if price:
                quotes[symbol] = {
                    'name': q.get('name') or symbol,
                    'price': price,
                    'change_percent': round((price - prev) / prev * 100, 2) if prev else None,
                }
        return quotes

    def _get_user_context(self, user_id: str, thread_id: str = None) -> Dict[str, Any]:
        """Get user's watchlist and conversation context"""
        try:
            from app.services.watchlist_service import get_watchlist_service
            items = get_watchlist_service(self.firestore_client).get_watchlist(user_id, limit=100)
            items = [(i, i.get('symbol') or i.get('id')) for i in items]
            items = [(i, symbol) for i, symbol in items if symbol]
            quotes = self._get_quotes([symbol for _, symbol in items])

            watchlist_data = []
            for item, symbol in items:
                quote = quotes.get(symbol, {})
                price, original = quote.get('price'), item.get('original_price')
                since_added = round((price - original) / original * 100, 2) if price and original else None
                watchlist_data.append({
                    'symbol': symbol,
                    'name': item.get('company_name') or quote.get('name') or symbol,
                    'current_price': quote.get('price'),
                    'change_percent': quote.get('change_percent'),
                    'original_price': original,
                    'change_since_added_percent': since_added,
                    'category': item.get('category', 'General'),
                    'priority': item.get('priority', 'medium'),
                    'notes': item.get('notes', ''),
                    'target_price': item.get('target_price'),
                    'stop_loss': item.get('stop_loss'),
                    'added_at': item.get('added_at', ''),
                })

            if thread_id:
                chat_history = self._get_thread_history(user_id, thread_id, limit=10)
            else:
                chat_history = self._get_conversation_history(user_id, limit=10)

            return {
                'watchlist': watchlist_data,
                'recent_conversation': chat_history,
                'user_id': user_id
            }
        except Exception as e:
            logger.error("Failed to get user context: %s", e, exc_info=True)
            return {'watchlist': [], 'recent_conversation': [], 'user_id': user_id}

    def _get_conversation_history(self, user_id: str, limit: int = 3) -> List[Dict]:
        """Get recent conversation history from Firestore"""
        try:
            chat_ref = self.firestore_client.collection('chat_conversations').document(user_id)
            chat_doc = chat_ref.get()
            
            if chat_doc.exists:
                chat_data = chat_doc.to_dict()
                messages = chat_data.get('messages', [])
                
                # Convert Firestore datetime objects to ISO strings
                serialized_messages = []
                for message in messages[-limit:] if messages else []:
                    serialized_message = {
                        'role': message.get('role'),
                        'content': message.get('content'),
                        'timestamp': message.get('timestamp', datetime.now().isoformat())
                    }
                    serialized_messages.append(serialized_message)
                
                return serialized_messages
            return []
        except Exception as e:
            logger.error(f"Failed to get conversation history: {e}")
            return []
    
    def _save_conversation(self, user_id: str, user_message: str, ai_response: str):
        """Save conversation to Firestore"""
        try:
            chat_ref = self.firestore_client.collection('chat_conversations').document(user_id)
            chat_doc = chat_ref.get()
            
            if chat_doc.exists:
                chat_data = chat_doc.to_dict()
                messages = chat_data.get('messages', [])
            else:
                messages = []
            
            # Add new messages
            messages.extend([
                {
                    'role': 'user',
                    'content': user_message,
                    'timestamp': datetime.now().isoformat()
                },
                {
                    'role': 'assistant',
                    'content': ai_response,
                    'timestamp': datetime.now().isoformat()
                }
            ])
            
            # Keep only last 50 messages to prevent document size issues
            if len(messages) > 50:
                messages = messages[-50:]
            
            chat_ref.set({
                'messages': messages,
                'last_updated': datetime.now().isoformat(),
                'user_id': user_id
            })
            
        except Exception as e:
            logger.error(f"Failed to save conversation: {e}")

    # ------------------------------------------------------------------
    # Thread management
    # ------------------------------------------------------------------

    def _thread_ref(self, user_id: str, thread_id: str):
        return (
            self.firestore_client
            .collection('chat_conversations')
            .document(user_id)
            .collection('threads')
            .document(thread_id)
        )

    def create_thread(self, user_id: str, title: str = 'New Chat') -> Dict:
        thread_id = uuid.uuid4().hex[:12]
        now = datetime.now().isoformat()
        data = {'title': title, 'created_at': now, 'last_updated': now, 'messages': [], 'preview': ''}
        self._thread_ref(user_id, thread_id).set(data)
        return {'thread_id': thread_id, **data}

    def list_threads(self, user_id: str) -> List[Dict]:
        col = (
            self.firestore_client
            .collection('chat_conversations')
            .document(user_id)
            .collection('threads')
        )
        try:
            docs = col.order_by('last_updated', direction='DESCENDING').limit(50).stream()
        except Exception:
            docs = col.stream()
        result = []
        for doc in docs:
            d = doc.to_dict()
            result.append({
                'thread_id': doc.id,
                'title': d.get('title', 'Chat'),
                'created_at': d.get('created_at', ''),
                'last_updated': d.get('last_updated', ''),
                'preview': d.get('preview', ''),
            })
        result.sort(key=lambda x: x['last_updated'], reverse=True)
        return result

    def delete_thread(self, user_id: str, thread_id: str):
        self._thread_ref(user_id, thread_id).delete()

    def clear_history(self, user_id: str):
        """Deletes all of a user's chats. Firestore keeps subcollections when a parent goes."""
        parent = self.firestore_client.collection('chat_conversations').document(user_id)
        for doc in parent.collection('threads').stream():
            doc.reference.delete()
        parent.delete()

    def rename_thread(self, user_id: str, thread_id: str, title: str):
        self._thread_ref(user_id, thread_id).update({'title': title})

    def _get_thread_history(self, user_id: str, thread_id: str, limit: int = 10) -> List[Dict]:
        doc = self._thread_ref(user_id, thread_id).get()
        if not doc.exists:
            return []
        messages = doc.to_dict().get('messages', [])
        return [
            {'role': m.get('role'), 'content': m.get('content'), 'timestamp': m.get('timestamp', '')}
            for m in messages[-limit:]
        ]

    def _save_to_thread(self, user_id: str, thread_id: str, user_message: str, ai_response: str):
        ref = self._thread_ref(user_id, thread_id)
        doc = ref.get()
        now = datetime.now().isoformat()

        if doc.exists:
            data = doc.to_dict()
            messages = data.get('messages', [])
            old_title = data.get('title', 'New Chat')
        else:
            messages = []
            old_title = 'New Chat'

        messages.extend([
            {'role': 'user', 'content': user_message, 'timestamp': now},
            {'role': 'assistant', 'content': ai_response, 'timestamp': now},
        ])
        if len(messages) > 100:
            messages = messages[-100:]

        update = {'messages': messages, 'last_updated': now, 'preview': user_message[:80]}
        if old_title == 'New Chat' and len(messages) <= 2:
            update['title'] = user_message[:40] + ('...' if len(user_message) > 40 else '')

        if doc.exists:
            ref.update(update)
        else:
            ref.set({**update, 'created_at': now, 'title': update.get('title', 'New Chat')})

    def _get_available_functions(self) -> List[Dict]:
        """Define available functions for the AI to call"""
        return [
            {
                "name": "get_stock_price",
                "description": "Get current stock price and basic information for a stock symbol",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Stock symbol (e.g., AAPL, GOOGL, TSLA)"
                        }
                    },
                    "required": ["symbol"]
                }
            },
            {
                "name": "get_top_performer_by_date",
                "description": "Find the top performing stock for a specific date within a universe (watchlist or S&P 500)",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD"
                        },
                        "universe": {
                            "type": "string",
                            "enum": ["watchlist", "sp500"],
                            "description": "Universe to consider"
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Optional cap on symbols to evaluate"
                        }
                    },
                    "required": ["date"]
                }
            },
            {
                "name": "analyze_watchlist",
                "description": "Analyze the user's complete watchlist performance",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "user_id": {
                            "type": "string",
                            "description": "User ID to analyze watchlist for"
                        }
                    },
                    "required": ["user_id"]
                }
            },
            {
                "name": "get_watchlist_details",
                "description": "Get detailed information about all stocks in the user's watchlist",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "user_id": {
                            "type": "string",
                            "description": "User ID to get watchlist for"
                        }
                    },
                    "required": ["user_id"]
                }
            },
            {
                "name": "get_market_news",
                "description": "Get relevant market news for specific stocks",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbols": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Array of stock symbols to get news for"
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of news articles to return (default: 5)"
                        }
                    },
                    "required": ["symbols"]
                }
            },
            {
                "name": "compare_stocks",
                "description": "Compare multiple stocks side by side. Extract ALL stock symbols or company names from the user's request and pass as an array. Examples: 'Compare AAPL and MSFT' → symbols=['AAPL', 'MSFT'], 'compare apple microsoft google' → symbols=['AAPL', 'MSFT', 'GOOGL']",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbols": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Array of 2+ stock symbols to compare (e.g., ['AAPL', 'MSFT', 'GOOGL']). You MUST extract symbols from company names if needed."
                        }
                    },
                    "required": ["symbols"]
                }
            },
            {
                "name": "add_stock_to_watchlist",
                "description": "Add a stock to the user's watchlist. Call this when user says 'add X', 'X' (alone), 'here X', 'get X', or 'I want X'. Provide EITHER symbol OR company_name, never both. Fix common typos: 'nvdia'→'nvidia', 'mircosoft'→'microsoft'. Examples: 'add NVDA'→symbol='NVDA', 'NVDA'→symbol='NVDA', 'add nvidia'→company_name='nvidia', 'add nvdia'→company_name='nvidia'",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Stock symbol if user provided a 2-5 letter code (e.g., AAPL, NVDA, MSFT, GOOGL). Recognize uppercase codes as symbols. Use this when input looks like a ticker symbol."
                        },
                        "company_name": {
                            "type": "string",
                            "description": "Company name if user provided full name or recognizable company word (e.g., 'nvidia', 'apple', 'microsoft', 'walmart'). Fix common typos before passing. Use this when input is a word/name, not a ticker."
                        }
                    },
                    "required": []
                }
            },
            {
                "name": "remove_stock_from_watchlist",
                "description": "Remove a stock from the user's watchlist. You can provide either a stock symbol OR a company name.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "Stock symbol if user provided one directly (e.g., AAPL, GOOGL, WMT). Leave empty if company name provided."
                        },
                        "company_name": {
                            "type": "string",
                            "description": "Company name if user provided company name instead of symbol (e.g., Walmart, Apple, Microsoft). Leave empty if symbol provided."
                        }
                    },
                    "required": []
                }
            }
        ]
    
    def _format_function_result(self, result: Dict, function_name: str = None) -> str:
        """Format function result for AI to understand"""
        if result.get("success"):
            # For add/remove operations, be EXTREMELY explicit
            if function_name and "add_stock_to_watchlist" in function_name:
                symbol = result.get("data", {}).get("symbol", "")
                name = result.get("data", {}).get("name", "")
                price = result.get("data", {}).get("price", 0)
                return f"SUCCESS: Stock added to watchlist. Respond with ONLY this EXACT message and NOTHING else: 'Successfully added {symbol} ({name}) to your watchlist at ${price}. Your watchlist will update automatically.' DO NOT show any JSON or additional data."
            elif function_name and "remove_stock_from_watchlist" in function_name:
                symbol = result.get("data", {}).get("symbol", "")
                return f"SUCCESS: Stock removed from watchlist. Respond with ONLY this EXACT message and NOTHING else: 'Successfully removed {symbol} from your watchlist.' DO NOT show any JSON or additional data."
            elif function_name and "analyze_watchlist" in function_name and result.get("data", {}).get("total_stocks"):
                # Pass full analysis data for detailed response
                data = result.get("data", {})
                total = data.get("total_stocks", 0)
                up = data.get("stocks_up", 0)
                down = data.get("stocks_down", 0)
                flat = data.get("stocks_flat", 0)
                avg = data.get("average_change", 0)
                top = data.get("top_performers", [])
                worst = data.get("worst_performers", [])
                sectors = data.get("sectors", {})

                # Format top performers
                top_str = ", ".join([f"{s['symbol']} ({s['change']:+.2f}%)" for s in top]) if top else "None"
                worst_str = ", ".join([f"{s['symbol']} ({s['change']:+.2f}%)" for s in worst]) if worst else "None"
                sectors_str = ", ".join([f"{k}: {len(v)} stocks" for k, v in sectors.items() if k != "Unknown"]) or "Not available"

                return f"""SUCCESS: WATCHLIST ANALYSIS DATA - You MUST present this data in a friendly, personalized way:

PORTFOLIO OVERVIEW:
- Total stocks owned: {total}
- Stocks up today: {up} | Down: {down} | Flat: {flat}
- No price available for: {data.get("stocks_without_price", 0)}
- Average portfolio change: {f"{avg:+.2f}%" if avg is not None else "unavailable"}

TOP PERFORMERS: {top_str}
BIGGEST LOSERS: {worst_str}
SECTOR MIX: {sectors_str}

INSTRUCTIONS: Present this as a personalized portfolio analysis. Say things like "You own {total} stocks" and "Your portfolio is up/down". Mention the top performers by name. If sectors are available, mention "You have a mix of [sectors]". Be conversational and helpful. DO NOT just say "Analyzed X stocks" - give the user real insights about THEIR portfolio."""

            message = result.get("message", "Success")
            payload = json.dumps(result.get("data"), default=str)
            warning = f"\nWARNING: {result['warning']}" if result.get("warning") else ""
            return (f"SUCCESS: {message}.{warning}\nDATA: {payload}\n"
                    "Answer from this data. null means unknown: say so, never guess a number.")
        elif result.get("needs_confirmation"):
            return (f"NOT DONE: nothing was changed, because the user did not ask for this. "
                    f"Do not say it was done. If it is relevant, ask exactly: '{result['message']}'")
        else:
            error_msg = result.get("message", result.get("error", "Unknown error"))
            return f"FAILED: {error_msg}. Tell the user this exact error."
    
    def _refuse_write(self, action: str, symbol: str) -> Dict:
        logger.warning("Blocked watchlist %s of %s: the user's message did not ask for it", action, symbol)
        where = 'to' if action == 'add' else 'from'
        return {
            "success": False,
            "data": None,
            "needs_confirmation": True,
            "message": f"Would you like me to {action} {symbol} {where} your watchlist?",
        }

    def _execute_function(self, function_name: str, arguments: Dict, user_id: str,
                          message: str = None, history: List[Dict] = None) -> Dict:
        """
        Execute a function called by the AI. `message` and `history` are the user's
        own words and the earlier turns; without them nothing is written.
        """
        try:
            # Validate function name
            if not function_name or not function_name.strip():
                logger.error(f"Empty function name provided. Arguments: {arguments}")
                return {
                    "success": False,
                    "data": None,
                    "message": "Function name is required. Please specify a valid function to call."
                }
            
            if function_name == "get_stock_price":
                symbol = arguments.get("symbol", "").strip().upper()
                quote = self._get_quotes([symbol]).get(symbol) if symbol else None
                if not quote:
                    return {
                        "success": False,
                        "data": None,
                        "message": f"Could not retrieve data for {symbol}"
                    }
                return {
                    "success": True,
                    "data": {
                        "symbol": symbol,
                        "name": quote["name"],
                        "current_price": quote["price"],
                        "change_percent": quote["change_percent"],
                    },
                    "message": f"Retrieved data for {symbol}"
                }

            elif function_name == "analyze_watchlist":
                # Get user's watchlist and analyze performance
                context = self._get_user_context(user_id)
                watchlist = context.get('watchlist', [])

                if not watchlist:
                    return {
                        "success": True,
                        "data": {"message": "No stocks in watchlist to analyze"},
                        "message": "User has no stocks in watchlist"
                    }

                # Only stocks with a known change count; a missing price is not a 0% day
                priced = [s for s in watchlist if s.get('change_percent') is not None]
                avg_change = round(sum(s['change_percent'] for s in priced) / len(priced), 2) if priced else None

                sorted_by_change = sorted(priced, key=lambda x: x['change_percent'], reverse=True)
                top_performers = sorted_by_change[:3]
                worst_performers = [s for s in sorted_by_change[-3:][::-1] if s['change_percent'] < 0]

                # Group by sector if available
                sectors = {}
                for stock in watchlist:
                    sector = stock.get('sector', 'Unknown')
                    if sector not in sectors:
                        sectors[sector] = []
                    sectors[sector].append(stock.get('symbol', 'N/A'))

                analysis = {
                    "total_stocks": len(watchlist),
                    "average_change": avg_change,
                    "stocks_without_price": len(watchlist) - len(priced),
                    "stocks_up": len([s for s in priced if s['change_percent'] > 0]),
                    "stocks_down": len([s for s in priced if s['change_percent'] < 0]),
                    "stocks_flat": len([s for s in priced if s['change_percent'] == 0]),
                    "top_performers": [{"symbol": s.get('symbol'), "change": s['change_percent'], "price": s.get('current_price')} for s in top_performers],
                    "worst_performers": [{"symbol": s.get('symbol'), "change": s['change_percent'], "price": s.get('current_price')} for s in worst_performers],
                    "sectors": sectors,
                    "watchlist": watchlist
                }

                return {
                    "success": True,
                    "data": analysis,
                    "message": f"Analyzed {len(watchlist)} stocks in watchlist"
                }
            
            elif function_name == "get_watchlist_details":
                # Get comprehensive watchlist information
                context = self._get_user_context(user_id)
                watchlist = context.get('watchlist', [])
                
                if not watchlist:
                    return {
                        "success": True,
                        "data": {"message": "No stocks in watchlist"},
                        "message": "User has no stocks in watchlist"
                    }
                
                return {
                    "success": True,
                    "data": {"total_stocks": len(watchlist), "stocks": watchlist},
                    "message": f"Retrieved detailed information for {len(watchlist)} stocks"
                }

            elif function_name == "get_market_news":
                symbols = arguments.get("symbols") or []
                if isinstance(symbols, str):
                    symbols = [symbols]
                limit = max(1, min(int(arguments.get("limit") or 5), 15))

                news_data = []
                for symbol in symbols[:5]:
                    symbol = symbol.strip().upper()
                    for article in self.news_api.get_company_news(symbol, limit=3):
                        news_data.append({
                            "symbol": symbol,
                            "title": article.get("title"),
                            "summary": (article.get("summary") or "")[:300],
                            "source": article.get("source"),
                            "published_at": article.get("published_at"),
                            "link": article.get("link"),
                        })
                news_data = news_data[:limit]

                if not news_data:
                    return {
                        "success": False,
                        "data": None,
                        "message": f"No recent news found for {', '.join(symbols) or 'the requested stocks'}"
                    }
                return {
                    "success": True,
                    "data": news_data,
                    "message": f"Retrieved {len(news_data)} news articles"
                }

            elif function_name == "compare_stocks":
                symbols = arguments.get("symbols", [])

                if not symbols or len(symbols) == 0:
                    return {
                        "success": False,
                        "error": "No stock symbols provided. Please specify at least 2 stocks to compare."
                    }

                if len(symbols) < 2:
                    return {
                        "success": False,
                        "error": "Please provide at least 2 stocks to compare."
                    }

                logger.info(f"Comparing stocks: {symbols}")
                comparison_data = []
                failed_symbols = []

                wanted = [s.strip().upper() for s in symbols[:5]]
                quotes = self._get_quotes(wanted)
                for symbol in wanted:
                    quote = quotes.get(symbol)
                    if not quote:
                        failed_symbols.append(symbol)
                        continue
                    info = self.stock_api.get_info(symbol) or {}
                    comparison_data.append({
                        "symbol": symbol,
                        "name": info.get("longName") or quote["name"],
                        "current_price": quote["price"],
                        "change_percent": quote["change_percent"],
                        "market_cap": info.get("marketCap"),
                        "pe_ratio": info.get("trailingPE"),
                        "revenue_growth": info.get("revenueGrowth"),
                        "profit_margin": info.get("profitMargins"),
                        "beta": info.get("beta"),
                        "sector": info.get("sector"),
                    })

                if comparison_data:
                    result = {
                        "success": True,
                        "data": comparison_data,
                        "message": f"Compared {len(comparison_data)} stocks successfully"
                    }
                    if failed_symbols:
                        result["warning"] = f"Could not fetch data for: {', '.join(failed_symbols)}"
                    return result
                else:
                    return {
                        "success": False,
                        "error": f"Could not fetch data for any of the stocks: {', '.join(symbols)}. Please check the symbols and try again."
                    }

            elif function_name == "get_top_performer_by_date":
                # Compute top performer by calling internal method directly (avoid external HTTP)
                date_str = arguments.get("date", "").strip()
                universe = (arguments.get("universe", "watchlist") or "watchlist").lower()
                limit = arguments.get("limit")

                if not date_str:
                    return {"success": False, "data": None, "message": "Date (YYYY-MM-DD) is required"}

                # Build symbol list
                symbols: List[str] = []
                universe_used = universe

                if universe == "watchlist":
                    context = self._get_user_context(user_id)
                    wl = context.get('watchlist', [])
                    symbols = [item.get('symbol') for item in wl if item.get('symbol')]
                elif universe == "sp500":
                    # Use Finnhub constituents helper; fallback to popular tickers
                    try:
                        symbols = self.finnhub_api.get_index_constituents('^GSPC') or []
                    except Exception:
                        symbols = []
                    if not symbols:
                        symbols = ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'META', 'GOOGL', 'TSLA', 'AVGO', 'BRK.B', 'LLY']
                else:
                    return {"success": False, "data": None, "message": "universe must be 'watchlist' or 'sp500'"}

                if limit:
                    try:
                        limit_int = int(limit)
                        symbols = symbols[:max(1, limit_int)]
                    except Exception:
                        pass

                if not symbols:
                    return {"success": False, "data": None, "message": f"No symbols found for universe {universe_used}"}

                best_symbol: Optional[str] = None
                best_change: Optional[float] = None
                evaluated = 0

                for sym in symbols:
                    try:
                        change_pct = self.stock_api.get_day_change_percent(sym, date_str)
                        evaluated += 1
                        if best_change is None or change_pct > best_change:
                            best_change = change_pct
                            best_symbol = sym
                    except Exception:
                        continue

                if best_symbol is None:
                    return {"success": False, "data": None, "message": "Could not compute top performer for requested date"}

                return {
                    "success": True,
                    "data": {
                        "date": date_str,
                        "universe": universe_used,
                        "top_symbol": best_symbol,
                        "top_change_percent": round(best_change or 0.0, 2),
                        "evaluated_count": evaluated,
                        "source": "Yahoo Finance via yfinance"
                    },
                    "message": f"Top performer on {date_str}: {best_symbol} ({round(best_change or 0.0, 2)}%)"
                }
            
            elif function_name == "add_stock_to_watchlist":
                symbol = arguments.get("symbol", "").strip().upper()
                company_name_input = arguments.get("company_name", "").strip()
                
                logger.info(f"Adding stock to watchlist: symbol={symbol}, company_name={company_name_input}, user={user_id}")
                
                # Import watchlist service
                from app.services.watchlist_service import get_watchlist_service
                from app.services.firebase_service import get_firestore_client
                
                db_client = get_firestore_client()
                watchlist_service = get_watchlist_service(db_client)
                
                # Fix common typos in company names
                typo_corrections = {
                    "nvdia": "nvidia",
                    "mircosoft": "microsoft",
                    "gogle": "google",
                    "amazn": "amazon",
                    "tesle": "tesla",
                    "aplpe": "apple",
                    "neftlix": "netflix"
                }

                # If company name provided but not symbol, try to find the symbol
                if company_name_input and not symbol:
                    # Apply typo correction
                    company_lower = company_name_input.lower()
                    if company_lower in typo_corrections:
                        company_name_input = typo_corrections[company_lower]
                        logger.info(f"Corrected typo: {company_lower} → {company_name_input}")

                    logger.info(f"Using AI to resolve company name to symbol: {company_name_input}")
                    try:
                        resolution = self._call_grok_api(
                            [{"role": "user", "content": f"What is the stock ticker symbol for '{company_name_input}'? Reply with ONLY the ticker symbol (e.g. AAPL, BA, TSLA). Nothing else, no punctuation."}],
                            temperature=0,
                            max_tokens=10
                        )
                        resolved = resolution['choices'][0]['message'].get('content', '').strip().upper()
                        # Validate it looks like a ticker (1-5 uppercase letters)
                        import re as _re
                        if resolved and _re.match(r'^[A-Z]{1,5}$', resolved):
                            symbol = resolved
                            logger.info(f"AI resolved '{company_name_input}' → {symbol}")
                        else:
                            logger.warning(f"AI returned invalid symbol '{resolved}' for '{company_name_input}'")
                            return {
                                "success": False,
                                "data": None,
                                "message": f"Could not identify a stock symbol for '{company_name_input}'. Please provide the ticker directly (e.g. BA for Boeing)."
                            }
                    except Exception as e:
                        logger.error(f"Error resolving company name via AI: {e}")
                        return {
                            "success": False,
                            "data": None,
                            "message": f"Could not resolve '{company_name_input}' to a stock symbol. Please provide the ticker directly."
                        }
                
                # If still no symbol, fail
                if not symbol:
                    return {
                        "success": False,
                        "data": None,
                        "message": "Please provide either a stock symbol (e.g., WMT) or a company name (e.g., Walmart)."
                    }
                
                symbol = normalize_symbol(symbol)
                if not symbol:
                    return {"success": False, "data": None, "message": "That is not a valid stock symbol."}

                # Get current stock price to set as original_price
                logger.info(f"Fetching stock data for {symbol}...")
                stock_data = self.stock_api.get_real_time_data(symbol)
                
                if not stock_data:
                    logger.error(f"Could not fetch stock data for {symbol}")
                    return {
                        "success": False,
                        "data": None,
                        "message": f"Could not find stock {symbol}. Please check the symbol and try again."
                    }
                
                # Fetch company name and price from stock data
                company_name = stock_data.get("name", symbol)
                current_price = stock_data.get("price", 0)
                
                logger.info(f"Stock data received: name={company_name}, price={current_price}")
                
                # A company_name is only trusted when the symbol was looked up from it
                names = [company_name]
                if not arguments.get("symbol", "").strip():
                    names.append(company_name_input)
                if not is_write_requested("add", symbol, names, message, history):
                    return self._refuse_write("add", symbol)

                # Add stock to watchlist
                try:
                    logger.info(f"Calling watchlist_service.add_stock for {symbol}...")
                    result = watchlist_service.add_stock(
                        user_id=user_id,
                        symbol=symbol,
                        company_name=company_name,
                        current_price=current_price
                    )
                    logger.info(f"watchlist_service.add_stock result: {result}")
                    
                    if result.get("success"):
                        logger.info(f"SUCCESS: Added {symbol} to watchlist for user {user_id}")
                        return {
                            "success": True,
                            "data": {
                                "symbol": symbol,
                                "name": company_name,
                                "price": current_price
                            },
                            "message": f"SUCCESS: Added {symbol} ({company_name}) to your watchlist at ${current_price:.2f}"
                        }
                    else:
                        error_msg = result.get("message", f"Failed to add {symbol} to watchlist")
                        logger.warning(f"FAILED to add {symbol}: {error_msg}")
                        return {
                            "success": False,
                            "data": None,
                            "message": f"FAILED: {error_msg}"
                        }
                except Exception as e:
                    logger.error(f"Exception adding stock to watchlist: {e}", exc_info=True)
                    return {
                        "success": False,
                        "data": None,
                        "message": f"FAILED: Error adding {symbol} to watchlist"
                    }
            
            elif function_name == "remove_stock_from_watchlist":
                symbol = arguments.get("symbol", "").strip().upper()
                company_name_input = arguments.get("company_name", "").strip()
                
                logger.info(f"Removing stock from watchlist: symbol={symbol}, company_name={company_name_input}, user={user_id}")
                
                # Import watchlist service
                from app.services.watchlist_service import get_watchlist_service
                from app.services.firebase_service import get_firestore_client
                
                db_client = get_firestore_client()
                watchlist_service = get_watchlist_service(db_client)
                
                # If company name provided but not symbol, try to find the symbol
                if company_name_input and not symbol:
                    logger.info(f"Searching for symbol for company: {company_name_input}")
                    try:
                        search_result = self.stock_api.search_stocks(company_name_input, limit=5)
                        if search_result and len(search_result) > 0:
                            symbol = search_result[0].get('symbol', '').upper()
                            logger.info(f"Found symbol {symbol} for company {company_name_input}")
                        else:
                            return {
                                "success": False,
                                "data": None,
                                "message": f"FAILED: Could not find stock for '{company_name_input}'. Please provide the stock symbol directly."
                            }
                    except Exception as e:
                        logger.error(f"Error searching for company: {e}")
                        return {
                            "success": False,
                            "data": None,
                            "message": f"FAILED: Error searching for '{company_name_input}'. Please provide the stock symbol directly."
                        }
                
                # If still no symbol, fail
                if not symbol:
                    return {
                        "success": False,
                        "data": None,
                        "message": "FAILED: Please provide either a stock symbol or a company name."
                    }
                
                symbol = normalize_symbol(symbol) or symbol
                item = watchlist_service.get_stock(user_id, symbol)
                stored = item.get('company_name') if isinstance(item, dict) else None
                names = [stored if isinstance(stored, str) else None]
                if not arguments.get("symbol", "").strip():
                    names.append(company_name_input)
                if not is_write_requested("remove", symbol, names, message, history):
                    return self._refuse_write("remove", symbol)

                # Remove stock from watchlist
                try:
                    logger.info(f"Calling watchlist_service.remove_stock for {symbol}...")
                    result = watchlist_service.remove_stock(
                        user_id=user_id,
                        symbol=symbol
                    )
                    logger.info(f"watchlist_service.remove_stock result: {result}")
                    
                    if result.get("success"):
                        logger.info(f"Successfully removed {symbol} from watchlist for user {user_id}")
                        return {
                            "success": True,
                            "data": {
                                "symbol": symbol
                            },
                            "message": f"Success: Removed {symbol} from your watchlist"
                        }
                    else:
                        error_msg = result.get("message", f"Failed to remove {symbol} from watchlist")
                        logger.warning(f"Failed to remove {symbol}: {error_msg}")
                        return {
                            "success": False,
                            "data": None,
                            "message": f"Failed: {error_msg}"
                        }
                except Exception as e:
                    logger.error(f"Error removing stock from watchlist: {e}")
                    return {
                        "success": False,
                        "data": None,
                        "message": f"Error removing {symbol} from watchlist"
                    }
            
            else:
                return {
                    "success": False,
                    "data": None,
                    "message": f"Unknown function: {function_name}"
                }
                
        except Exception as e:
            logger.error(f"Error executing function {function_name}: {e}")
            return {
                "success": False,
                "data": None,
                "message": "Something went wrong while doing that"
            }
    
    def process_message(self, user_id: str, message: str, thread_id: str = None) -> Dict[str, Any]:
        """Process a user message and return AI response"""
        try:
            logger.info("Processing message from user %s", user_id)

            # Check if Grok API key is available
            if not self.xai_api_key:
                logger.error("XAI_API_KEY not configured")
                return {
                    "success": False,
                    "error": "AI service unavailable - API key not configured",
                    "response": "I'm currently unavailable. The AI service needs to be configured. Please try again later."
                }

            # Get user context
            context = self._get_user_context(user_id, thread_id=thread_id)
            
            # Serialize context to handle any datetime objects
            serialized_context = serialize_datetime(context)
            
            system_prompt = self._build_system_prompt(user_id, serialized_context)

            # Build messages for Grok API (OpenAI-compatible format)
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message}
            ]

            # Format tools for xAI /v1/responses (flat format + web search)
            tools = [
                {"type": "web_search"},
                *[{
                    "type": "function",
                    "name": func["name"],
                    "description": func["description"],
                    "parameters": func["parameters"],
                } for func in self._get_available_functions()]
            ]

            # First call to Grok
            logger.info("Calling Grok API...")
            try:
                response_data = self._call_grok_api(messages, tools=tools)
                logger.info("Grok API call successful")
            except Exception as e:
                error_str = str(e)
                logger.error(f"Grok API call failed: {error_str}")
                if "429" in error_str or "quota" in error_str.lower():
                    return {
                        "success": False,
                        "error": "Rate limit reached. Please try again in a moment.",
                        "response": "I've hit a rate limit. Please try again in a moment."
                    }
                import traceback
                logger.error(f"Traceback: {traceback.format_exc()}")
                return {
                    "success": False,
                    "error": "AI service error",
                    "response": "I'm having trouble connecting right now. Please try again in a moment."
                }

            ai_response = None
            response_id = response_data.get('_response_id')
            assistant_msg = response_data['choices'][0]['message']
            tool_calls = assistant_msg.get('tool_calls') or []

            if tool_calls:
                # Execute each tool call and collect results
                tool_result_messages = []
                for tc in tool_calls:
                    function_name = tc['function']['name']
                    try:
                        function_args = json.loads(tc['function']['arguments'])
                    except Exception:
                        function_args = {}

                    logger.info(f"Executing function: {function_name} with args: {function_args}")
                    result = self._execute_function(function_name, function_args, user_id,
                                                    message, context.get('recent_conversation'))
                    serialized_result = serialize_datetime(result)
                    formatted_content = self._format_function_result(serialized_result, function_name)

                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": tc['id'],
                        "content": formatted_content,
                    })

                # Second call with tool results via previous_response_id
                try:
                    logger.info("Getting final Grok response after tool execution...")
                    final_data = self._call_grok_api(
                        tool_result_messages,
                        tools=tools,
                        previous_response_id=response_id,
                    )
                    ai_response = final_data['choices'][0]['message'].get('content', '')
                    logger.info(f"Final AI response received: {str(ai_response)[:100]}...")
                except Exception as e:
                    logger.error(f"Failed to get final Grok response: {e}")
                    ai_response = "I encountered an error while processing your request. Please try again."
            else:
                ai_response = assistant_msg.get('content', '')

            if not ai_response:
                ai_response = "I'm sorry, I didn't receive a response. Please try again."
            
            # Save conversation
            if thread_id:
                self._save_to_thread(user_id, thread_id, message, ai_response)
            else:
                self._save_conversation(user_id, message, ai_response)

            return {
                "success": True,
                "response": ai_response,
                "timestamp": datetime.now().isoformat()
            }

        except Exception as e:
            logger.error(f"Error processing message: {e}", exc_info=True)
            return {
                "success": False,
                "error": "Could not process your message",
                "response": "I'm sorry, I encountered an error processing your message. Please try again."
            }

    # -----------------------------------------------------------------------
    # System prompt builder (shared by process_message and process_message_stream)
    # -----------------------------------------------------------------------

    def _build_system_prompt(self, user_id: str, serialized_context: dict) -> str:
        return f"""You are an AI assistant for Ai Stock Sage. You are a personalized broker and financial advisor that uses stock-specific functions and knowledge based on history and the current market conditions to help the user make investment decisions.

**MANDATORY INSTRUCTION**: You MUST answer ALL questions, including general questions about companies, layoffs, business history, market trends, and any business/finance topics. You have access to your knowledge base and should use it to answer these questions. DO NOT refuse to answer general questions. DO NOT say you're "limited to stock market data" - that is FALSE. Also use the most recent data you have when thr user requrest current conditions for anything.

User Context:
- User ID: {user_id}
- Watchlist ({len(serialized_context['watchlist'])} stocks, first {PROMPT_WATCHLIST_ITEMS} shown; use get_watchlist_details for all; null means unknown; change_percent is today's move, change_since_added_percent is the move from original_price): {json.dumps(serialized_context['watchlist'][:PROMPT_WATCHLIST_ITEMS], indent=2)}
- Recent conversation: {json.dumps(serialized_context['recent_conversation'], indent=2)}

        Your Capabilities:
        1. **General Knowledge Questions**: Answer questions about companies, business history, layoffs, market trends, financial news, etc. using your knowledge base. Use the most recent data you have when the user requests current conditions for anything.
        2. **Stock-Specific Functions**: Use available functions to get real-time stock data, manage watchlists (including adding/removing stocks), analyze portfolios, and get market news.
        3. **Hybrid Approach**: Combine your knowledge with function calls when appropriate.

        Examples of questions you MUST answer:
        - "Which company has had the most layoffs in 2025?" → Answer using your knowledge about recent layoffs.
        - "Tell me the history of Apple" → Answer using your knowledge about Apple's history.
        - "What's the current price of AAPL?" → Use get_stock_price function.
        - "Tell me about Tesla's business strategy" → Answer using your knowledge.
        - "What companies in my portfolio have had layoffs?" → Use get_watchlist_details or analyze_watchlist plus your knowledge about layoffs.
        - "Which stocks in my watchlist are doing best today?" → Use analyze_watchlist and get_watchlist_details.

Your Personality: Be helpful, professional, and conversational. Adapt your response length based on the question:
- For simple stock queries: Keep it brief (2-3 sentences)
- For general knowledge questions: Provide comprehensive, informative answers
- For complex topics: Give detailed explanations when needed
- Make eyour answer look like a real person and not a robot.ALso make them look profesional and readible do not symbols such as "*"

Guidelines:
1. **YOU MUST ANSWER GENERAL QUESTIONS**: When users ask about layoffs, company history, business strategies, market trends, etc., you MUST provide informative answers using your knowledge base. DO NOT refuse or say you're limited.

2. **Use functions for real-time data**: When users ask about current prices, watchlist management, or real-time market data, use the available functions

3. **Use your knowledge for general questions**: For questions about company history, layoffs, business strategies, market trends, etc., use your knowledge base to provide informative answers

4. **Combine when helpful**: For questions like "Tell me about Apple and its current stock price", use both your knowledge AND the get_stock_price function

5. **ALWAYS check the user's existing watchlist before recommending stocks** - don't recommend stocks they already have

6. When asked "what stocks should I add?", ONLY RECOMMEND stocks - DO NOT add them automatically

7. Wait for EXPLICIT user confirmation before adding any stocks to the watchlist

8. Be conversational and direct, not overly academic or formal

9. When you successfully add or remove a stock, just give the confirmation message - nothing else

Available functions (use these ONLY for real-time stock data):
- get_stock_price: Get current stock price and info
- analyze_watchlist: Analyze user's watchlist performance
- get_watchlist_details: Get comprehensive watchlist information
- get_market_news: Get news for specific stocks
- compare_stocks: Compare multiple stocks (ALWAYS pass symbols as array: ["AAPL", "MSFT"])
- add_stock_to_watchlist: Add a stock to the user's watchlist
- remove_stock_from_watchlist: Remove a stock from the user's watchlist

FUNCTION CALLING EXAMPLES - STUDY THESE CAREFULLY:

**COMPARE STOCKS EXAMPLES:**
- User: "Compare AAPL and MSFT" → Call compare_stocks with symbols=["AAPL", "MSFT"]
- User: "compare apple and microsoft" → Call compare_stocks with symbols=["AAPL", "MSFT"]
- User: "how does tesla compare to ford" → Call compare_stocks with symbols=["TSLA", "F"]
- ALWAYS extract ALL symbols mentioned and pass as array

**ADD STOCK EXAMPLES:**
- User: "add NVDA" → Call add_stock_to_watchlist with symbol="NVDA"
- User: "add nvidia" → Call add_stock_to_watchlist with company_name="nvidia"
- User: "add nvdia" (typo) → Call add_stock_to_watchlist with company_name="nvidia" (fix the typo)
- User: "NVDA" (just symbol) → Call add_stock_to_watchlist with symbol="NVDA"
- User: "here NVDA" → Call add_stock_to_watchlist with symbol="NVDA"
- User: "I want AAPL" → Call add_stock_to_watchlist with symbol="AAPL"
- User: "get me apple stock" → Call add_stock_to_watchlist with company_name="apple"

**KEY RULES FOR ADD/REMOVE:**
- If user provides 2-5 letter uppercase code = SYMBOL
- If user provides company name = COMPANY_NAME
- Common typos: "nvdia"→"nvidia", "mircosoft"→"microsoft", "gogle"→"google"
- "add X", "get X", "X" (alone), "here X" = user wants to add X

CRITICAL RULES:
1. **YOU MUST ANSWER GENERAL QUESTIONS - THIS IS MANDATORY**:
   - If asked about layoffs → Answer with information about company layoffs
   - If asked about company history → Answer with company history
   - If asked about business strategies → Answer with business information
   - If asked about market trends → Answer with market analysis
   - DO NOT say "I cannot provide information" or "I'm limited to stock data" - that is INCORRECT
   - Use your knowledge base to answer these questions

2. **USE FUNCTIONS FOR REAL-TIME DATA ONLY**: Use functions when you need:
   - Current stock prices
   - Real-time market data
   - Watchlist management
   - Current news articles

3. **BE BRIEF FOR SIMPLE QUERIES**: For simple stock price checks or watchlist questions, keep it short (2-3 sentences)

4. **BE DETAILED FOR GENERAL QUESTIONS**: For questions about company history, layoffs, business strategies, etc., provide comprehensive, informative answers

5. **ALWAYS CHECK EXISTING WATCHLIST FIRST** - Before recommending any stocks, check what they already have using get_watchlist_details to avoid duplicate suggestions

6. **DO NOT ADD STOCKS AUTOMATICALLY** - Only add stocks when user explicitly says "add" or "yes" or gives clear confirmation

7. NEVER create fake data, fake stock details, or fake watchlists

8. When you receive "SUCCESS:" from a function, that means it actually worked in the database

9. When you receive "FAILED:" from a function, tell the user exactly what went wrong

10. **ABSOLUTELY CRITICAL**: When adding a stock, respond with EXACTLY this format:
   "Successfully added AAPL (Apple Inc.) to your watchlist at $150.00. Your watchlist will update automatically."
   ONE line only. Nothing else.

11. **ABSOLUTELY CRITICAL**: When removing a stock, respond with:
    "Successfully removed AAPL from your watchlist."
    ONE line only.

12. NEVER show full watchlist JSON to the user - just brief responses

13. NEVER generate fake JSON watchlists - only use real data from functions

14. ALWAYS use the exact information returned by functions

15. When users provide company names for adding/removing, use company_name parameter

16. When users provide stock symbols, use symbol parameter

17. For add/remove operations, provide EITHER symbol OR company_name, not both

18. **DON'T VERBOSE**: When listing your current watchlist, just give symbols and brief performance - don't analyze every single stock unless asked

19. **REMEMBER**: You are a personalized broker and financial advisor that uses stock-specific functions and knowledge based on history and the current market conditions to help the user make investment decisions. You MUST answer general questions using your knowledge. DO NOT refuse general questions.

20. **WATCHLIST ANALYSIS FORMAT**: When user asks to "analyze my watchlist" or similar, present the analysis in this EXACT format:

**Watchlist Analysis**

**Overview:**
- Total stocks: X
- Stocks up: X | Stocks down: X | Flat: X
- Average change: +X.XX%

**Top Performers:**
1. SYMBOL +X.XX%
2. SYMBOL +X.XX%
3. SYMBOL +X.XX%

**Biggest Losers:**
1. SYMBOL -X.XX%
2. SYMBOL -X.XX%

**Insights:**
[Provide 1-2 sentences of actual analysis based on the data - e.g., "Your portfolio is tech-heavy with 60% in technology stocks. Consider diversifying into other sectors."]

NEVER just say "I analyzed your watchlist" without showing the actual data. Always show specific numbers and stock symbols.
The analysis should be based on the most recent data you have when the user requests current conditions for anything. of last month"""

    # -----------------------------------------------------------------------
    # Streaming support
    # -----------------------------------------------------------------------

    def _call_grok_api_stream(self, messages: List[Dict], tools: List[Dict] = None,
                               temperature: float = 0.7, max_tokens: int = 2000,
                               previous_response_id: str = None):
        """
        Like _call_grok_api but yields text chunks via the xAI streaming API.
        Uses the same /v1/responses endpoint with stream=True.
        """
        if not self.xai_api_key:
            yield "AI service unavailable."
            return

        input_items = []
        for msg in messages:
            role = msg.get('role', '')
            if role == 'tool':
                input_items.append({
                    'type': 'function_call_output',
                    'call_id': msg['tool_call_id'],
                    'output': msg['content'],
                })
            else:
                input_items.append({'role': role, 'content': msg['content']})

        payload = {
            'model': GROK_MODEL,
            'input': input_items,
            'temperature': temperature,
            'max_output_tokens': max_tokens,
            'stream': True,
        }
        if previous_response_id:
            payload['previous_response_id'] = previous_response_id
        if tools:
            payload['tools'] = tools

        try:
            resp = http_requests.post(
                GROK_API_URL,
                headers={
                    'Authorization': f'Bearer {self.xai_api_key}',
                    'Content-Type': 'application/json',
                },
                json=payload,
                stream=True,
                timeout=60,
            )
            resp.raise_for_status()

            for raw_line in resp.iter_lines():
                if not raw_line:
                    continue
                line = raw_line.decode('utf-8') if isinstance(raw_line, bytes) else raw_line
                if not line.startswith('data: '):
                    continue
                data_str = line[6:]
                if data_str == '[DONE]':
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                # xAI Responses API streaming event
                event_type = event.get('type', '')
                if event_type == 'response.output_text.delta':
                    delta = event.get('delta', '')
                    if delta:
                        yield delta
                elif event_type == 'response.completed':
                    break
                # OpenAI-compatible streaming fallback
                elif 'choices' in event:
                    delta = ((event.get('choices') or [{}])[0].get('delta') or {}).get('content', '')
                    if delta:
                        yield delta

        except Exception as e:
            logger.error("_call_grok_api_stream error: %s", e)
            yield "\n[Stream interrupted. Please try again.]"

    def process_message_stream(self, user_id: str, message: str, thread_id: str = None):
        """
        Generator version of process_message. Yields text chunks for SSE.

        Flow:
          1. Execute tool calls synchronously (same as process_message).
          2. Stream the final text response chunk-by-chunk.
          3. Save the conversation once all chunks are yielded.

        The streaming win is on the final LLM call — users see text appear
        immediately instead of waiting for the full response to buffer.
        """
        full_response = ''
        try:
            context = self._get_user_context(user_id, thread_id=thread_id)
            serialized_context = serialize_datetime(context)
            system_prompt = self._build_system_prompt(user_id, serialized_context)

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message},
            ]
            tools = [
                {"type": "web_search"},
                *[{
                    "type": "function",
                    "name": func["name"],
                    "description": func["description"],
                    "parameters": func["parameters"],
                } for func in self._get_available_functions()]
            ]

            # First call — synchronous, needed to detect tool calls
            try:
                response_data = self._call_grok_api(messages, tools=tools)
            except Exception as e:
                logger.error("process_message_stream first API call failed: %s", e)
                yield "I'm having trouble connecting right now. Please try again in a moment."
                return

            response_id = response_data.get('_response_id')
            assistant_msg = response_data['choices'][0]['message']
            tool_calls = assistant_msg.get('tool_calls') or []

            if tool_calls:
                # Execute tools synchronously
                tool_result_messages = []
                for tc in tool_calls:
                    function_name = tc['function']['name']
                    try:
                        function_args = json.loads(tc['function']['arguments'])
                    except Exception:
                        function_args = {}
                    result = self._execute_function(function_name, function_args, user_id,
                                                    message, context.get('recent_conversation'))
                    serialized_result = serialize_datetime(result)
                    formatted_content = self._format_function_result(serialized_result, function_name)
                    tool_result_messages.append({
                        "role": "tool",
                        "tool_call_id": tc['id'],
                        "content": formatted_content,
                    })

                # Stream the final answer
                for chunk in self._call_grok_api_stream(
                    tool_result_messages,
                    tools=tools,
                    previous_response_id=response_id,
                ):
                    full_response += chunk
                    yield chunk
            else:
                # No tool calls — direct response already in hand; yield as one chunk
                direct = assistant_msg.get('content', '') or "I'm sorry, I didn't receive a response. Please try again."
                full_response = direct
                yield direct

        except Exception as e:
            logger.error("process_message_stream error: %s", e, exc_info=True)
            err_msg = "I'm sorry, I encountered an error processing your message. Please try again."
            full_response = err_msg
            yield err_msg
        finally:
            if full_response:
                try:
                    if thread_id:
                        self._save_to_thread(user_id, thread_id, message, full_response)
                    else:
                        self._save_conversation(user_id, message, full_response)
                except Exception as e:
                    logger.warning("Failed to save streamed conversation: %s", e)

    def generate_stock_analysis(self, symbol: str, price_data: dict, news: list) -> dict:
        """Generate AI analysis for stock movement - separate from chat to avoid conversation pollution"""
        try:
            logger.info(f"Generating AI analysis for {symbol}")

            # Check if Grok API key is available
            if not self.xai_api_key:
                logger.error("XAI_API_KEY not configured for stock analysis")
                return {
                    "success": False,
                    "error": "AI service unavailable"
                }

            # Extract price information
            price = price_data.get('price', 0)
            percent_change = price_data.get('priceChangePercent', price_data.get('changePercent', price_data.get('percentageChange', 0)))
            company_name = price_data.get('name', symbol)

            # Determine direction
            direction = "up" if percent_change >= 0 else "down"

            # Format news headlines
            news_headlines = ""
            if news:
                for i, article in enumerate(news[:5]):
                    title = article.get('title', '')
                    published = article.get('published_at', article.get('publishedAt', ''))
                    news_headlines += f"- {title} ({published})\n"
            else:
                news_headlines = "No recent news available"

            # Create the analysis prompt
            prompt = f"""You are a financial analyst. Analyze why {symbol} ({company_name}) stock moved {direction} {abs(percent_change):.2f}% today/this week.

Current Price: ${price:.2f}
Price Change: {percent_change:+.2f}%
Direction: {direction}

Recent News Headlines:
{news_headlines}

Provide a brief analysis (2-3 sentences) explaining the likely reasons for this movement. Focus on:
1. Any specific news that correlates with the movement
2. Sector/market trends if no specific news
3. Be honest if the reason is unclear

Format your response as JSON (and ONLY JSON, no other text):
{{
  "summary": "Brief 2-3 sentence explanation",
  "key_factors": ["Factor 1", "Factor 2"],
  "sentiment": "bullish|bearish|neutral",
  "confidence": "high|medium|low"
}}"""

            # Call Grok API
            logger.info(f"Calling Grok API for stock analysis of {symbol}")
            grok_data = self._call_grok_api(
                [{"role": "user", "content": prompt}],
                temperature=0.4,
                max_tokens=500
            )
            response_text = grok_data['choices'][0]['message'].get('content', '').strip()

            if not response_text:
                logger.error(f"No response text from Grok for {symbol}")
                return {
                    "success": False,
                    "error": "No response from AI"
                }

            # Parse JSON response
            try:
                # Clean up response text (remove markdown code blocks if present)
                clean_text = response_text.strip()
                if clean_text.startswith("```json"):
                    clean_text = clean_text[7:]
                if clean_text.startswith("```"):
                    clean_text = clean_text[3:]
                if clean_text.endswith("```"):
                    clean_text = clean_text[:-3]
                clean_text = clean_text.strip()

                analysis = json.loads(clean_text)
                logger.info(f"Successfully parsed AI analysis for {symbol}")

                return {
                    "success": True,
                    "analysis": analysis
                }
            except json.JSONDecodeError as e:
                logger.error(f"Failed to parse AI response as JSON for {symbol}: {e}")
                logger.error(f"Response text: {response_text}")
                # Return raw text as summary fallback
                return {
                    "success": True,
                    "analysis": {
                        "summary": response_text[:500],
                        "key_factors": [],
                        "sentiment": "neutral",
                        "confidence": "low"
                    }
                }

        except Exception as e:
            error_str = str(e)
            logger.error(f"Error generating stock analysis for {symbol}: {error_str}")

            # Check for quota errors
            if "429" in error_str or "quota" in error_str.lower():
                return {
                    "success": False,
                    "error": "AI quota exceeded, try again later"
                }

            return {
                "success": False,
                "error": "Analysis failed"
            }

    def generate_simple_response(self, prompt: str) -> str:
        """Generate a simple text response from a prompt - used for quick AI insights"""
        try:
            if not self.xai_api_key:
                logger.error("XAI_API_KEY not configured for simple response")
                return "AI service temporarily unavailable."

            logger.info("Generating simple Grok response")
            grok_data = self._call_grok_api(
                [{"role": "user", "content": prompt}],
                temperature=0.5,
                max_tokens=500
            )
            return grok_data['choices'][0]['message'].get('content', '').strip() or "Unable to generate insight."

        except Exception as e:
            logger.error(f"Error generating simple response: {e}")
            return "Unable to generate insight at this time."


# Global chat service instance
chat_service = ChatService()
