"""本地阅读接口、SPA 托管和公开导出的离线验收。"""

import json
import re

import pytest
from fastapi.testclient import TestClient

from su_brief.export import build_llms_txt, build_public_feed, export_public_site, sanitize_public_event_detail
from su_brief.models import load_profile_config
from su_brief.web import create_app
from test_su_brief import DAY, article, db, offline, replay, settings, web

PRIVATE = '只在个人收件箱出现的摘录'
PRIVATE_URL = 'https://x.com/private-note'
PUBLIC_LABEL = '模型定价与开发者福利'
INTERNAL = 'AI 羊毛与降本情报'


@pytest.fixture
def dist(tmp_path):
    path = tmp_path / 'dist'
    (path / 'assets').mkdir(parents=True)
    (path / 'assets/app.js').write_text('''if (window.__SU_STATIC__) {
        const feed = JSON.parse(document.getElementById('su-static-feed').textContent);
        const events = JSON.parse(document.getElementById('su-static-events').textContent);
        document.getElementById('root').textContent = events[feed.items[0].event_id].event.title;
    }''', encoding='utf-8')
    (path / 'assets/style.css').write_text('body { color: navy; }', encoding='utf-8')
    (path / 'favicon.ico').write_bytes(b'icon')
    (path / 'index.html').write_text('''<!doctype html><html><head>
        <script type="module" src="./assets/app.js"></script><link href='./assets/style.css' rel='stylesheet'>
        </head><body><div id="root"></div></body></html>''', encoding='utf-8')
    return path


@pytest.fixture
def card(settings, web):
    [item] = replay(settings, [article('pricing', 'credits </script> now available')]).items
    assert web.post('/api/inbox', json={'raw_text': PRIVATE_URL, 'excerpt': PRIVATE,
                                        'event_id': item.event_id}).status_code == 201
    assert web.post('/api/feedback', json={'event_id': item.event_id, 'vote': 'useful'}).is_success
    return item


def test_empty_issue_and_meta(settings, db):
    settings.api_token = 'personal-token'
    with TestClient(create_app(settings)) as web:
        meta = web.get('/api/meta').json()
        assert meta['requires_token'] is True and meta['brand_name'] == '溯' and meta['tagline']
        assert meta['issue_dates'] == [] and meta['latest_issue_date'] is None
        assert meta['no_fetch_domains'] and meta['counts'] == db.get_counts()
        assert set(meta['interests'][0]) == {'id', 'label', 'public_label'}
        assert set(meta['sources'][0]) == {'id', 'name', 'domain', 'enabled'}
        assert set(meta['explore_questions'][0]) == {'id', 'label', 'description'}
        assert web.get('/api/issues').json() == {'dates': [], 'latest': None}
        assert web.get('/api/issues/latest/bundle').json() == {
            'issue': None, 'feedback_map': {}, 'issue_dates': [], 'counts': db.get_counts()}
        assert web.get(f'/api/issues/{DAY}/bundle').status_code == 404
        assert web.get('/api/issues/latest').status_code == 404
        assert web.get('/api/events/unknown').status_code == 404
        assert web.get('/api/inbox').json() == {'items': []}
        assert web.get('/llms.txt').status_code == 200


def test_private_api_and_public_text(settings, web, db, card):
    assert web.get('/api/issues').json() == {'dates': [DAY], 'latest': DAY}
    assert web.get('/api/meta').json()['latest_issue_date'] == DAY
    bundle = web.get('/api/issues/latest/bundle').json()
    assert bundle == web.get(f'/api/issues/{DAY}/bundle').json()
    assert bundle['issue'] == web.get('/api/issues/latest').json()
    assert bundle['issue']['items'][0]['topic_label'] == INTERNAL
    assert bundle['feedback_map'][card.event_id]['vote'] == 'useful'
    assert bundle['issue_dates'] == [DAY] and bundle['counts'] == db.get_counts()
    detail = web.get(f'/api/events/{card.event_id}').json()
    assert detail['inbox_items'][0]['excerpt'] == web.get('/api/inbox').json()['items'][0]['excerpt'] == PRIVATE
    response = web.get('/llms.txt')
    assert response.headers['content-type'] == 'text/plain; charset=utf-8'
    for path in ('/api/issues/latest', '/feed.json', '/llms.txt'):
        assert settings.public_base_url + path in response.text
    for text in (DAY, '核心定制', PUBLIC_LABEL, card.title, card.what_happened, card.primary_url,
                 card.why_it_matters.replace(INTERNAL, PUBLIC_LABEL)):
        assert text in response.text
    for text in (PRIVATE, PRIVATE_URL, INTERNAL, 'ai_deals'):
        assert text not in response.text
    profile = load_profile_config(settings.project_root)
    public = sanitize_public_event_detail(detail, profile)
    assert [e['visibility'] for e in public['evidences']] == ['public']
    assert public['event']['topic_label'] == PUBLIC_LABEL and 'topic_id' not in public['event']
    assert public['inbox_items'] == [] and public['feedback'] is None
    issue = db.get_issue(DAY)
    issue.items = [card.model_copy(update={'title': f'新闻{i}'}) for i in range(9)]
    summary = build_llms_txt(issue, profile)
    assert '8. **新闻7**' in summary and '9. **新闻8**' in summary


