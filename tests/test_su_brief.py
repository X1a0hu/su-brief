"""溯的离线验收测试。快照、刊期和数据库均按用例隔离。"""
import base64
import hashlib
import hmac
import json
import socket
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from su_brief import cli, delivery, sources
from su_brief.db import Database
from su_brief.export import export_public_site
from su_brief.models import FeedbackRequest, FetchedItem, Settings, SnapshotFile, SourceConfig, SourcesFileConfig
from su_brief.pipeline import run_daily_pipeline
from su_brief.web import create_app

DAY = '2026-04-01'
STAMP = DAY + 'T12:00:00+00:00'
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('测试试图访问外网')

    # Windows asyncio uses a local socket pair to wake the TestClient event loop.
    original_connect = socket.socket.connect

    def connect_local(sock, address):
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return original_connect(sock, address)
        forbidden()

    monkeypatch.setattr(socket.socket, 'connect', connect_local)
    monkeypatch.setattr(socket.socket, 'connect_ex', forbidden)
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', forbidden)
    for module in ('db', 'pipeline', 'sources'):
        monkeypatch.setattr(f'su_brief.{module}.now_iso_utc', lambda: STAMP)


@pytest.fixture
def settings(tmp_path):
    return Settings(project_root=ROOT, db_path=tmp_path / 'test.db')


@pytest.fixture
def db(settings):
    with closing(Database(settings.db_path)) as database:
        database.init_schema()
        yield database


