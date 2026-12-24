import logging
from urllib.parse import quote_plus

from flask import Blueprint, request, jsonify

from app.config import Config
from app.utils.rate_limit import rate_limit, TTLCache, CacheBusy

logger = logging.getLogger(__name__)

youtube_bp = Blueprint('youtube', __name__, url_prefix='/api/youtube')

_MAX_QUERY_LENGTH = 150

# Each search costs 100 of the 10,000 daily quota units, so keep results for hours
_search_cache = TTLCache(ttl=6 * 3600, max_entries=500, failure_ttl=300, wait_timeout=15)


def _fetch_videos(query, max_results):
    """Call the YouTube API. Returns a list of videos, or None on failure."""
    import requests as http_requests

    try:
        response = http_requests.get(
            'https://www.googleapis.com/youtube/v3/search',
            params={
                'part': 'snippet',
                'q': query,
                'type': 'video',
                'maxResults': max_results,
                'order': 'relevance',
                'safeSearch': 'moderate'
            },
            # In a header so the key never appears in URLs, logs or error text
            headers={'X-Goog-Api-Key': Config.YOUTUBE_API_KEY},
            timeout=10,
        )

        if response.status_code != 200:
            logger.error("YouTube API error: status %s", response.status_code)
            return None

        videos = []
        for item in response.json().get('items', []):
            video_id = item.get('id', {}).get('videoId')
            snippet = item.get('snippet', {})

            if video_id:
                videos.append({
                    'id': video_id,
                    'title': snippet.get('title', ''),
                    'description': snippet.get('description', ''),
                    'thumbnail': snippet.get('thumbnails', {}).get('medium', {}).get('url',
                                 snippet.get('thumbnails', {}).get('default', {}).get('url', '')),
                    'channel': snippet.get('channelTitle', ''),
                    'published_at': snippet.get('publishedAt', ''),
                    'url': f'https://www.youtube.com/watch?v={video_id}'
                })
        return videos

    except Exception as e:
        # Type only: request exceptions can quote the request, including headers
        logger.error("YouTube search error: %s", type(e).__name__)
        return None


@youtube_bp.route('/search', methods=['GET'])
@rate_limit('youtube-search', 20)
def youtube_search():
    """Search YouTube for videos about a person (CEO)"""
    query = ' '.join(request.args.get('q', '').split())[:_MAX_QUERY_LENGTH]
    max_results = max(1, min(request.args.get('max_results', 5, type=int), 10))

    if not query:
        return jsonify({'error': 'Query parameter "q" is required'}), 400

    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"

    if not Config.YOUTUBE_API_KEY:
        return jsonify({
            'videos': [],
            'search_url': search_url,
            'message': 'YouTube API key not configured. Use search_url to open YouTube search.'
        })

    try:
        videos = _search_cache.get_or_load(
            (query.lower(), max_results), lambda: _fetch_videos(query, max_results))
    except CacheBusy:
        videos = None

    if videos is None:
        return jsonify({
            'videos': [],
            'search_url': search_url,
            'message': 'YouTube API request failed. Use search_url to open YouTube search.'
        })

    return jsonify({'videos': videos, 'search_url': search_url, 'query': query})