def test_spa_deep_links_and_ssr(settings, dist, card):
    routes = ('/', '/inbox', f'/events/{card.event_id}')
    with TestClient(create_app(settings, frontend_dist=dist)) as client:
        assert client.get('/assets/app.js').content == (dist / 'assets/app.js').read_bytes()
        for path in routes:
            html = client.get(path).text
            assert 'src="/assets/app.js"' in html and "href='/assets/style.css'" in html
            assert 'class="masthead"' in client.get(path + '?ssr=1').text
        assert client.get('/events/unknown').status_code == 404
    with TestClient(create_app(settings, frontend_dist=dist / 'absent')) as client:
        for path in routes:
            assert 'class="masthead"' in client.get(path).text


def test_public_feed_with_frozen_private_reference(settings, db, card):
    issue = db.get_issue(DAY)
    entry = issue.items[0]
    private = entry.evidence_refs[0].model_copy(update={
        'visibility': 'private', 'url': PRIVATE_URL, 'quote': PRIVATE, 'evidence_id': 'private-version'})
    entry.evidence_refs.append(private)
    entry.primary_url, entry.explore_quote = PRIVATE_URL, PRIVATE
    [public] = build_public_feed(issue)['items']
    assert public['primary_url'] == card.primary_url and public['explore_quote'] is None
    assert [r['visibility'] for r in public['evidence_refs']] == ['public']
    summary = build_llms_txt(issue, load_profile_config(settings.project_root))
    for sensitive in (PRIVATE, PRIVATE_URL, 'private-version', INTERNAL, 'ai_deals'):
        assert sensitive not in summary and sensitive not in json.dumps(public, ensure_ascii=False)
    assert entry.evidence_refs[-1] == private and entry.primary_url == PRIVATE_URL


@pytest.mark.parametrize('mode', ['auto', 'spa'])
def test_export_spa(mode, settings, tmp_path, dist, web, card):
    site = tmp_path / 'site'
    report = export_public_site(settings, site, format=mode, frontend_dist=dist)
    event_path = f'events/{card.event_id}.json'
    assert report['format'] == 'spa' and report['cards'] == 1 and report['issue_date'] == DAY
    assert set(report['files']) == {'assets/app.js', 'assets/style.css', 'favicon.ico', 'feed.json', 'index.html', 'llms.txt', event_path}
    assert (site / 'assets/app.js').read_bytes() == (dist / 'assets/app.js').read_bytes()
    html = (site / 'index.html').read_text(encoding='utf-8')
    assert 'window.__SU_STATIC__ = true;' in html and r'<\/script>' in html
    assert 'src="data:text/javascript;base64,' in html

    def inline(name):
        script = re.search(fr'<script id="su-static-{name}" type="application/json">(.*?)</script>', html, re.S)
        return json.loads(script.group(1))
    feed = json.loads((site / 'feed.json').read_bytes())
    assert feed == inline('feed') == web.get('/feed.json').json()
    assert set(feed) == {'brand_name', 'tagline', 'issue_date', 'generated_at', 'status', 'bucket_counts',
                         'backfill_notes', 'is_short_issue', 'source_results', 'items'}
    detail = json.loads((site / event_path).read_bytes())
    assert inline('events') == {card.event_id: detail}
    assert detail['event']['topic_label'] == feed['items'][0]['topic_label'] == PUBLIC_LABEL
    assert detail['inbox_items'] == [] and detail['feedback'] is None
    assert detail['discoveries'] and detail['brief_appearances']
    assert (site / 'llms.txt').read_text(encoding='utf-8') == web.get('/llms.txt').text
    for path in site.rglob('*'):
        if path.is_file():
            for sensitive in (PRIVATE, PRIVATE_URL, INTERNAL, 'ai_deals'):
                assert sensitive.encode() not in path.read_bytes(), path


def test_export_without_build(settings, tmp_path, card):
    missing = tmp_path / 'missing'
    with pytest.raises(FileNotFoundError, match='npm run build'):
        export_public_site(settings, tmp_path / 'spa', format='spa', frontend_dist=missing)
    report = export_public_site(settings, tmp_path / 'html', frontend_dist=missing)
    assert report['format'] == 'html'
    assert {'index.html', 'feed.json', 'llms.txt', f'events/{card.event_id}.html',
            f'events/{card.event_id}.json'} <= set(report['files'])
