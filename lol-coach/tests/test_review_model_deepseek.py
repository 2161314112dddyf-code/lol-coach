import json

import pytest

from lol_coach.review_model import DeepSeekReviewModel, LocalReviewModel, review_model_for


def reviewer(monkeypatch, replies):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'sk-test-0123456789abcdef')
    model = review_model_for('deepseek:deepseek-flash', timeout=5)
    sent = []

    def fake(messages, usage, **_):
        sent.append(messages)
        usage.append(dict(provider='deepseek', total_tokens=10))
        return replies.pop(0)
    monkeypatch.setattr(model.client, '_content', fake)
    return model, sent


def test_selector_keeps_local_reviewer_by_default():
    assert type(review_model_for('qwen3:4b-instruct')) is LocalReviewModel


def test_one_word_vote_goes_through_json(monkeypatch):
    model, sent = reviewer(monkeypatch, ['{"vote":"ERROR"}'])
    assert isinstance(model, DeepSeekReviewModel)
    assert model.classify({'下路': '女警在一塔'}, '女警在上路。') == 'ERROR'
    assert model.identity() == {'model': 'deepseek:deepseek-flash', 'provider': 'deepseek-api'}
    assert len(sent) == 1 and model.usage[0]['total_tokens'] == 10


def test_schema_violation_is_retried_once_then_refused(monkeypatch):
    schema = dict(type='object', properties={'vote': {'enum': ['OK']}}, required=['vote'], additionalProperties=False)
    model, _ = reviewer(monkeypatch, ['{"vote":"maybe"}', '{"vote":"OK"}'])
    assert model.complete('rules', {'a': 1}, schema) == {'vote': 'OK'}
    model, _ = reviewer(monkeypatch, ['{"vote":"maybe"}', '{"x":1}'])
    with pytest.raises(RuntimeError, match='不符合格式|符合格式'):
        model.complete('rules', {'a': 1}, schema)


def test_adjudicate_keeps_local_quote_and_source_checks(monkeypatch):
    evidence = {'敌方打野最后出现': '12:20 在上路河道'}
    line = '敌方打野在上路河道。'
    reply = dict(quote=line, source_key='敌方打野最后出现', reason='与证据一致的描述', vote='OK')
    model, _ = reviewer(monkeypatch, [json.dumps(reply, ensure_ascii=False)])
    assert model.adjudicate(evidence, line)['observed'] == '12:20 在上路河道'


def test_bound_reviewer_logs_receipts_and_refuses_local_identifiers(monkeypatch, tmp_path):
    from lol_coach.model_api import ModelAPIError
    from lol_coach.review_model import bind_reviewer
    model, _ = reviewer(monkeypatch, ['{"vote":"OK"}'])
    bind_reviewer(model, tmp_path, ('11461276459', ''))
    assert model.classify({'下路': '女警在一塔'}, '女警在一塔。') == 'OK'
    rows = [json.loads(line) for line in (tmp_path/'reviewer-usage.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows == [dict(provider='deepseek', total_tokens=10, purpose='independent_review')]
    assert model.client.private_source_markers == ('11461276459',)
    monkeypatch.undo()
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'sk-test-0123456789abcdef')
    leaky = review_model_for('deepseek:deepseek-flash', timeout=5)
    bind_reviewer(leaky, None, ('11461276459',))
    monkeypatch.setattr('urllib.request.OpenerDirector.open', lambda *a, **k: pytest.fail('request left the machine'))
    with pytest.raises(RuntimeError, match='本机对局标识'):
        leaky.classify({'对局': '11461276459'}, '这局。')


def test_local_reviewer_bind_is_a_no_op(tmp_path):
    from lol_coach.review_model import bind_reviewer
    local = review_model_for('qwen3:4b-instruct')
    bind_reviewer(local, tmp_path, ('x',))
    bind_reviewer('test double', tmp_path, ('x',))
    assert not (tmp_path/'reviewer-usage.jsonl').exists()


def test_fallback_schema_check_without_jsonschema():
    from lol_coach.review_model import _schema_problem
    schema = dict(type='object', properties={'vote': {'enum': ['OK', 'ERROR']},
                  'reason': {'type': 'string', 'minLength': 4}, 'items': {'type': 'array', 'items': {'type': 'integer'}}},
                  required=['vote'], additionalProperties=False)
    assert _schema_problem({'vote': 'OK', 'reason': '证据一致', 'items': [1, 2]}, schema, '$') is None
    for bad in [{'vote': 'maybe'}, {}, {'vote': 'OK', 'x': 1}, {'vote': 'OK', 'reason': '短'},
                {'vote': 'OK', 'items': [True]}, []]:
        assert _schema_problem(bad, schema, '$')
