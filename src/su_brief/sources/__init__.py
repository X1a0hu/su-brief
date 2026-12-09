import imaplib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from contextlib import nullcontext
from time import monotonic

import httpx

from ..db import now_iso_utc
from ..models import FetchedItem, SourceFetchResult, SourcesFileConfig
from .hn import fetch_hn_items
from .imap_mail import fetch_imap_items
from .rss import parse_rss_or_atom
from .x_api import fetch_x_items


def collect_sources(
    sources_cfg: SourcesFileConfig, *, client: httpx.Client | None = None,
    cursors: dict[str, str] | None = None, on_cursor: Callable[[str, str], None] | None = None,
) -> tuple[list[FetchedItem], list[SourceFetchResult]]:
    items, results = [], []
    fetched_at = now_iso_utc()
    with (nullcontext(client) if client is not None else httpx.Client()) as http:
        for source in sources_cfg.sources:
            if not source.enabled:
                continue
            started = monotonic()
            result = SourceFetchResult(
                source_id=source.id, source_name=source.name, ok=True, visibility=source.effective_visibility
            )
            try:
                if source.adapter == 'hn':
                    batch, stale = fetch_hn_items(source, fetched_at=fetched_at, stale_days=sources_cfg.stale_days, client=http)
                elif source.adapter == 'rss':
                    response = http.get(source.url, timeout=source.timeout_seconds, follow_redirects=True).raise_for_status()
                    batch, stale = parse_rss_or_atom(response.content, source=source, fetched_at=fetched_at, stale_days=sources_cfg.stale_days)
                elif source.adapter == 'imap':
                    batch, stale = fetch_imap_items(source, fetched_at=fetched_at, stale_days=sources_cfg.stale_days)
                else:  # x
                    since_id = (cursors or {}).get(source.id)
                    batch, stale, next_cursor = fetch_x_items(source, fetched_at=fetched_at,
                        stale_days=sources_cfg.stale_days, client=http, since_id=since_id)
                    if on_cursor is not None and next_cursor and next_cursor != since_id:
                        on_cursor(source.id, next_cursor)
                if source.adapter in ('rss', 'hn') and source.effective_visibility == 'private':
                    for item in batch:
                        item.visibility = 'private'
                items.extend(batch)
                result.fetched_count, result.kept_count, result.stale_filtered = len(batch) + stale, len(batch), stale
            except (httpx.HTTPError, ET.ParseError, ValueError, imaplib.IMAP4.error, OSError) as exc:
                result.ok, result.error = False, str(exc)
            result.duration_ms = round((monotonic() - started) * 1000)
            results.append(result)
    return items, results
