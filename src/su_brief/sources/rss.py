from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..db import normalize_url, sha256_text
from ..models import FetchedItem, SourceConfig


class _FeedHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.text = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden = True
        if tag in ('p', 'br', 'li', 'div'):
            self.text.append(' ')
        if tag == 'a' and len(self.links) < 20:
            href = (dict(attrs).get('href') or '').strip()
            if href.lower().startswith(('http://', 'https://')) and href not in self.links:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = False
        if tag in ('p', 'li', 'div'):
            self.text.append(' ')

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def extract_outbound_links(html_text: str) -> list[str]:
    parser = _FeedHTML()
    parser.feed(html_text)
    parser.close()
    return parser.links


def strip_html(html_text: str) -> str:
    parser = _FeedHTML()
    parser.feed(html_text)
    parser.close()
    return ' '.join(''.join(parser.text).split())


def _published(raw: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(raw.strip())
    except ValueError:
        try:
            value = parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)


def _content(element):
    if element is None:
        return ''
    # Atom type="xhtml" uses real, namespaced elements rather than escaped HTML.
    if len(element):
        for node in element.iter():
            node.tag = node.tag.rsplit('}', 1)[-1]
        return (element.text or '') + ''.join(ET.tostring(child, encoding='unicode', method='html') for child in element)
    return element.text or ''


def parse_rss_or_atom(xml_bytes: bytes, *, source: SourceConfig, fetched_at: str,
                      stale_days: int) -> tuple[list[FetchedItem], int]:
    root = ET.fromstring(xml_bytes)
    atom = '{http://www.w3.org/2005/Atom}'
    is_atom = root.tag == atom + 'feed'
    if not is_atom and root.find('channel') is None:
        raise ValueError('无法识别 RSS 或 Atom feed')
    entries = root.findall(atom + 'entry' if is_atom else './channel/item')
    cutoff = datetime.fromisoformat(fetched_at) - timedelta(days=stale_days)
    items, stale = [], 0
    for entry in entries[:source.max_items]:
        if is_atom:
            url = next((el.get('href') for el in entry.findall(atom + 'link')
                        if el.get('rel', 'alternate') == 'alternate' and el.get('href')), '')
            external = entry.findtext(atom + 'id')
            raw_date = entry.findtext(atom + 'published') or entry.findtext(atom + 'updated')
            summary = _content(entry.find(atom + 'summary'))
            content = _content(entry.find(atom + 'content'))
        else:
            external = entry.findtext('guid')
            url = entry.findtext('link') or (external if (external or '').startswith(('http://', 'https://')) else '')
            raw_date = entry.findtext('pubDate') or entry.findtext('{http://purl.org/dc/elements/1.1/}date')
            summary = _content(entry.find('description'))
            content = _content(entry.find('{http://purl.org/rss/1.0/modules/content/}encoded'))
        if not url:
            continue
        url = urljoin(source.url, url.strip())
        if urlsplit(url).scheme not in ('http', 'https'):
            continue
        published = _published(raw_date or '')
        if published and published < cutoff:
            stale += 1
            continue
        links = extract_outbound_links(content + '\n' + summary)
        title = strip_html(entry.findtext((atom if is_atom else '') + 'title') or '')
        body = strip_html(content or summary)
        excerpt = (strip_html(summary) or body)[:600]
        items.append(FetchedItem(source_id=source.id, source_name=source.name, domain=source.domain,
            external_id=external or url, title=title or url, raw_url=url, canonical_url=normalize_url(url),
            fetched_at=fetched_at, published_at=published.isoformat(timespec='seconds') if published else None,
            excerpt=excerpt, body_text=body, content_hash=sha256_text('\n'.join((title, excerpt, body))), outbound_links=links))
    return items, stale
