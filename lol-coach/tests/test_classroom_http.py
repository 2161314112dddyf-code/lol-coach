from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Thread

from lol_coach import player_dialogue
from scripts import run_classroom
from test_dialogue_session import sealed_session


@contextmanager
def classroom(tmp_path, monkeypatch, *, replay=None, summary=None, narration=None, model_api_factory=None, local_answers=False):
    session = tmp_path / 'session'
    storage = tmp_path / 'questions'
    sealed_session(session)
    static = tmp_path / 'static'
    static.mkdir()
    (static / 'index.html').write_text('<title>看课</title>', encoding='utf-8')
    if narration:
        (static / 'listen.html').write_text('<title>听课</title>', encoding='utf-8')
    if summary is None:
        summary = {'build': 'test'}
    monkeypatch.setattr(run_classroom.classroom_view, 'session_summary', lambda _: summary.copy())
    server = run_classroom.make_server(session, 0, static_dir=static, store=storage, replay=replay,
                                       narration=narration, model_api_factory=model_api_factory, local_answers=local_answers)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()

    def request(method, route, data=None, headers=None):
        client = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            fields = {'Content-Type': 'application/json', **(headers or {})}
            body = json.dumps(data).encode() if data is not None else None
            client.request(method, route, body, fields)
            response = client.getresponse()
            raw = response.read()
            if raw and response.getheader('Content-Type').startswith('application/json'):
                raw = json.loads(raw)
            return response.status, raw
        finally:
            client.close()

    try:
        yield request, session, storage
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_separate_before_after_reading_and_pinned_assets(tmp_path, monkeypatch):
    with classroom(tmp_path, monkeypatch) as (request, session, _):
        monkeypatch.setattr(run_classroom.classroom_view, 'step_detail', lambda s, n, **kwargs: {'step': n})
        monkeypatch.setattr(run_classroom.classroom_view, 'step_review', lambda s, n: {'after': n})
        png = tmp_path / 'test.png'
        png.write_bytes(b'captured-test-bytes')
        monkeypatch.setattr(run_classroom.classroom_assets, 'asset_path', lambda url, build:
                            png if (url, build) == ('/assets/map11.png', 'test') else None)
        assert request('GET', '/')[0] == 200
        assert request('GET', '/api/session') == (200, {'build': 'test', 'map_clock': False})
        assert request('GET', '/api/map-at?t=10')[0] == 404
        assert request('GET', '/api/steps/1') == (200, {'step': 1})
        assert request('GET', '/api/steps/1/review') == (200, {'after': 1})
        assert request('GET', '/assets/map11.png') == (200, png.read_bytes())
        assert request('HEAD', '/assets/map11.png') == (200, b'')
        assert request('GET', '/assets/champions/Unknown.png')[0] == 404
        for path in ('/../session/manifest.json', '/%2e%2e/session/manifest.json', '/%5c..%5cfile.txt'):
            assert request('GET', path)[0] == 404
        assert request('POST', '/api/steps/1/review')[0] == 405
        (session / 'manifest.json').write_bytes(b'{}')
        assert request('GET', '/api/steps/1')[0] == 409


def test_map_clock_can_seek_past_last_lesson_without_moving_its_question(tmp_path, monkeypatch):
    replay = tmp_path / 'example.rofl'
    replay.write_bytes(b'synthetic replay')
    stops = [dict(step=1, at=20, clock='00:20')]
    summary = dict(build='test', duration=20, duration_clock='00:20', stops=stops)

    class Clock:
        end = 65.75

        def __init__(self, raw, expected_sha, decision):
            assert raw == b'synthetic replay' and expected_sha == 'a'*64
            assert decision['player_entity_id'] == '0x1'
            self.source = expected_sha

        def frame(self, at):
            return dict(decision=dict(at_seconds=at), facts={})

    monkeypatch.setattr(run_classroom, 'ReplayClock', Clock)
    monkeypatch.setattr(run_classroom.classroom_view, '_map', lambda frame, source:
                        dict(at=frame['decision']['at_seconds'], source=source))
    with classroom(tmp_path, monkeypatch, replay=replay, summary=summary) as (request, session, store):
        meta = request('GET', '/api/session')[1]
        assert meta['map_clock'] and meta['duration'] == 65.75 and meta['duration_clock'] == '01:05'
        assert meta['stops'] == stops
        question = '先向队友靠一步吗？'
        status, result = request('POST', '/api/steps/1/dialogue', {'question': question})
        assert status == 202
        for at in (0, 39.125, 65.75, 1.5):
            status, frame = request('GET', f'/api/map-at?t={at}')
            assert status == 200 and frame == dict(at=at, map=dict(at=at, source='a'*64))
        assert request('POST', '/api/map-at?t=39', {'question': question})[0] == 405
        assert request('GET', '/api/steps/1')[1]['map']['at'] == 20
        assert request('GET', '/api/steps/1/dialogue') == (200, result)
        assert player_dialogue.read_conversation(session, 1, store=store)[0]['student'] == question
        for query in ('', '?t=', '?t=NaN', '?t=inf', '?t=oops', '?t=-0.1', '?t=65.751',
                      '?t=5&t=6', '?t=&t=30'):
            assert request('GET', '/api/map-at' + query)[0] == 400, query