@pytest.fixture
def web(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def article(key, body='agent', *, source='desk', upstream=None, captured=STAMP):
    url = f'https://{source}.example/{key}'
    return FetchedItem(source_id=source, source_name=source, external_id=key, title=key,
                       raw_url=url, canonical_url=url, upstream_url=upstream, domain='tech',
                       body_text=body, excerpt=body, fetched_at=captured,
                       content_hash=hashlib.sha256((key + '\n' + body).encode()).hexdigest())


def replay(settings, items, day=DAY):
    snapshot = SnapshotFile(captured_at=STAMP, issue_date=day, items=items)
    path = settings.db_path.with_suffix('.json')
    path.write_text(snapshot.model_dump_json(), encoding='utf-8')
    issue, _, _ = run_daily_pipeline(settings, issue_date=day, replay_path=path, use_llm=False)
    return issue


@pytest.mark.parametrize('kind', ['rss', 'atom'])
def test_feed_body_links_unknown_date_and_stale_count(kind):
    link = 'https://paper.example/original'
    anchor = f'<a href="{link}">the paper</a>'
    if kind == 'rss':
        xml = f'''<rss version="2.0"><channel><item><link>/kept</link>
          <description><![CDATA[Read {anchor}]]></description></item>
          <item><link>/old</link><pubDate>Wed, 11 Mar 2026 12:00:00 GMT</pubDate></item></channel></rss>'''
    else:
        xml = f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="/kept"/>
          <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">Read {anchor}</div></content></entry>
          <entry><link href="/old"/><updated>2026-03-11T12:00:00Z</updated></entry></feed>'''
    source = SourceConfig(id=kind, name=kind, adapter='rss', url='https://desk.example/feed')
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=xml))
    with httpx.Client(transport=transport) as client:
        [item], [stats] = sources.collect_sources(SourcesFileConfig(sources=[source], stale_days=14), client=client)
    assert stats.ok and (stats.fetched_count, stats.kept_count, stats.stale_filtered) == (2, 1, 1)
    assert item.canonical_url == 'https://desk.example/kept' and item.published_at is None
    assert item.outbound_links == [link] and item.body_text == 'Read the paper'


def test_two_discovery_channels_share_a_version(settings, db):
    item = article('news')
    other = item.model_copy(update={'source_id': 'second', 'source_name': 'Second'})
    [card] = replay(settings, [item, other]).items
    detail = db.get_event_detail(card.event_id)
    [version] = detail['evidences']
    records = detail['discoveries']
    assert len(records) == 2
    assert {r['source_id'] for r in records} == {'desk', 'second'}
    assert {r['evidence_version_id'] for r in records} == {version['id']}


def test_reprints_share_an_upstream_origin(settings):
    copies = [article('coverage', f'agent report {source}', source=source, upstream='https://origin.example/news')
              for source in ('first', 'second', 'third')]
    [card] = replay(settings, copies).items
    assert len(card.evidence_refs) == card.discovery_count == 3
    assert card.independent_source_count == 1


def test_cooldown_and_versioned_reentry(settings, db):
    old = article('update')
    [first] = replay(settings, [old]).items
    assert replay(settings, [old], '2026-04-06').items == []
    changed = article('update', 'agent now handles retries', captured='2026-04-07T09:00:00+00:00')
    [again] = replay(settings, [changed], '2026-04-07').items
    assert again.event_id == first.event_id
    original, revision = db.get_event_detail(first.event_id)['evidences']
    assert original['id'] != revision['id'] and revision['role'] == 'revision'
    assert revision['body_text'] == changed.body_text and revision['id'] in again.whats_new
    assert db.get_issue(DAY).items == [first]


def test_quota_and_idempotent_replay(settings, db):
    material = [article(f'claim-{idx}', body, source=f'c{idx}-{tag}', upstream=f'https://origin.example/claim-{idx}')
                for idx in range(2) for tag, body in [('a', 'It is supported.'), ('b', 'It is not supported.')]]
    material += [article(f'entry-{i}', body, source=f's-{i}') for i, body in enumerate(
        ['privacy', 'governance', 'postmortem', 'indie',
         'agent', 'agent', 'agent', 'agent', 'sqlite', 'sqlite', 'sqlite', 'credits', 'credits', 'credits'])]
    issue = replay(settings, material)
    assert issue.status == 'replay' and not issue.is_short_issue
    assert issue.bucket_counts == {'contrast': 2, 'explore': 4, 'core': 10}
    assert len({c.event_id for c in issue.items}) == 16
    assert all(c.intended_bucket == c.bucket and not c.backfill_reason for c in issue.items)
    counts = db.get_counts()
    assert replay(settings, [article('unexpected')]) == issue
    assert db.get_counts() == counts and db.list_issue_dates() == [DAY]
    assert db.conn.execute('SELECT count(*) FROM brief_items').fetchone()[0] == 16


def test_short_issue_and_backfill(settings):
    issue = replay(settings, [article('only')])
    [card] = issue.items
    assert issue.is_short_issue and (card.intended_bucket, card.bucket) == ('contrast', 'core')
    assert card.backfill_reason and card.backfill_reason in issue.backfill_notes


@pytest.mark.parametrize(('host', 'platform'), [('xhslink.com', 'xiaohongshu'), ('x.com', 'x'),
                                                ('m.okjike.com', 'jike'), ('linux.do', 'linuxdo')])
def test_link_only_needs_context_offline(web, host, platform):
    response = web.post('/api/inbox', json={'raw_text': f'https://{host}/share/1'})
    assert response.status_code == 201
    assert (response.json()['platform_hint'], response.json()['status']) == (platform, 'needs_context')


def test_share_text_idempotency_and_append(web, db):
    url = 'https://xhslink.com/item'
    data = {'raw_text': f'实测笔记 {url} 复制本条信息，打开小红书查看'}
    headers = {'Idempotency-Key': 'share-1'}
    first = web.post('/api/inbox', json=data, headers=headers)
    retry = web.post('/api/inbox', json=data, headers=headers)
    item_id = first.json()['id']
    assert first.status_code == 201 and first.json()['created'] is True
    assert retry.status_code == 200 and retry.json()['created'] is False and retry.json()['id'] == item_id
    [saved] = db.list_inbox_items()
    assert (saved.source_url, saved.title_candidate, saved.status) == (url, '实测笔记', 'needs_context')
    appended = web.post(f'/api/inbox/{item_id}/excerpt', json={'excerpt': '我的摘录'})
    assert appended.status_code == 200
    assert (appended.json()['status'], appended.json()['visibility'], appended.json()['excerpt']) == ('ready', 'private', '我的摘录')


def test_feedback_votes_and_bookmark_are_independent(settings, web):
    [card] = replay(settings, [article('feedback')]).items
    steps = [({'vote': 'useful'}, 'useful', False), ({'toggle_bookmark': True}, 'useful', True),
             ({'vote': 'noise'}, 'noise', True), ({'vote': 'serendipity'}, 'serendipity', True),
             ({'clear_vote': True}, None, True), ({'toggle_bookmark': True}, None, False)]
    for action, vote, bookmarked in steps:
        response = web.post('/api/feedback', json={'event_id': card.event_id, **action})
        assert response.status_code == 200
        assert (response.json()['vote'], response.json()['bookmarked']) == (vote, bookmarked)


def test_feedback_reorders_next_issue_with_bounded_scores(settings, db):
    control = settings.model_copy(update={'db_path': settings.db_path.with_name('control.db')})
    for day in (DAY, '2026-04-02'):
        material = [article(f'{day}-{i}', word, source=f's-{i}') for i, word in enumerate(['agent', 'agent', 'credits', 'credits'])]
        replay(control, material, day)
        for card in replay(settings, material, day).items:
            vote = 'noise' if card.topic_id == 'agent_coding' else 'useful'
            db.upsert_feedback(FeedbackRequest(event_id=card.event_id, vote=vote))
    material = [article('next-a', 'agent'), article('next-b', 'credits')]
    baseline = replay(control, material, '2026-04-03').items
    adjusted = replay(settings, material, '2026-04-03').items
    assert [c.title for c in baseline] == ['next-a', 'next-b']
    assert [c.title for c in adjusted] == ['next-b', 'next-a']
    assert adjusted[0].score / baseline[1].score == pytest.approx(1.2)
    assert adjusted[1].score / baseline[0].score == pytest.approx(0.8)


def test_signed_delivery_after_dry_runs_is_sent_once(settings, db, monkeypatch, capsys):
    issue = replay(settings, [article('push')])
    configured = settings.model_copy(update={'feishu_webhook_url': 'https://push.example/hook',
                                             'feishu_webhook_secret': 'test-only'})
    monkeypatch.setattr(cli, 'load_settings', lambda: configured)
    assert cli.main(['push', '--dry-run', '--date', DAY]) == 0
    assert 'dry_run' in capsys.readouterr().out
    assert delivery.send_brief(issue, settings, db).status == 'dry_run'
    monkeypatch.setattr(delivery.time, 'time', lambda: 1775044800)
    requests = []

    def success(request):
        requests.append(request)
        return httpx.Response(200, json={'code': 0})

    with httpx.Client(transport=httpx.MockTransport(success)) as client:
        assert delivery.send_brief(issue, configured, db, client=client).status == 'done'
        assert delivery.send_brief(issue, configured, db, client=client).status == 'skipped_duplicate'
    [request] = requests
    assert request.method == 'POST' and str(request.url) == configured.feishu_webhook_url
    payload = json.loads(request.content)
    assert str(payload['timestamp']) == '1775044800'
    expected = hmac.new(b'1775044800\ntest-only', b'', hashlib.sha256).digest()
    assert base64.b64decode(payload['sign'], validate=True) == expected


def test_timeout_is_persisted_and_never_retried(settings, db):
    settings.feishu_webhook_url = 'https://push.example/hook'
    issue = replay(settings, [article('timeout')])
    requests = []

    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout('timeout', request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        assert delivery.send_brief(issue, settings, db, client=client).status == 'uncertain'
        with closing(Database(settings.db_path)) as reopened:
            assert reopened.get_job_by_key(f'push:feishu:{DAY}')['status'] == 'uncertain'
            assert delivery.send_brief(issue, settings, reopened, client=client).status == 'uncertain'
    assert len(requests) == 1


def test_write_auth_and_htmx_partials(settings):
    [card] = replay(settings, [article('auth')]).items
    settings.api_token = 'test-token'
    with TestClient(create_app(settings)) as client:
        for route, form, header, marker in [
            ('/api/inbox', {'raw_text': 'https://x.com/shared'}, {'X-API-Token': 'test-token'}, 'id="inbox-list"'),
            ('/api/feedback', {'event_id': card.event_id, 'vote': 'useful'},
             {'Authorization': 'Bearer test-token'}, 'aria-pressed="true">有用'),
        ]:
            assert client.post(route, data=form).status_code == 401
            result = client.post(route, data=form, headers={'HX-Request': 'true', **header})
            assert result.is_success and result.headers['content-type'].startswith('text/html')
            assert marker in result.text and '<html' not in result.text.lower()


def test_public_export_uses_relative_links_and_excludes_private_excerpt(settings, web, db, tmp_path):
    story = article('tariff', 'credits')
    [card] = replay(settings, [story]).items
    private_text = 'PRIVATE_EXCERPT_不应公开'
    response = web.post('/api/inbox', json={'raw_text': story.raw_url, 'excerpt': private_text})
    assert response.status_code == 201 and response.json()['status'] == 'ready'
    record = db.get_inbox_item(response.json()['id'])
    assert record.event_id == card.event_id and record.visibility == 'private'
    assert private_text in web.get(f'/events/{card.event_id}?ssr=1').text
    site = tmp_path / 'public'
    export_public_site(settings, site, format='html')
    index = (site / 'index.html').read_text(encoding='utf-8')
    event = (site / 'events' / f'{card.event_id}.html').read_text(encoding='utf-8')
    feed = (site / 'feed.json').read_text(encoding='utf-8')
    assert f'href="./events/{card.event_id}.html"' in index and 'href="./feed.json"' in index
    assert 'href="../index.html"' in event and 'href="../style.css"' in event
    for text in (index, event, feed):
        assert '模型定价与开发者福利' in text
        assert private_text not in text
        assert record.evidence_version_id not in text
        assert 'ai_deals' not in text
    [entry] = json.loads(feed)['items']
    assert entry['topic_label'] == '模型定价与开发者福利' and entry['primary_url'] == story.raw_url
    leaked_label = [name for name, text in [('index.html', index), ('event page', event), ('feed.json', feed)]
                    if 'AI 羊毛与降本情报' in text]
    assert not leaked_label, f'公开产物仍包含私人主题名: {leaked_label}'
