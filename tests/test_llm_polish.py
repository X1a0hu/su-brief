import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from su_brief.models import BriefCard, EvidenceRef, LLMCardSummary, Settings, load_settings
from su_brief.pipeline import _polish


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
    parse.side_effect = [RuntimeError('network offline'), responses_result()]
    trace = {}
    assert _polish([card, following], {'event': DOCS, 'next': DOCS}, settings, {}, trace)
    assert parse.call_count == 2 and card == before
    assert trace['llm_fallbacks'] == {'event': 'RuntimeError: network offline'}
    assert following.title == SUMMARY.title_zh
