import hashlib
import json
import wave

from test_classroom_http import classroom


def test_narration_uses_exact_course_audio_and_supports_scrubbing(tmp_path, monkeypatch):
    root = tmp_path / 'narration'
    directory = root / 'system'
    directory.mkdir(parents=True)
    wav_path = directory / 'course.wav'
    with wave.open(str(wav_path), 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(bytes(160))
    raw = wav_path.read_bytes()
    summary = dict(match_id='123', role='JUNGLE', team=200, champion='Pantheon', build='test',
                   stops=[dict(step=1, at=10)])
    row = dict(summary, audio_sha256=hashlib.sha256(raw).hexdigest(), frames=80, sample_rate=8000,
               chapters=[dict(step=1, at=10, oral_sha256='test-oral')])
    (directory / 'timeline.json').write_text(json.dumps(row), encoding='utf-8')
    (directory / 'course.vtt').write_text('WEBVTT\n', encoding='utf-8')
    with classroom(tmp_path, monkeypatch, summary=summary, narration=root) as (request, session, _):
        digest = hashlib.sha256((session / 'manifest.json').read_bytes()).hexdigest()
        binding = dict(manifest_sha256=digest, oral_sha256=['test-oral'])
        (root / 'course-binding.json').write_text(json.dumps(binding), encoding='utf-8')
        assert request('GET', '/api/session')[1]['narration_url'] == '/listen/system/'
        assert request('HEAD', '/listen/system/course.wav') == (200, b'')
        assert request('GET', '/listen/system/course.wav', headers={'Range': 'bytes=0-3'}) == (206, b'RIFF')
        assert request('GET', '/listen/system/course.wav', headers={'Range': 'bytes=-4'}) == (206, raw[-4:])
        assert request('GET', '/listen/system/course.wav', headers={'Range': 'bytes=9999-'})[0] == 416
        assert request('GET', '/listen/system/')[0] == 200
        assert request('GET', '/listen/system/timeline.json')[1]['chapters'][0]['step'] == 1
        assert request('GET', '/listen/system/anything-else')[0] == 404
        from lol_coach.classroom_narration import review_sources
        with_reviews = dict(binding,review_sources=review_sources(session,summary['stops']))
        (root/'course-binding.json').write_text(json.dumps(with_reviews))
        assert request('HEAD','/listen/system/course.wav')[0] == 200
        (session/'01/execution-answer.json').write_text('{}')
        assert request('HEAD','/listen/system/course.wav')[0] == 404
        (root / 'course-binding.json').write_text(json.dumps({**binding, 'manifest_sha256': 'other'}))
        assert 'narration_url' not in request('GET', '/api/session')[1]
        assert request('GET', '/listen/system/course.wav')[0] == 404
        (root / 'course-binding.json').write_text(json.dumps(binding))
        (directory / 'timeline.json').write_text(json.dumps({**row, 'team': 100}))
        assert 'narration_url' not in request('GET', '/api/session')[1]
