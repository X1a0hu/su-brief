import json
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from su_brief.export import build_llms_txt, public_issue
from su_brief.models import BriefCard, BriefIssue, EvidenceRef, LLMCardSummary, ProfileConfig, Settings, SourceFetchResult, load_settings
from su_brief.pipeline import _allocate, _polish


SUMMARY = LLMCardSummary(title_zh='缓存可复用', what_happened='新版本复用缓存。', why_it_matters='可减少重复请求。',
                         evidence_ids=['b'], quote='Cache entries are reused.', unresolved=['成本降幅未披露。'])
DOCS = {'a': 'First report', 'b': SUMMARY.quote + '\n' + '文' * 3100, 'c': 'Follow-up report'}


@pytest.fixture
def card():
    refs = [EvidenceRef(evidence_id=key, source_name=name, url='https://example.org', title='更新',
                        quote='初稿摘录', captured_at='2026-12-01')
            for key, name in zip(DOCS, ['首发', '跟进', '首发'])]
    return BriefCard(event_id='event', slot=1, bucket='explore', intended_bucket='explore', title='规则标题',
                     what_happened='规则摘要', why_it_matters='哪些技术可以降低请求成本？', primary_domain='工具',
                     topic_label='内部兴趣名', public_topic_label='公开主题', explore_question_label='降低成本',
                     evidence_refs=refs, primary_url=refs[0].url)


@pytest.fixture
def settings(tmp_path):
    return Settings(project_root=tmp_path, db_path=tmp_path / 'su.db')


@pytest.fixture
def client(monkeypatch):
    constructor = MagicMock()
    monkeypatch.setattr('openai.OpenAI', constructor)
    return constructor.return_value.__enter__.return_value


def responses_result(summary=SUMMARY, status='completed'):
    return SimpleNamespace(output_parsed=summary, status=status,
                           usage=SimpleNamespace(input_tokens=7, output_tokens=3, total_tokens=10))


def chat_result(content, finish_reason='stop'):
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice], usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7))


def test_load_api_mode(tmp_path, monkeypatch):
    monkeypatch.delenv('OPENAI_API_MODE', raising=False)
    assert load_settings(tmp_path).openai_api_mode == 'responses'
    monkeypatch.setenv('OPENAI_API_MODE', '  ')
    assert load_settings(tmp_path).openai_api_mode == 'responses'
    monkeypatch.setenv('OPENAI_API_MODE', ' ChAt ')
    assert load_settings(tmp_path).openai_api_mode == 'chat'
    monkeypatch.setenv('OPENAI_API_MODE', 'other')
    with pytest.raises(ValueError, match='openai_api_mode'):
        load_settings(tmp_path)


def test_responses_context_and_evidence(card, settings, client):
    client.responses.parse.return_value = responses_result()
    description = card.why_it_matters
    usage = {}
    assert _polish([card], {'event': DOCS}, settings, usage, {})
    request = client.responses.parse.call_args.kwargs
    assert request['model'] == settings.openai_model and request['text_format'] is LLMCardSummary
    system, user = request['input']
    assert system['role'] == 'system' and user['role'] == 'user'
    assert all(word in system['content'] for word in ['quote', '原文', '逐字', '不要翻译', 'explore_question'])
    assert card.topic_label not in user['content'] and card.public_topic_label in user['content']
    payload = json.loads(user['content'])
    assert payload['context'] == dict(bucket='explore', primary_domain='工具', topic_label='公开主题',
                                      sources=['首发', '跟进'], explore_question=dict(label='降低成本', description=description))
    assert payload['evidences'] == {key: text[:3000] for key, text in DOCS.items()}
    assert usage == dict(input_tokens=7, output_tokens=3, total_tokens=10)


@pytest.mark.parametrize('fenced', [False, True])
def test_chat_json(card, settings, client, fenced):
    settings.openai_api_mode = 'chat'
    content = SUMMARY.model_dump_json()
    create = client.chat.completions.create
    create.return_value = chat_result(f'```json\n{content}\n```' if fenced else content)
    usage = dict(input_tokens=1, output_tokens=1, total_tokens=2)
    assert _polish([card], {'event': DOCS}, settings, usage, {})
    messages = create.call_args.kwargs['messages']
    create.assert_called_once_with(model=settings.openai_model, messages=messages, response_format={'type': 'json_object'})
    assert '仅输出一个 JSON 对象' in messages[0]['content']
    assert (card.title, card.what_happened, card.why_it_matters, card.unresolved) == (
        SUMMARY.title_zh, SUMMARY.what_happened, SUMMARY.why_it_matters, SUMMARY.unresolved)
    assert [ref.quote for ref in card.evidence_refs] == ['初稿摘录', SUMMARY.quote, '初稿摘录']
    assert usage == dict(input_tokens=6, output_tokens=3, total_tokens=9)


@pytest.mark.parametrize('repaired', [True, False])
def test_translated_quote_retry(card, settings, client, repaired):
    before = card.model_copy(deep=True)
    translated = responses_result(SUMMARY.model_copy(update={'quote': '缓存条目被复用。'}))
    parse = client.responses.parse
    parse.side_effect = [translated, responses_result() if repaired else translated]
    usage, trace = {}, {}
    assert _polish([card], {'event': DOCS}, settings, usage, trace) is repaired
    first, second = (call.kwargs['input'] for call in parse.call_args_list)
    assert second[:-1] == first and second[-1]['role'] == 'user'
    assert '摘录' in second[-1]['content']
    assert usage == dict(input_tokens=14, output_tokens=6, total_tokens=20)
    if repaired:
        assert card.title == SUMMARY.title_zh and card.evidence_refs[1].quote == SUMMARY.quote
        assert 'llm_fallbacks' not in trace
    else:
        assert card == before
        assert '摘录' in trace['llm_fallbacks']['event']


