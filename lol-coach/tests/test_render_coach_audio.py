from contextlib import contextmanager
import io
import json
import wave

from scripts import render_coach_audio
from test_classroom_http import coach_folder
from test_dialogue_session import sealed_session


def fake_wav(text):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        out.writeframes(b'\1\0' * (100 * len(text)))
    return buffer.getvalue()


def test_coach_audio_reads_each_stop_and_indexes_it_by_its_text(tmp_path, monkeypatch):
    session = tmp_path / 'session'
    sealed_session(session)
    folder = coach_folder(tmp_path, session)
    heard = []

    @contextmanager
    def synth(engine, reference, work):
        yield (lambda text: heard.append(text) or fake_wav(text)), {'name': 'fake', 'network_attempts': []}

    monkeypatch.setattr(render_coach_audio, 'local_synth', synth)
    target, index = render_coach_audio.build(session, folder, 'system', reference=tmp_path / 'ref.wav')
    assert target == folder / 'audio-system' and heard[0] == '第1停，0分20秒。' and '先折回。' in heard
    row = index['stops']['1']
    chapter = render_coach_audio.coach_edition.published(folder, session)['chapters'][1]
    script = render_coach_audio.stop_script(chapter)
    assert render_coach_audio.recorded_stop(folder, 'system', 1, script) == (target / '01.wav').read_bytes()
    assert render_coach_audio.recorded_stop(folder, 'system', 1, script + '改') is None
    assert render_coach_audio.recorded_stop(folder, 'neural', 1, script) is None
    assert json.loads((target / 'audio.json').read_text(encoding='utf-8'))['stops']['1'] == row
    assert (target / 'coach-edition.vtt').read_text(encoding='utf-8').startswith('WEBVTT')
    with wave.open(str(target / 'coach-edition.wav')) as whole:
        assert whole.getnframes() / whole.getframerate() == index['duration']
