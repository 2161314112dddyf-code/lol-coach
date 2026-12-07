"""Exercise the DeepSeek wire protocol against an isolated HTTP listener."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from lol_coach import model_api


KEY = 'test-transport-key-123456'


@pytest.fixture(autouse=True)
def synthetic_protocol(monkeypatch):
    # This file also tests empty messages and deliberately arbitrary synthetic schemas.
    # Deployed account constructors and the scoped-egress tests use normal review routing.
    init=model_api.ModelAPI.__init__
    def protocol(self,*args,**kwargs):
        init(self,*args,**kwargs)
        self.review_account=False
    monkeypatch.setattr(model_api.ModelAPI,'__init__',protocol)


@contextmanager
def listener(monkeypatch, *, payload=None, status=200, redirect=False):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append((self.path, self.headers['Authorization'],
                          json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(status)
            if redirect:
                self.send_header('Location', '/redirect-target')
            self.end_headers()
            body = payload(calls[-1][2], len(calls)) if callable(payload) else payload
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            calls.append((self.path, self.headers.get('Authorization'), None))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setattr(model_api, 'ENDPOINT', f'http://127.0.0.1:{srv.server_port}/chat/completions')
        try:
            yield calls
        finally:
            srv.shutdown()
            thread.join()


def response(content, finish='stop'):
    return dict(model='deepseek-flash', choices=[dict(finish_reason=finish,
                message=dict(content=content, reasoning_content='private provider reasoning'))],
                usage=dict(prompt_tokens=90, completion_tokens=10,total_tokens=100))


def test_formal_reasoning_length_retries_same_input_once_and_meters_both(monkeypatch):
    def provider(_body, n):
        return response('{"invalid":', 'length') if n==1 else response('{"ok":true}')
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.reasoning_effort = 'low'
    usage = []
    with listener(monkeypatch,payload=provider) as calls:
        assert client.complete([],{},usage=usage)=={'ok':True}
    assert [entry[2]['reasoning_effort'] for entry in calls]==['low','none']
    assert calls[0][2]['messages']==calls[1][2]['messages']
    assert len(usage)==2 and usage[1]['purpose']=='truncated_reasoning_retry'
    with listener(monkeypatch,payload=response('{','length')) as calls:
        with pytest.raises(model_api.ModelAPIError,match='finish_reason=length'):
            client.complete([],{})
        assert len(calls)==2


def test_formal_transient_retry_is_bounded_and_does_not_retry_credentials(monkeypatch):
    monkeypatch.setattr(model_api.time,'sleep',lambda _:None)
    client = model_api.ModelAPI(KEY,'deepseek-flash')
    client.retry_transient = True
    usage = []
    with listener(monkeypatch,status=503) as calls:
        with pytest.raises(model_api.ModelAPIError,match='HTTP 503'):
            client.complete([],{},usage=usage)
        assert len(calls)==2 and calls[0][2]==calls[1][2]
        assert usage==[dict(provider='deepseek',purpose='transient_transport_retry',reason='HTTP 503')]
    with listener(monkeypatch,status=401) as calls:
        with pytest.raises(model_api.ModelAPIError,match='HTTP 401'):
            client.complete([],{})
        assert len(calls)==1


def test_transport_sends_contract_and_records_actual_usage(monkeypatch):
    raw = {'accountId':'account-should-stay-local', 'fact_refs':['f_abc'],
           'origin':{'match_id':'private-match','source_sha256':'private-source','answer_sha256':'sealed-answer'},
           'question':r'计算 W，资料 C:\Users\Student\secret.rofl',
           'note':'test@example.com', 'public_url':'https://example.org/guide'}
    messages = [dict(role='system',content='教练'), dict(role='user',content=json.dumps(raw))]
    schema = {'type':'object', 'required':['answer']}
    usage = []
    with listener(monkeypatch, payload=response('{"answer": {"reply": "可以等"}}')) as calls:
        reply = model_api.ModelAPI(KEY, 'deepseek-flash').complete(messages, schema, usage=usage)
    assert reply == {'answer': {'reply':'可以等'}}
    path, auth, body = calls[0]
    assert path == '/chat/completions' and auth == 'Bearer ' + KEY
    assert body['model'] == 'deepseek-flash' and body['response_format'] == {'type':'json_object'}
    assert 'reasoning_effort' not in body
    assert json.loads(body['messages'][0]['content'].splitlines()[-1]) == schema
    text = body['messages'][1]['content']
    for absent in ('account-should-stay-local','private-match','private-source','secret.rofl','test@example.com'):
        assert absent not in text
    assert json.loads(text)['public_url'] == raw['public_url'] and 'sealed-answer' in text and 'f_abc' in text
    assert json.loads(messages[1]['content']) == raw
    assert usage == [dict(provider='deepseek',model='deepseek-flash',prompt_tokens=90,completion_tokens=10,total_tokens=100)]


def test_explicit_low_effort_keeps_actual_usage_without_logging_generated_text(monkeypatch):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.reasoning_effort = 'low'
    usage = []
    packet = response('{"reply": wrong}')
    packet['usage']['completion_tokens_details'] = {'reasoning_tokens':5}
    with listener(monkeypatch, payload=packet) as calls, pytest.raises(model_api.ModelAPIError) as err:
        client.complete([], {}, usage=usage)
    assert calls[0][2]['reasoning_effort'] == 'low'
    assert usage[0]['reasoning_tokens'] == 5 and 'wrong' not in str(err.value) and '位置' in str(err.value)


@pytest.mark.parametrize('packet', [response(' '), response('[]'), response('{}','length'), {'choices':[]}])
def test_malformed_partial_or_empty_never_return_an_answer(monkeypatch, packet):
    with listener(monkeypatch, payload=packet), pytest.raises(model_api.ModelAPIError):
        model_api.ModelAPI(KEY, 'deepseek-flash').complete([], {})


@pytest.mark.parametrize('status', [302, 401, 402, 429])
def test_http_errors_are_safe_and_never_follow_redirects(monkeypatch, status):
    with listener(monkeypatch, status=status, redirect=(status == 302), payload={'error':KEY}) as calls:
        with pytest.raises(model_api.ModelAPIError) as error:
            model_api.ModelAPI(KEY, 'deepseek-flash').complete([], {})
    assert str(status) in str(error.value) and KEY not in str(error.value)
    assert len(calls) == 1


def test_requires_deepseek_credentials(monkeypatch):
    monkeypatch.setattr(model_api, '_setting', lambda name: '')
    with pytest.raises(model_api.ModelAPIError, match='DEEPSEEK_API_KEY'):
        model_api.ModelAPI.from_env()


def test_single_syntax_repair_sends_only_masked_draft_and_preserves_values(monkeypatch):
    original = '{"answer":{"title":"含引号\\"的原文" "values":[null,2,true],"tags":["x",]}}'
    expected = json.loads(original.replace('" "values"', '","values"').replace(',]', ']'))
    schema = {'properties': {'answer': {'properties': {'title': {}, 'values': {}, 'tags': {}}}}}
    def provider(body, number):
        if number == 1:
            return response(original)
        request = json.loads(body['messages'][1]['content'])
        assert set(request) == {'masked_draft'}
        assert '含引号' not in str(body) and 'private provider reasoning' not in str(body)
        masked = request['masked_draft']
        return response(masked.replace('""', '","').replace(',]', ']'))
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    usage = []
    with listener(monkeypatch, payload=provider) as calls:
        assert client.complete([], schema, usage=usage) == expected
    assert len(calls) == len(usage) == 2
    assert usage[1]['purpose'] == 'json_syntax_repair'
    assert sum(row['total_tokens'] for row in usage) == 200


@pytest.mark.parametrize('replacement', [
    '{"t0":["t1","changed"]}', '{"t0":["t2","t1"]}', '{"t0":"t1","t2":[]}', '{bad',
])
def test_repair_rejects_changed_values_and_never_loops(monkeypatch, replacement):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    usage = []
    with listener(monkeypatch, payload=lambda body,n: response(
            '{"tags":["a" "b"]}' if n == 1 else replacement)) as calls:
        with pytest.raises(model_api.ModelAPIError, match='一次 JSON'):
            client.complete([], {}, usage=usage)
    assert len(calls) == len(usage) == 2


@pytest.mark.parametrize('packet', [response('[]'), response('{"x":{}'), response('{}','length'),
                                   response('{"x":"unfinished}'), response('{"x":1,"x":2}'),
                                   response('{"x":undefined}'), {'choices':[]}])
def test_repair_does_not_retry_other_failures(monkeypatch, packet):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    with listener(monkeypatch, payload=packet) as calls, pytest.raises(model_api.ModelAPIError):
        client.complete([], {})
    assert len(calls) == 1


def test_repair_refuses_reparented_field_with_identical_scalar_order(monkeypatch):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    original = '{"owner":{"x":1 "y":2},"z":3}'
    moved = '{"t0":{"t1":"t2"},"t3":"t4","t5":"t6"}'
    with listener(monkeypatch, payload=lambda body,n: response(original if n==1 else moved)) as calls:
        with pytest.raises(model_api.ModelAPIError, match='一次 JSON'):
            client.complete([], {})
    assert len(calls) == 2


@pytest.mark.parametrize('content,regenerable', [
    ('{"field":undef}', True), ('{"list":[1,2}', True), ('{"list":[01]}', True),
    ('{"field":{}', False), ('{"field":"truncated}', False), ('[]', False),
])
def test_only_unrecoverable_whole_object_uses_typed_regeneration_error(monkeypatch, content, regenerable):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    with listener(monkeypatch, payload=response(content)) as calls:
        with pytest.raises(model_api.ModelAPIError) as err:
            client.complete([], {})
    assert len(calls) == 1
    assert isinstance(err.value, model_api.ModelDraftSyntaxError) == regenerable


def test_single_json_fence_unwraps_without_altering_values_or_another_request(monkeypatch):
    text = ' \r\n```json\r\n{"answer":"a\u2028b","ticks":"```"}\r\n```\r\n'
    with listener(monkeypatch, payload=response(text)) as calls:
        result = model_api.ModelAPI(KEY, 'deepseek-flash').complete([], {})
    assert result == {'answer':'a\u2028b','ticks':'```'}
    assert len(calls) == 1


@pytest.mark.parametrize('text,kind,regenerate', [
    ('{} {}', 'multiple_values', True),
    ('{"tool_requests":[]} Here is my final answer', 'trailing_text', True),
    ('Evidence: {"answer":{}}', 'unexpected_wrapper', True),
    ('```python\n{"answer":{}}\n```', 'unexpected_wrapper', True),
    ('```json\n{}\n```\n```json\n{"answer":{}}\n```', 'unexpected_wrapper', True),
    ('{} {"a":', 'incomplete', False),
    ('```json\n{"a":\n```', 'incomplete', False),
])
def test_wrapped_or_multiple_answers_never_run_tool_or_repair(monkeypatch, text, kind, regenerate):
    client = model_api.ModelAPI(KEY, 'deepseek-flash')
    client.repair_json = True
    usage = []
    with listener(monkeypatch, payload=response(text)) as calls, pytest.raises(model_api.ModelAPIError) as err:
        client.complete([], {}, usage=usage)
    assert len(calls) == len(usage) == 1
    assert isinstance(err.value, model_api.ModelDraftSyntaxError) == regenerate
    assert kind in str(err.value)
    assert 'tool_requests' not in str(err.value) and 'Evidence:' not in str(err.value)


@pytest.mark.parametrize('ref,expected_code', [('example_recall', 0), ('another_ref', 1)])
def test_credential_check_uses_only_synthetic_question(monkeypatch, ref, expected_code):
    from scripts.check_deepseek import main
    monkeypatch.setattr(model_api, '_setting', lambda k: KEY if k == 'DEEPSEEK_API_KEY' else '')
    with listener(monkeypatch, payload=response(json.dumps({'ref':ref,'reply':'等队友到场。'}))) as calls:
        assert main() == expected_code
    assert len(calls) == 1 and '虚构' in calls[0][2]['messages'][0]['content']
