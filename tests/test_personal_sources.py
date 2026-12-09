"""个人订阅、游标和公开导出的离线回归用例。"""

import re
from email.message import EmailMessage

import httpx
import pytest

from su_brief import pipeline
from su_brief.export import export_public_site
from su_brief.models import SourceConfig, SourceFetchResult, load_sources_config
from su_brief.sources.imap_mail import fetch_imap_items, parse_email_bytes
from su_brief.sources.x_api import fetch_x_items
from test_su_brief import DAY, STAMP, article, db, offline, replay, settings, web


def test_local_source_overrides(tmp_path):
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'sources.toml').write_text('''no_fetch_domains = ["base", "both"]
[[sources]]
id = "news"
name = "RSS"
adapter = "rss"
''', encoding='utf-8')
    (config / 'sources.local.toml').write_text('''no_fetch_domains = ["both", "local"]
[[sources]]
id = "news"
name = "邮件"
adapter = "imap"
[[sources]]
id = "following"
name = "关注流"
adapter = "x"
''', encoding='utf-8')
    merged = load_sources_config(tmp_path)
    assert [(s.id, s.name, s.effective_visibility) for s in merged.sources] == [
        ('news', '邮件', 'private'), ('following', '关注流', 'private')]
    assert merged.no_fetch_domains == ['base', 'both', 'local']
    base = load_sources_config(tmp_path, include_local=False)
    assert [(s.id, s.adapter) for s in base.sources] == [('news', 'rss')]
    assert base.no_fetch_domains == ['base', 'both']


def test_cursor_migration_and_public_rediscovery(db):
    assert db.conn.execute('SELECT 1 FROM schema_migrations WHERE version=?', ('002_source_cursors.sql',)).fetchone()
    assert db.get_source_cursors() == {}
    for sid, value in [('x', '99'), ('second', '1'), ('x', '100')]:
        db.set_source_cursor(sid, value)
    db.init_schema()
    assert db.get_source_cursors() == {'x': '100', 'second': '1'}

    public = article('same')
    private = public.model_copy(update={'source_id': 'imap', 'source_name': '邮箱', 'visibility': 'private'})
    version, _, _ = db.record_fetched_item(private)
    visibility = 'SELECT visibility FROM evidence_versions WHERE id=?'
    assert db.conn.execute(visibility, (version,)).fetchone()[0] == 'private'
    assert db.record_fetched_item(public) == (version, False, True)
    db.record_fetched_item(private)
    assert db.conn.execute(visibility, (version,)).fetchone()[0] == 'public'
    eid, _, _ = db.upsert_event_for_evidence(canonical_key=public.canonical_url, title=public.title,
        primary_domain=public.domain, topic_id=None, evidence_version_id=version, role='primary', seen_at=STAMP)
    assert [r['source_id'] for r in db.get_event_detail(eid, include_private=False)['discoveries']] == [public.source_id]


