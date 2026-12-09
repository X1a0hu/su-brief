from datetime import UTC, datetime, timedelta

import httpx

from ..db import normalize_url, sha256_text
from ..models import FetchedItem, SourceConfig
from .rss import extract_outbound_links, strip_html


def fetch_hn_items(source: SourceConfig, *, fetched_at: str, stale_days: int,
                   client: httpx.Client) -> tuple[list[FetchedItem], int]:
    base = source.url.rstrip('/')
    options = dict(timeout=source.timeout_seconds, follow_redirects=True)
    ids = client.get(f'{base}/topstories.json', **options).raise_for_status().json()
    if not isinstance(ids, list):
        raise ValueError('HN topstories 响应格式错误')
    cutoff = datetime.fromisoformat(fetched_at) - timedelta(days=stale_days)
    items, stale = [], 0
    for story_id in ids[:source.max_items]:
        story = client.get(f'{base}/item/{story_id}.json', **options).raise_for_status().json()
        if story is None:
            continue
        if not isinstance(story, dict):
            raise ValueError(f'HN 条目 {story_id} 响应格式错误')
        if story.get('deleted') or story.get('dead') or not story.get('title'):
            continue
        published = datetime.fromtimestamp(story['time'], UTC) if isinstance(story.get('time'), (float, int)) else None
        if published and published < cutoff:
            stale += 1
            continue
        discussion = f'https://news.ycombinator.com/item?id={story_id}'
        original = story.get('url')
        upstream = normalize_url(original) if original else None
        raw_html = story.get('text') or ''
        title, body = strip_html(story['title']), strip_html(raw_html)
        excerpt = (body or title)[:600]
        links = list(dict.fromkeys(filter(None, [original, discussion, *extract_outbound_links(raw_html)])))
        items.append(FetchedItem(source_id=source.id, source_name=source.name, domain=source.domain,
            external_id=str(story_id), raw_url=discussion, canonical_url=upstream or discussion, upstream_url=upstream,
            title=title, excerpt=excerpt, body_text=body, fetched_at=fetched_at,
            published_at=published.isoformat(timespec='seconds') if published else None,
            content_hash=sha256_text('\n'.join((title, excerpt, body))), outbound_links=links,
            metrics=dict(score=story.get('score', 0), descendants=story.get('descendants', 0), by=story.get('by'), hn_url=discussion)))
    return items, stale