def test_auto_discovered_replay_that_fails_verification_keeps_only_sealed_maps(tmp_path, monkeypatch):
    replay = tmp_path / 'wrong.rofl'
    replay.write_bytes(b'different replay')
    monkeypatch.setattr(run_classroom, 'resolve_replay', lambda *args: replay)

    def mismatched(*args):
        raise ValueError('replay identity mismatch')

    monkeypatch.setattr(run_classroom, 'ReplayClock', mismatched)
    summary = dict(build='test', duration=20, stops=[dict(step=1, at=20)])
    with classroom(tmp_path, monkeypatch, summary=summary) as (request, _, _):
        meta = request('GET', '/api/session')[1]
        assert meta['map_clock'] is False and meta['duration'] == 20
        assert 'replay identity mismatch' in meta['map_clock_error']
        assert request('GET', '/api/map-at?t=10')[0] == 404
        assert request('GET', '/api/steps/1')[1]['at'] == 20


def test_question_reaches_main_model_and_reply_is_visible_after_poll(tmp_path, monkeypatch):
    with classroom(tmp_path, monkeypatch) as (request, session, storage):
        api = '/api/steps/1/dialogue'
        student = '我准备先退一步，来得及吗？'
        assert request('GET', api) == (200, {'turns': []})
        status, data = request('POST', api, {'question': student})
        assert status == 202 and set(data) == {'turns'}
        pending, = data['turns']
        assert pending['teacher'] is None and pending['student'] == student
        assert request('POST', api, {'question': student}) == (status, data)
        assert request('POST', api, {'question': '换个问题'})[0] == 409
        ask = player_dialogue.ask_question(session, 1, student, store=storage)
        assert ask['request_id'] == pending['request_id']
        teacher = '这帧还不能确定你撤走需要多久。'
        player_dialogue.submit_reply(session, 1, ask['request_id'],
                                     dict(basis='limited', fact_refs=[], reply=teacher), store=storage)
        assert request('GET', api) == (200, {'turns': [{'student': student, 'teacher': teacher}]})
        replacement = request('POST', api, {'question': '我再想想。'})[1]['turns'][-1]
        assert request('DELETE', api, {'request_id': replacement['request_id']})[1] == request('GET', api)[1]
        assert len(request('GET', api)[1]['turns']) == 1


def test_ui_writes_require_local_json(tmp_path, monkeypatch):
    with classroom(tmp_path, monkeypatch) as (request, _, store):
        api = '/api/steps/1/dialogue'
        body = {'question': '先退吗？'}
        assert request('POST', api, body, {'Origin': 'https://other.invalid'})[0] == 403
        assert request('POST', api, body, {'Sec-Fetch-Site': 'cross-site'})[0] == 403
        assert request('GET', '/api/session', headers={'Host': 'other.invalid'})[0] == 403
        assert request('POST', api, body, {'Content-Type': 'text/plain'})[0] == 415
        assert request('POST', api, {**body, 'teacher': '我替老师答。'})[0] == 400
        assert request('POST', api, {'question': '  '})[0] == 400
        assert not store.exists()


def test_audio_reads_only_the_requested_sealed_phase_and_reports_unavailable_voice(tmp_path, monkeypatch):
    from lol_coach import classroom_voice

    with classroom(tmp_path, monkeypatch) as (request, _, _):
        heard, reviews = [], []

        def synthesize(text):
            heard.append(text)
            return b'synthetic-test-audio'

        def after(session, step):
            reviews.append(step)
            return dict(available=step == 1, observed='之后确实后退。', lesson='下一眼看河口。')

        monkeypatch.setattr(classroom_voice, 'render_text', synthesize)
        monkeypatch.setattr(run_classroom.classroom_view, 'step_review', after)
        monkeypatch.setattr(run_classroom.classroom_view, 'step_detail', lambda s, n: {
            'lesson': {'first_step': '先退一步。', 'why': '先退一步。', 'switch_if': ['队友跟上再进。']}})
        url = '/api/steps/1/voice'
        assert request('GET', url)[0] == 400
        assert request('GET', url + '?phase=before&phase=after')[0] == 400
        assert request('GET', url + '?phase=before') == (200, b'synthetic-test-audio')
        assert heard == ['先退一步。\n队友跟上再进。'] and not reviews
        assert request('GET', url + '?phase=after')[0] == 200
        assert reviews == [1] and heard[-1] == '之后确实后退。\n下一眼看河口。'
        assert request('GET', '/api/steps/2/voice?phase=after')[0] == 404

        def unavailable(text):
            raise classroom_voice.VoiceUnavailable('本机尚未安装离线中文系统音色。')

        monkeypatch.setattr(classroom_voice, 'render_text', unavailable)
        assert request('GET', url + '?phase=before') == (503, {'error': '本机尚未安装离线中文系统音色。'})

def test_cross_site_media_get_is_rejected(tmp_path, monkeypatch):
    with classroom(tmp_path, monkeypatch) as (request, _, _):
        status, payload = request('GET', '/api/session', headers={'Sec-Fetch-Site': 'cross-site'})
        assert status == 403
        assert '课堂页面内' in payload['error']


def test_map_clock_error_redacts_absolute_local_paths(tmp_path, monkeypatch):
    replay = tmp_path / 'wrong.rofl'
    replay.write_bytes(b'different replay')
    monkeypatch.setattr(run_classroom, 'resolve_replay', lambda *args: replay)

    def unreadable(*args):
        raise OSError(r'[WinError 2] C:\Users\Student\Documents\League of Legends\Replays\HN1-1.rofl')

    monkeypatch.setattr(run_classroom, 'ReplayClock', unreadable)
    summary = dict(build='test', duration=20, stops=[dict(step=1, at=20)])
    with classroom(tmp_path, monkeypatch, summary=summary) as (request, _, _):
        meta = request('GET', '/api/session')[1]
        assert meta['map_clock'] is False
        assert 'Student' not in meta['map_clock_error']
        assert '<local path>' in meta['map_clock_error']