def test_cursor_is_committed_only_after_ingestion(settings, db, tmp_path, monkeypatch):
    db.set_source_cursor('x', '10')

    def collect(config, *, cursors, on_cursor):
        assert cursors == {'x': '10'}
        on_cursor('x', '12')
        return [article('one'), article('two')], [SourceFetchResult(source_id='x', source_name='X', ok=True)]

    def fail(self, item):
        if item.title == 'two':
            raise RuntimeError('模拟写入失败')
        return record(self, item)

    monkeypatch.setattr(pipeline, 'collect_sources', collect)
    record = pipeline.Database.record_fetched_item
    options = dict(issue_date=DAY, use_llm=False, save_snapshot_dir=tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(pipeline.Database, 'record_fetched_item', fail)
        with pytest.raises(RuntimeError, match='模拟写入失败'):
            pipeline.run_daily_pipeline(settings, **options)
    assert db.get_source_cursors() == {'x': '10'}
    pipeline.run_daily_pipeline(settings, **options)
    assert db.get_source_cursors() == {'x': '12'}


def mail_source(**options):
    return SourceConfig(id='mail', name='论坛', adapter='imap', max_items=2, options={
        'host': 'imap.example', 'username_env': 'TEST_SU_IMAP_USER', 'password_env': 'TEST_SU_IMAP_PASS', **options})


def email_bytes(subject='论坛摘要', sender='digest@linux.do', date=None, html=None):
    msg = EmailMessage()
    msg['From'], msg['Subject'] = sender, subject
    if date:
        msg['Date'] = date
    msg.set_content('普通邮件正文')
    if html:
        msg.add_alternative(html, subtype='html')
    return msg.as_bytes()


def test_mail_headers_filters_and_digest():
    source = mail_source(sender_contains=['linux.do'], subject_contains=['摘要'], split_digest_links=True)

    def parse(**kwargs):
        return parse_email_bytes(email_bytes(**kwargs), source=source, fetched_at=STAMP, stale_days=7, uid='9')

    [whole], _ = parse()
    assert whole.title == '论坛摘要' and whole.published_at is None
    assert '普通邮件正文' in whole.body_text and whole.visibility == 'private'
    assert not parse(sender='test@example.com')[0]
    assert not parse(subject='随笔')[0]
    assert parse(date='Tue, 03 Mar 2026 12:00:00 +0000') == ([], 1)
    links = [('一个技术话题', 'https://linux.do/t/agent/101'), ('另一个技术话题', 'https://linux.do/t/model/102'),
             ('阅读更多', 'https://linux.do/t/more/103'), ('取消订阅', 'https://linux.do/t/unsubscribe/104')]
    items, _ = parse(html=''.join(f'<p><a href="{url}">{title}</a></p>' for title, url in links))
    assert {(item.title, item.canonical_url) for item in items} == {
        ('一个技术话题', 'https://linux.do/t/topic/101'),
        ('另一个技术话题', 'https://linux.do/t/topic/102'),
    }
    assert {item.raw_url for item in items} == {url for _, url in links[:2]}


def test_imap_fetch_readonly_latest(monkeypatch):
    calls = []

    class Mailbox:
        def login(self, user, password):
            return 'OK', []

        def select(self, folder='INBOX', readonly=False):
            assert readonly is True
            calls.append('select')
            return 'OK', [b'4']

        def search(self, *criteria):
            return 'OK', [b'1 2 3 4']

        def fetch(self, uid, spec):
            uid = uid.decode() if isinstance(uid, bytes) else str(uid)
            calls.append(uid)
            return 'OK', [(b'RFC822', email_bytes(subject=f'邮件 {uid}')), b')']

        def uid(self, operation, *args):
            return getattr(self, operation.lower())(*args)

        def logout(self):
            return 'BYE', []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.logout()

    source = mail_source()
    monkeypatch.setenv('TEST_SU_IMAP_USER', 'test@example.com')
    monkeypatch.delenv('TEST_SU_IMAP_PASS', raising=False)
    kwargs = dict(fetched_at=STAMP, stale_days=7, imap_factory=lambda *args, **kw: Mailbox())
    with pytest.raises(ValueError, match=r'[\u4e00-\u9fff]'):
        fetch_imap_items(source, **kwargs)
    monkeypatch.setenv('TEST_SU_IMAP_PASS', 'offline-password')
    items, _ = fetch_imap_items(source, **kwargs)
    assert calls[0] == 'select' and sorted(calls[1:]) == ['3', '4']
    assert {item.title for item in items} == {'邮件 3', '邮件 4'}


def x_source(feed):
    return SourceConfig(id='x', name='X', adapter='x', url='https://api.x.com/2', options={
        'feed_type': feed, 'list_id': '51', 'user_id': '52', 'token_env': 'TEST_SU_X_TOKEN',
        'exclude_retweets': True, 'exclude_replies': True})


@pytest.mark.parametrize('feed,path,since', [
    ('list', '/2/lists/51/tweets', None), ('list', '/2/lists/51/tweets', '9'),
    ('timeline', '/2/users/52/timelines/reverse_chronological', '9'), ('bookmarks', '/2/users/52/bookmarks', '9')])
def test_x_feeds_and_cursors(monkeypatch, feed, path, since):
    monkeypatch.setenv('TEST_SU_X_TOKEN', 'test-only')
    article_url = 'https://blog.example/article'
    tweet = {'id': '99', 'text': '短推', 'author_id': '47', 'note_tweet': {'text': '完整的长推文'},
             'entities': {'urls': [{'url': 'https://t.co/link', 'expanded_url': url} for url in
                                   ('https://x.com/u/status/1', 'https://t.co/self', article_url)]}}

    def respond(request):
        assert request.url.path == path
        assert request.url.params.get('since_id') == (None if feed == 'bookmarks' else since)
        if feed == 'timeline':
            assert set(request.url.params['exclude'].split(',')) == {'retweets', 'replies'}
        data = [tweet]
        if feed == 'list':
            data.extend({'id': key, 'text': '不应入选', 'referenced_tweets': [{'type': kind, 'id': '1'}]}
                        for key, kind in [('101', 'retweeted'), ('100', 'replied_to')])
        return httpx.Response(200, json={'data': data, 'includes': {'users': [{'id': '47', 'username': 'reader'}]}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        [item], _, cursor = fetch_x_items(x_source(feed), fetched_at=STAMP, stale_days=7, client=client, since_id=since)
    assert '完整的长推文' in item.body_text and item.upstream_url == article_url
    assert item.visibility == 'private'
    assert cursor == {'list': '101', 'timeline': '99', 'bookmarks': None}[feed]


@pytest.mark.parametrize('status', [401, 402, 429])
def test_x_errors_do_not_expose_token(monkeypatch, status):
    token = 'offline-test-bearer-value'
    monkeypatch.setenv('TEST_SU_X_TOKEN', token)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, text=token))) as client:
        with pytest.raises(ValueError) as error:
            fetch_x_items(x_source('list'), fetched_at=STAMP, stale_days=7, client=client)
    assert re.search(r'[\u4e00-\u9fff]', str(error.value)) and token not in str(error.value)


