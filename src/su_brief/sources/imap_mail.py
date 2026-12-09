import email
import hashlib
import imaplib
import os
import re
from contextlib import suppress
from datetime import datetime, timedelta
from email import policy
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

from ..db import sha256_text
from ..models import FetchedItem, SourceConfig
from .rss import _published, extract_outbound_links, strip_html


_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
_BUTTONS = {'阅读更多', '查看更多', '查看话题', '取消订阅', '回复', 'read more', 'view topic', 'unsubscribe', 'reply'}
_TOPIC = re.compile(r'/t/(?:[^/]+/)?([0-9]+)(?:/[0-9]+)?/?$')


class _DigestHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = []
        self.block = []
        self.href = ''
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag in ('td', 'p', 'div', 'li'):
            self.block = []
        if tag == 'a':
            self.href = (dict(attrs).get('href') or '').strip()
            self.label = []
        if tag == 'br':
            self.handle_data(' ')

    def handle_data(self, data):
        self.block.append(data)
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href:
            self.anchors.append((self.href, ' '.join(''.join(self.label).split()), self.block))
            self.href = ''
        if tag in ('td', 'p', 'div', 'li'):
            self.block = []


def _digest_topics(html: str):
    parser = _DigestHTML()
    parser.feed(html)
    parser.close()
    seen = set()
    for href, title, block in parser.anchors:
        if len(title) < 4 or title.casefold().strip(' →»›…!.。') in _BUTTONS:
            continue
        url = urlsplit(href)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username is not None:
            continue
        # /t/123/4 中 123 为话题号，4 为楼层号。
        match = re.fullmatch(r'/t/([0-9]+)(?:/[0-9]+)?/?', url.path) or _TOPIC.fullmatch(url.path)
        if not match:
            continue
        topic_id = match[1]
        host = url.netloc.lower()
        if (host, topic_id) in seen:
            continue
        seen.add((host, topic_id))
        context = ' '.join(''.join(block).split())
        yield topic_id, href, f'https://{host}/t/topic/{topic_id}', title, context


def parse_email_bytes(raw_bytes: bytes, *, source: SourceConfig, fetched_at: str,
                      stale_days: int, uid: str = '') -> tuple[list[FetchedItem], int]:
    message = email.message_from_bytes(raw_bytes, policy=policy.default)
    sender = str(message.get('From', ''))
    subject = str(message.get('Subject', ''))
    for option, header in [('sender_contains', sender), ('subject_contains', subject)]:
        needles = source.options.get(option)
        if needles and not any(s.casefold() in header.casefold() for s in needles):
            return [], 0

    published = _published(str(message.get('Date', '')))
    if published and published < datetime.fromisoformat(fetched_at) - timedelta(days=stale_days):
        return [], 1
    message_id = str(message.get('Message-ID', '')).strip()
    msg_key = sha256_text(message_id) if message_id else uid or hashlib.sha256(raw_bytes).hexdigest()
    common = dict(source_id=source.id, source_name=source.name, domain=source.domain,
                  fetched_at=fetched_at, published_at=published.isoformat(timespec='seconds') if published else None,
                  visibility=source.effective_visibility)

    part = message.get_body(preferencelist=('html', 'plain'))
    text = ''
    if part is not None:
        try:
            text = part.get_content(errors='replace')
        except LookupError:  # 未知字符集仍保留可解码的正文。
            text = (part.get_payload(decode=True) or b'').decode('utf-8', errors='replace')
    if part is not None and part.get_content_type() == 'text/html':
        html = text
        links = extract_outbound_links(html)
        text = strip_html(html)
        if source.options.get('split_digest_links'):
            items = []
            for topic_id, raw_url, canonical, title, context in _digest_topics(html):
                body = (context if context and context != title else f'来自邮件《{subject}》：{title}')[:4000]
                items.append(FetchedItem(**common, external_id=f'{msg_key}:t:{topic_id}', title=title,
                    raw_url=raw_url, canonical_url=canonical, upstream_url=canonical, excerpt=body[:320],
                    body_text=body, outbound_links=[raw_url], content_hash=sha256_text(f'{title}\n{body}'),
                    metrics={'from': sender, 'email_subject': subject, 'digest': True}))
            if items:
                return items, 0
    else:
        links = list(dict.fromkeys(u.rstrip('.,;:!?)]}。，；！？）') for u in re.findall(r'''https?://[^\s<>"']+''', text)))

    canonical = f'imap://{source.id}/{msg_key}'
    upstream = links[0] if links else None
    return [FetchedItem(**common, external_id=msg_key, title=subject or '（无主题）',
        raw_url=upstream or canonical, canonical_url=canonical, upstream_url=upstream, excerpt=text[:320],
        body_text=text[:8000], outbound_links=links, content_hash=sha256_text(f'{subject}\n{text}'),
        metrics={'from': sender, 'email_subject': subject})], 0


def fetch_imap_items(source: SourceConfig, *, fetched_at: str, stale_days: int,
                     imap_factory: Any = imaplib.IMAP4_SSL) -> tuple[list[FetchedItem], int]:
    options = source.options
    host = options.get('host', '').strip()
    if not host:
        raise ValueError('IMAP 缺少 host')
    user_env = options.get('username_env', 'IMAP_USERNAME')
    pwd_env = options.get('password_env', 'IMAP_PASSWORD')
    user = os.environ.get(user_env, '').strip()
    password = os.environ.get(pwd_env, '')
    if not user or not password.strip():
        raise ValueError(f'缺少环境变量 {user_env if not user else pwd_env}')
    since = datetime.fromisoformat(fetched_at) - timedelta(days=stale_days)
    since_str = f'{since.day:02d}-{_MONTHS[since.month - 1]}-{since.year:04d}'
    mailbox = imap_factory(host, int(options.get('port', 993)), timeout=source.timeout_seconds)
    items, stale = [], 0
    try:
        mailbox.login(user, password)
        status, _ = mailbox.select(options.get('folder', 'INBOX'), readonly=True)
        if status != 'OK':
            raise ValueError('IMAP 无法以只读方式打开文件夹')
        criteria = ['SINCE', since_str]
        senders = options.get('sender_contains') or []
        if len(senders) == 1 and isinstance(senders[0], str) and senders[0].isascii() and not any(c.isspace() for c in senders[0]):
            criteria.extend(['FROM', senders[0]])
        status, data = mailbox.uid('search', None, *criteria)
        if status != 'OK':
            raise ValueError('IMAP 搜索邮件失败')
        for uid in (data[0] or b'').split()[::-1][:max(0, source.max_items)]:
            status, records = mailbox.uid('fetch', uid, '(RFC822)')
            if status != 'OK':
                raise ValueError('IMAP 读取邮件失败')
            for record in records:
                if isinstance(record, tuple) and isinstance(record[1], bytes):
                    batch, expired = parse_email_bytes(record[1], source=source, fetched_at=fetched_at,
                                                       stale_days=stale_days, uid=uid.decode('ascii'))
                    items.extend(batch[:source.max_items - len(items)])
                    stale += expired
                    break
            if len(items) >= source.max_items:
                break
    except (imaplib.IMAP4.error, OSError, UnicodeError):
        # IMAP 服务器的错误文本可能回显登录参数。
        raise ValueError('IMAP 登录或读取失败，请检查凭据与连接') from None
    finally:
        with suppress(imaplib.IMAP4.error, OSError):
            mailbox.logout()
    return items, stale
