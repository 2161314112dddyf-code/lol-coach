import io
import json
import hashlib
import sqlite3
import wave

import pytest

from lol_coach import classroom_narration, classroom_view, classroom_voice
from lol_coach.file_model_bridge import file_sha256
from lol_coach.reasoning_frame import digest
from scripts import render_classroom_audio as rendering
from scripts.render_classroom_audio import build
from test_dialogue_session import sealed_session


def small_clip(text):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(hashlib.sha256(text.encode()).digest()*5)
    return buffer.getvalue()


def test_course_binds_actual_chapter_text_frames_and_captions(tmp_path, monkeypatch):
    session, out = tmp_path/'session', tmp_path/'audio'
    sealed_session(session)
    monkeypatch.setattr(classroom_voice, 'render_text', small_clip)
    build(session, out, 'system', tmp_path/'unused')
    summary = classroom_view.session_summary(session)
    folder = classroom_narration.track(out, 'system', summary, file_sha256(session/'manifest.json'))
    data = json.loads((folder/'timeline.json').read_bytes())
    chapter, = data['chapters']
    assert chapter['step'] == 1 and chapter['at'] == 20
    assert chapter['end'] == len(chapter['cues'])*0.01
    assert chapter['end'] == data['frames']/data['sample_rate']
    assert chapter['cues'][0]['text'] in (folder/'course.vtt').read_text(encoding='utf8')


def test_new_edition_rejects_old_track_other_edition_and_changed_vtt(tmp_path,monkeypatch):
    session = tmp_path/'session'
    sealed_session(session)
    monkeypatch.setattr(classroom_voice, 'render_text', small_clip)
    summary = classroom_view.session_summary(session)
    manifest = file_sha256(session/'manifest.json')
    def track(name):
        return classroom_narration.track(tmp_path/name,'system',summary,manifest,session)
    build(session,tmp_path/'old','system',tmp_path/'unused')
    assert track('old')
    sidecar=session/'classroom-edits.json'
    sidecar.write_text(json.dumps(dict(schema='classroom-edits/v1',manifest_sha256=manifest,changes={})))
    assert track('old') is None
    build(session,tmp_path/'new','system',tmp_path/'unused')
    current=track('new')
    assert current and json.loads((current/'timeline.json').read_bytes())['edition_sha256']==file_sha256(sidecar)
    content=sidecar.read_bytes()
    sidecar.write_bytes(content+b'\n')
    assert track('new') is None
    sidecar.write_bytes(content)
    assert track('new')
    (current/'course.vtt').write_bytes(b'WEBVTT\n')
    assert track('new') is None


def test_render_rejects_sidecar_appearing_mid_render(tmp_path,monkeypatch):
    session,out=tmp_path/'session',tmp_path/'audio'
    sealed_session(session)
    def change_edition(text):
        (session/'classroom-edits.json').write_text('{}')
        return small_clip(text)
    monkeypatch.setattr(classroom_voice,'render_text',change_edition)
    with pytest.raises(ValueError,match='勘误版本发生变化'):
        build(session,out,'system',tmp_path/'unused')
    assert not out.exists()


def test_old_clip_cache_requires_matching_text_voice_model_and_audio_hash(tmp_path,monkeypatch):
    monkeypatch.setattr(rendering.voice,'LOCAL',tmp_path)
    paths=['model-files.json','auxiliary-manifest.json','models/index-tts-2.5/config.yaml','vendor/index-tts/indextts/infer_v2_5.py']
    for name in paths:
        path=tmp_path/name
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_bytes(name.encode())
    speaker=dict(name='IndexTTS-2.5',reference_sha256='a'*64)
    profile=digest(dict(source='641246704c36c5fe5040f6264fb8513af4e8741178c79c79873b742f0f83a01e',
                        settings=speaker,assets=[file_sha256(tmp_path/name) for name in paths]))
    key=digest([profile,'旧句。'])
    cache=tmp_path/'cache.db'
    wav=small_clip('旧句。')
    with sqlite3.connect(cache) as db:
        db.execute('CREATE TABLE clips(id TEXT PRIMARY KEY, hash TEXT NOT NULL, wav BLOB NOT NULL)')
        db.execute('INSERT INTO clips VALUES(?,?,?)',(key,hashlib.sha256(wav).hexdigest(),wav))
    calls=[]
    def synth(text):
        calls.append(text)
        return small_clip(text)
    with rendering.reusable_clips(synth,cache,speaker) as cached:
        assert cached('旧句。')==wav
        assert cached('改句。')!=wav
    assert calls==['改句。'] and speaker['clip_cache']==dict(reused=1,synthesized=1)
    with rendering.reusable_clips(synth,cache,dict(speaker,reference_sha256='b'*64)) as cached:
        cached('旧句。')
    assert calls==['改句。','旧句。']
    with sqlite3.connect(cache) as db:
        db.execute("UPDATE clips SET wav=x'0102' WHERE id=?",(key,))
    with rendering.reusable_clips(synth,cache,speaker) as cached, pytest.raises(ValueError,match='摘要'):
        cached('旧句。')
    (tmp_path/paths[0]).write_bytes(b'new model')
    with rendering.reusable_clips(synth,cache,speaker) as cached:
        cached('旧句。')
    assert calls==['改句。','旧句。','旧句。']


def test_incomplete_course_shows_coverage_and_produces_no_audio(tmp_path):
    session, out = tmp_path/'session', tmp_path/'audio'
    sealed_session(session)
    file = session/'manifest.json'
    data = json.loads(file.read_bytes())
    data['planned_stops'] = 7
    file.write_text(json.dumps(data),encoding='utf8')
    assert classroom_view.session_summary(session)['coverage'] == {'available':1, 'total':7}
    with pytest.raises(ValueError, match='未封存'):
        build(session, out, 'system', tmp_path/'unused')
    assert not out.exists()
    data['steps'][0]['status'] = 'failed'
    file.write_text(json.dumps(data),encoding='utf8')
    summary = classroom_view.session_summary(session)
    assert summary['coverage'] == {'available':0,'total':7}
    assert summary['stops'] == []


def test_chinese_narration_reads_signal_and_champion_without_receipt_numbers():
    text = classroom_voice.review_text(dict(available=True, observed='你在 F12 发出 on_my_way，Jayce 击杀 Darius。'))
    assert all(label in text for label in ('正在路上','杰斯','诺手'))
    assert 'F12' not in text and 'on_my_way' not in text