@pytest.mark.parametrize('mode', ['html', 'spa'])
def test_private_and_mixed_events(settings, web, tmp_path, mode):
    blog = article('public-article', 'agent public announcement')
    standalone = article('standalone-article', 'sqlite')
    mail = article('private-mail-title', 'Agent is not supported. privacy private-mail-body', source='mail').model_copy(
        update={'visibility': 'private'})
    reply = article('private-mail-reply', 'Agent is supported.', source='mail-reply', upstream=mail.canonical_url).model_copy(
        update={'visibility': 'private'})
    tweet = article('private-tweet-title', 'agent private-tweet-body with a reaction', source='x',
                    upstream=blog.canonical_url).model_copy(update={'visibility': 'private'})
    issue = replay(settings, [tweet, blog, mail, reply, standalone])
    personal = web.get('/api/issues/latest/bundle').json()['issue']
    assert personal == issue.model_dump(mode='json')
    private, *remaining = issue.items
    assert len(remaining) == 2
    mixed = next(c for c in remaining if len(c.evidence_refs) == 2)
    assert {r.url for r in mixed.evidence_refs} == {blog.canonical_url, tweet.canonical_url}
    assert private.title == mail.title and private.evidence_refs[0].visibility == 'private'
    hidden = [private.event_id, mail.title, mail.body_text, mail.canonical_url, reply.title, reply.canonical_url, tweet.title, tweet.body_text,
              tweet.canonical_url, *(r.evidence_id for c in issue.items for r in c.evidence_refs if r.visibility == 'private')]
    expected_counts = {b: sum(c.bucket == b for c in remaining) for b in ('core', 'explore', 'contrast')}
    for endpoint in ('/api/issues/latest', '/feed.json', '/llms.txt'):
        response = web.get(endpoint)
        assert response.is_success and blog.title in response.text and standalone.title in response.text
        assert all(secret not in response.text for secret in hidden)
        if endpoint.endswith('.txt'):
            continue
        payload = response.json()
        assert [c['event_id'] for c in payload['items']] == [c.event_id for c in remaining]
        assert [c['slot'] for c in payload['items']] == [1, 2] and payload['bucket_counts'] == expected_counts
        card = next(c for c in payload['items'] if c['event_id'] == mixed.event_id)
        assert [r['url'] for r in card['evidence_refs']] == [blog.canonical_url]

    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'index.html').write_text('<html><head></head><body></body></html>', encoding='utf-8')
    site = tmp_path / 'site'
    (site / 'events').mkdir(parents=True)
    (site / 'events' / f'{private.event_id}.json').write_text(mail.body_text, encoding='utf-8')
    result = export_public_site(settings, site, format=mode, frontend_dist=dist)
    assert result['cards'] == 2
    assert {p.stem for p in (site / 'events').iterdir()} == {c.event_id for c in remaining}
    for path in site.rglob('*'):
        if path.is_file():
            text = path.read_text(encoding='utf-8')
            assert all(secret not in text for secret in hidden), path
