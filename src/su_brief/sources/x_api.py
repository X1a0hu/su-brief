import os
import re
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

import httpx

from ..db import normalize_url, sha256_text
from ..models import FetchedItem, SourceConfig, find_project_root
from .x_oauth import get_valid_oauth_token, read_client_id


_ERRORS = {401: 'X API 鉴权失效', 402: 'X API 余额不足', 403: 'X API 权限不足', 429: 'X API 触发速率限制'}
_X_DOMAINS = ('x.com', 'twitter.com', 't.co')  # 同时涵盖 pic.x.com 和 pic.twitter.com。


def _tweet_links(tweet: dict) -> tuple[list[str], str | None]:
    links = []
    upstream = None
    for entry in (tweet.get('entities') or {}).get('urls', []):
        url = entry.get('expanded_url') or ''
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname or url in links:
            continue
        links.append(url)
        host = parts.hostname.rstrip('.')
        if upstream is None and not any(host == domain or host.endswith('.' + domain) for domain in _X_DOMAINS):
            upstream = normalize_url(url)
    return links, upstream


def fetch_x_items(source: SourceConfig, *, fetched_at: str, stale_days: int,
                  client: httpx.Client, since_id: str | None = None) -> tuple[list[FetchedItem], int, str | None]:
    options = source.options
    feed_type = options.get('feed_type', 'list')
    base = (source.url or 'https://api.x.com/2').rstrip('/')
    auth = options.get('auth', 'bearer')
    user_id = options.get('user_id')
    oauth_token = None
    if auth == 'oauth2':
        load_token = partial(get_valid_oauth_token, find_project_root() / options.get('token_file', 'data/x_oauth.json'),
                             client=client, client_id=read_client_id(options.get('client_id_env', 'X_CLIENT_ID')),
                             client_secret=os.environ.get(options.get('client_secret_env', 'X_CLIENT_SECRET')) or None,
                             token_url=options.get('token_url') or f'{base}/oauth2/token')
        oauth_token = load_token()
        token = oauth_token.access_token
        user_id = user_id or oauth_token.user_id
    elif auth == 'bearer':
        token_env = options.get('token_env', 'X_BEARER_TOKEN')
        token = os.environ.get(token_env, '').strip()
        if not token:
            raise ValueError(f'缺少环境变量 {token_env}')
        if not all('!' <= ch <= '~' for ch in token):
            raise ValueError(f'环境变量 {token_env} 的 Token 格式无效')
    else:
        raise ValueError('X auth 必须为 bearer 或 oauth2')

    if feed_type == 'list':
        if not options.get('list_id'):
            raise ValueError('X List 缺少 list_id')
        endpoint = f"{base}/lists/{options['list_id']}/tweets"
    elif feed_type in ('timeline', 'bookmarks'):
        if not user_id:
            raise ValueError(f'X {feed_type} 缺少 user_id')
        path = 'timelines/reverse_chronological' if feed_type == 'timeline' else 'bookmarks'
        endpoint = f'{base}/users/{user_id}/{path}'
    else:
        raise ValueError('X feed_type 必须为 list、timeline 或 bookmarks')

    params = {'max_results': max(5, min(int(source.max_items), 100)), 'expansions': 'author_id',
              'tweet.fields': 'created_at,entities,public_metrics,note_tweet,referenced_tweets',
              'user.fields': 'username,name'}
    if feed_type != 'bookmarks' and since_id:
        params['since_id'] = since_id
    excluded = []
    if options.get('exclude_retweets', True):
        excluded.append('retweets')
    if options.get('exclude_replies', True):
        excluded.append('replies')
    if feed_type == 'timeline' and excluded:
        params['exclude'] = ','.join(excluded)

    def request_page(bearer: str) -> httpx.Response:
        try:
            return client.get(endpoint, params=params, headers={'Authorization': f'Bearer {bearer}'},
                              timeout=source.timeout_seconds)
        except (httpx.HTTPError, httpx.InvalidURL):
            raise ValueError('X API 请求失败，请检查网络和接口地址') from None

    response = request_page(token)
    if response.status_code == 401 and oauth_token and oauth_token.refresh_token:
        response = request_page(load_token(force_refresh=True).access_token)
    if not response.is_success:
        raise ValueError(_ERRORS.get(response.status_code, f'X API 请求失败（HTTP {response.status_code}）'))
    try:
        payload = response.json()
    except ValueError:
        raise ValueError('X API 响应格式错误') from None
    if not isinstance(payload, dict) or not isinstance(payload.get('data', []), list):
        raise ValueError('X API 响应格式错误')
    authors = {u['id']: u for u in payload.get('includes', {}).get('users', [])}
    next_cursor = None
    if feed_type != 'bookmarks':
        newest = payload.get('meta', {}).get('newest_id')
        data_ids = (t.get('id') for t in payload.get('data', []) if isinstance(t, dict))
        candidates = [v for v in (since_id, newest, *data_ids) if isinstance(v, str) and v.isascii() and v.isdecimal()]
        next_cursor = max(candidates, key=int, default=None)

    cutoff = datetime.fromisoformat(fetched_at) - timedelta(days=stale_days)
    items, stale = [], 0
    for tweet in payload.get('data', []):
        refs = {ref.get('type') for ref in tweet.get('referenced_tweets', [])}
        if ('retweets' in excluded and 'retweeted' in refs) or ('replies' in excluded and 'replied_to' in refs):
            continue
        try:
            published = datetime.fromisoformat(tweet.get('created_at') or '')
        except (ValueError, TypeError):
            published = None
        if published:
            published = published.astimezone(UTC) if published.tzinfo else published.replace(tzinfo=UTC)
            if published < cutoff:
                stale += 1
                continue
        if len(items) >= source.max_items:
            continue
        tweet_id = str(tweet['id'])
        username = authors.get(tweet.get('author_id'), {}).get('username') or ''
        url = f'https://x.com/{username or "i/web"}/status/{tweet_id}'
        text = (tweet.get('note_tweet') or {}).get('text') or tweet.get('text') or ''
        first_line = text.strip().partition('\n')[0]
        headline = re.sub(r'(?<!\S)https?://t\.co/[A-Za-z0-9]+\b', '', first_line).strip()[:80]
        title = f'@{username}: {headline}' if username else headline
        links, upstream = _tweet_links(tweet)
        items.append(FetchedItem(source_id=source.id, source_name=source.name, domain=source.domain,
            external_id=tweet_id, title=title, raw_url=url, canonical_url=url, upstream_url=upstream,
            fetched_at=fetched_at, published_at=published.isoformat(timespec='seconds') if published else None,
            excerpt=text[:320], body_text=text, content_hash=sha256_text(f'{title}\n{text}'), outbound_links=links,
            metrics={**(tweet.get('public_metrics') or {}), 'author': username}, visibility=source.effective_visibility))
    return items, stale, next_cursor