@pytest.mark.parametrize('first', [chat_result('{'), chat_result('{}'), chat_result(SUMMARY.model_dump_json(), 'length'),
                                   chat_result(SUMMARY.model_copy(update={'evidence_ids': ['unknown']}).model_dump_json())])
def test_chat_invalid_output_retries(card, settings, client, first):
    settings.openai_api_mode = 'chat'
    create = client.chat.completions.create
    create.side_effect = [first, chat_result(SUMMARY.model_dump_json())]
    assert _polish([card], {'event': DOCS}, settings, {}, {})
    assert create.call_count == 2


def test_transport_error_continues_with_next_card(card, settings, client):
    before = card.model_copy(deep=True)
    following = card.model_copy(deep=True, update={'event_id': 'next'})
    parse = client.responses.parse
    def respond(**request):
        if json.loads(request['input'][1]['content'])['evidences']['a'] == 'offline':
            raise RuntimeError('network offline')
        return responses_result()

    parse.side_effect = respond
    trace = {}
    assert _polish([card, following], {'event': {**DOCS, 'a': 'offline'}, 'next': DOCS}, settings, {}, trace)
    assert parse.call_count == 2 and card == before
    assert trace['llm_fallbacks'] == {'event': 'RuntimeError: network offline'}
    assert following.title == SUMMARY.title_zh


@pytest.mark.parametrize('limit, last', [(2, 'other'), (None, 'third')])
def test_allocate_source_limit_across_buckets(card, limit, last):
    profile = ProfileConfig(quota={'total': 3, 'contrast': 1, 'explore': 1, 'core': 1})
    if limit is not None:
        profile.saturation.max_per_source_per_issue = limit
    candidates = {'contrast': [], 'explore': [], 'core': []}
    for score, (event, bucket) in enumerate([('first', 'contrast'), ('second', 'explore'),
                                             ('third', 'core'), ('other', 'core')]):
        candidate = card.model_copy(deep=True, update={'event_id': event, 'bucket': bucket, 'score': 10 - score})
        if event == 'other':
            candidate.evidence_refs[0].source_name = '其他来源'
        candidates[bucket].append(candidate)
    selected, _ = _allocate(candidates, profile)
    assert [c.event_id for c in selected] == ['first', 'second', last]


@pytest.mark.parametrize('quote', ['Comments', 'Cache'])
def test_navigation_or_short_quote_retries(card, settings, client, quote):
    docs = {**DOCS, 'a': 'Comments'}
    evidence_id = 'a' if quote == 'Comments' else 'b'
    invalid = SUMMARY.model_copy(update={'evidence_ids': [evidence_id], 'quote': quote})
    parse = client.responses.parse
    parse.side_effect = [responses_result(invalid), responses_result()]
    assert _polish([card], {'event': docs}, settings, {}, {})
    assert parse.call_count == 2
    assert '摘录过短或为导航词' in parse.call_args.kwargs['input'][-1]['content']
    assert card.evidence_refs[1].quote == SUMMARY.quote


def test_parallel_polish_preserves_cards_and_usage(card, settings, client):
    cards = [card.model_copy(deep=True, update={'event_id': str(i)}) for i in range(5)]
    docs = {c.event_id: {'a': f'Update for event {c.event_id}.'} for c in cards}
    first_four = Barrier(4, timeout=5)

    def respond(**request):
        quote = json.loads(request['input'][1]['content'])['evidences']['a']
        if quote != docs['4']['a']:
            first_four.wait()
        return responses_result(LLMCardSummary(title_zh=quote, what_happened=quote, why_it_matters=quote,
                                               unresolved=[quote], evidence_ids=['a'], quote=quote))

    client.responses.parse.side_effect = respond
    usage, trace = {}, {}
    assert _polish(cards, docs, settings, usage, trace)
    for c in cards:
        quote = docs[c.event_id]['a']
        assert (c.title, c.what_happened, c.why_it_matters, c.unresolved) == (quote, quote, quote, [quote])
        assert [r.quote for r in c.evidence_refs] == [quote, '初稿摘录', '初稿摘录']
    assert usage == dict(input_tokens=35, output_tokens=15, total_tokens=50)
    assert trace == {}


def test_llms_txt_includes_full_issue(card):
    cards = [card.model_copy(update={'event_id': str(i), 'title': f'标题 {i}'}) for i in range(1, 11)]
    issue = BriefIssue(issue_date='2026-12-01', generated_at='2026-12-01', items=cards)
    text = build_llms_txt(issue, ProfileConfig())
    assert all(f'{i}. **标题 {i}**' in text for i in range(1, 11))


def test_public_issue_keeps_only_public_source_statistics():
    public = SourceFetchResult(source_id='feed', source_name='公开源', ok=True, fetched_count=17, kept_count=10)
    private = public.model_copy(update={'source_id': 'private', 'visibility': 'private'})
    hidden = public.model_copy(update={'source_id': 'hidden'})
    issue = BriefIssue(issue_date='2026-12-01', generated_at='2026-12-01', source_results=[private, hidden, public])
    assert public_issue(issue, hidden_source_ids={'hidden'}).source_results == [public]
