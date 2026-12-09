import xml.etree.ElementTree as ET
from contextlib import nullcontext
from time import monotonic

import httpx

from ..db import now_iso_utc
from ..models import FetchedItem, SourceFetchResult, SourcesFileConfig
from .hn import fetch_hn_items
from .rss import parse_rss_or_atom


def collect_sources(sources_cfg: SourcesFileConfig, *, client: httpx.Client | None = None
                    ) -> tuple[list[FetchedItem], list[SourceFetchResult]]:
    items, results = [], []
    fetched_at = now_iso_utc()
    with (nullcontext(client) if client is not None else httpx.Client()) as http:
        for source in sources_cfg.sources:
            if not source.enabled:
                continue
            started = monotonic()
            result = SourceFetchResult(source_id=source.id, source_name=source.name, ok=True)
            try:
                if source.adapter == 'hn':
                    batch, stale = fetch_hn_items(source, fetched_at=fetched_at, stale_days=sources_cfg.stale_days, client=http)
                else:
                    response = http.get(source.url, timeout=source.timeout_seconds, follow_redirects=True).raise_for_status()
                    batch, stale = parse_rss_or_atom(response.content, source=source, fetched_at=fetched_at, stale_days=sources_cfg.stale_days)
                items.extend(batch)
                result.fetched_count, result.kept_count, result.stale_filtered = len(batch) + stale, len(batch), stale
            except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                result.ok, result.error = False, str(exc)
            result.duration_ms = round((monotonic() - started) * 1000)
            results.append(result)
    return items, results
