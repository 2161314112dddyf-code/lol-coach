import json
from threading import Event
import time

from lol_coach import model_api, player_dialogue
from test_classroom_http import classroom


API = '/api/steps/1/dialogue'


def until(request, predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        code, body = request('GET', API)
        assert code == 200
        turns = body['turns']
        if predicate(turns):
            return turns
        time.sleep(.02)
    raise AssertionError(f'Unexpected final classroom state: {turns}')


def test_focused_question_sends_one_reading_and_keeps_history_local(tmp_path, monkeypatch):
    calls = []
    entered, release = Event(), Event()

    class Client:
        def complete(self, messages, schema):
            calls.append(messages)
            assert schema['required'] == ['sentence']
            packet = json.loads(messages[1]['content'])
            assert set(packet)=={'sentence','facts','question'} and len(messages)==2
            assert packet['facts']==['本人的金币在暂停前 1 秒的采样为 100']
            assert 'hindsight-marker' not in str(messages)
            entered.set()
            assert release.wait(5)
            return dict(sentence='采样时有一百金币。')

    with classroom(tmp_path, monkeypatch, model_api_factory=Client) as (request, session, _):
        (session/'01/execution-answer.json').write_text('hindsight-marker', encoding='utf8')
        assert request('GET', API)[1]['turns'] == [] and not calls
        question = dict(question='我的金币是多少？')
        code, body = request('POST', API, question)
        assert code == 202 and entered.wait(5)
        pending = body['turns'][0]
        assert pending['api_status'] == 'running'
        assert request('POST', API, question)[1]['turns'][0]['request_id'] == pending['request_id']
        assert request('POST', API+'/retry', dict(request_id=pending['request_id']))[0] == 202
        release.set()
        turns = until(request, lambda t: t and t[-1]['teacher'] is not None)
        assert turns[-1]['teacher'] == '采样时有一百金币。' and len(calls) == 1
        assert request('POST', API+'/retry', dict(request_id=pending['request_id']))[0] == 409
        assert request('POST', API, dict(question='然后呢？'))[0] == 202
        until(request, lambda t: len(t) == 2 and t[1]['teacher'] is not None)
        assert len(calls)==1


def test_invalid_refs_require_explicit_retry_and_do_not_enter_history(tmp_path, monkeypatch):
    class Client:
        calls = 0

        def complete(self, messages, schema):
            self.calls += 1
            if self.calls == 1:
                return dict(answer=dict(reply='我看到了。', basis='evidence', fact_refs=['other-frame']))
            if self.calls == 2:
                raise RuntimeError('sensitive-example: upstream diagnostic')
            return dict(sentence='先看当前商店读数。')

    client = Client()
    with classroom(tmp_path, monkeypatch, model_api_factory=lambda: client) as (request, _, _):
        assert request('POST', API, dict(question='我当时有多少金币？'))[0] == 202
        first, = until(request, lambda t: t and t[0].get('api_status') == 'invalid_reply')
        assert first['teacher'] is None and client.calls == 1
        retry = dict(request_id=first['request_id'])
        assert request('POST', API+'/retry', retry)[0] == 202
        second, = until(request, lambda t: t and t[0].get('api_status') == 'service_error')
        assert 'sensitive-example' not in str(second)
        assert request('POST', API+'/retry', retry)[0] == 202
        third, = until(request, lambda t: t and t[0]['teacher'] is not None)
        assert third['teacher'] == '先看当前商店读数。' and client.calls == 3


def test_cancelled_api_reply_cannot_overwrite_a_new_question(tmp_path, monkeypatch):
    started, release = Event(), Event()

    class Client:
        def complete(self, messages, schema):
            started.set()
            assert release.wait(5)
            return dict(sentence='这是已撤回的问题。')

    with classroom(tmp_path, monkeypatch, model_api_factory=Client) as (request, session, storage):
        _, body = request('POST', API, dict(question='我的金币是多少？'))
        assert started.wait(5)
        req = dict(request_id=body['turns'][0]['request_id'])
        assert request('DELETE', API, req)[0] == 200
        assert request('POST', API, dict(question='二'))[0] == 202
        release.set()
        until(request, lambda t: t and t[0]['teacher'] is not None)
    saved,=player_dialogue.read_conversation(session, 1, store=storage)
    assert saved['student']=='二' and saved['teacher'] and saved['teacher']!='这是已撤回的问题。'


def test_missing_key_late_setup_and_saved_pending_question(tmp_path, monkeypatch):
    settings = {}
    monkeypatch.setattr(model_api, '_setting', settings.get)
    replies = []

    def complete(self, messages, schema):
        replies.append(messages[-1]['content'])
        return dict(sentence='看当前的金币读数。')

    monkeypatch.setattr(model_api.ModelAPI, 'complete', complete)
    with classroom(tmp_path, monkeypatch, model_api_factory=model_api.ModelAPI.from_env) as (request, session, store):
        assert request('GET', '/api/session')[1]['dialogue_provider'] == 'deepseek'
        pending = player_dialogue.ask_question(session, 1, '我上次问的是金币？', store=store)
        retry = dict(request_id=pending['request_id'])
        assert request('GET', API)[1]['turns'][0]['api_status'] == 'waiting'
        assert not replies
        assert request('POST', API+'/retry', retry)[0] == 202
        old, = until(request, lambda t: t[0].get('api_status') == 'service_error')
        assert 'DEEPSEEK_API_KEY' in old['api_detail'] and not replies
        settings['DEEPSEEK_API_KEY'] = 'synthetic-key-never-sent'
        assert request('POST', API+'/retry', retry)[0] == 202
        answered, = until(request, lambda t: t[0]['teacher'] is not None)
        assert answered['teacher'] == '看当前的金币读数。' and len(replies)==1
        assert '我上次问的是' not in replies[0]
def test_offline_worker_answers_from_seal_and_local_fact_without_provider(tmp_path, monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('Unexpected remote client construction or call')
    monkeypatch.setattr(model_api.ModelAPI,'from_env',forbidden)
    monkeypatch.setattr(model_api.ModelAPI,'complete',forbidden)
    with classroom(tmp_path, monkeypatch, local_answers=True) as (request,_,_):
        assert request('GET','/api/session')[1]['dialogue_provider']=='sealed_local'
        assert request('POST',API,dict(question='为什么选这一步？'))[0]==202
        first,=until(request,lambda t:t and t[-1]['teacher'])
        assert first['teacher']
        assert request('POST',API,dict(question='我的金币是多少？'))[0]==202
        _,second=until(request,lambda t:len(t)==2 and t[-1]['teacher'])
        assert '100' in second['teacher']


def test_offline_answers_prefer_the_coach_edition_over_short_sealed_fallbacks(tmp_path, monkeypatch):
    from pathlib import Path
    from lol_coach import coach_edition
    from test_classroom_http import coach_folder
    from test_dialogue_session import sealed_session
    probe = tmp_path / 'probe'
    sealed_session(probe)
    data = coach_edition.published(coach_folder(tmp_path, probe), probe)
    data['chapters'][1]['attack_window'] = {'verdict': '有条件可以打', 'when': '大嘴交了闪现', 'how': '潘森先手',
                                            'risk': '塔姆吞人'}
    monkeypatch.setattr(coach_edition, 'published', lambda folder, session: data)
    monkeypatch.setattr(model_api.ModelAPI, 'from_env', lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    with classroom(tmp_path / 'c', monkeypatch, local_answers=True, coach_dir=Path('verified')) as (request, _, _):
        request('POST', API, dict(question='为什么选这一步？'))
        first, = until(request, lambda t: t and t[-1]['teacher'])
        assert first['teacher'].startswith('按教练版讲稿') and '先折回。' in first['teacher']
        request('POST', API, dict(question='这里能不能打？'))
        _, second = until(request, lambda t: len(t) == 2 and t[-1]['teacher'])
        assert '有条件可以打' in second['teacher'] and '塔姆吞人' in second['teacher']
        request('POST', API, dict(question='我的金币是多少？'))
        *_, third = until(request, lambda t: len(t) == 3 and t[-1]['teacher'])
        assert '100' in third['teacher'] and not third['teacher'].startswith('按教练版')
