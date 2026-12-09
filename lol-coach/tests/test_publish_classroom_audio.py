import json
import subprocess

import pytest

from lol_coach import classroom_view, classroom_voice
from scripts import publish_classroom_audio as publication
from scripts.render_classroom_audio import build
from test_dialogue_session import sealed_session
from test_render_classroom_audio import small_clip


def test_headless_publication_verifies_full_text_pcm_recovery_and_changed_editions(tmp_path, monkeypatch):
    session = tmp_path/'source'
    sealed_session(session)
    (session/'execution-review.md').write_text('synthetic review')
    (session/'execution-course.json').write_text('{}')
    monkeypatch.setattr(publication, 'ROOT', tmp_path)
    monkeypatch.setattr(publication, 'audit', lambda _: dict(course_complete=True))
    monkeypatch.setattr(classroom_voice, 'render_text', small_clip)
    review = dict(available=True, observed='回到线旁。', tradeoff='河道少一个眼。',
                  lesson='等下一波兵。', unknowns=[])
    monkeypatch.setattr(classroom_view, 'step_review', lambda *_: review.copy())
    rendered = []
    def synth(s, target, engine, cache):
        rendered.append(target)
        build(s, target, engine, tmp_path/'unused', with_review=True)
    monkeypatch.setattr(publication, 'render', synth)
    first, receipt = publication.publish(session, 'system')
    assert len(rendered)==1 and receipt['chapters']==1 and receipt['phase_cues']['retrospective']>0
    assert receipt['verified_vtt_cues']==receipt['verified_pcm_cues']>1
    assert json.loads((first/'narration-audit.json').read_bytes())==receipt
    assert publication.publish(session,'system')==(first,receipt) and len(rendered)==1
    old=(first/'system/course.wav').read_bytes()
    review['lesson']='女警后撤就停。'
    with pytest.raises(ValueError,match='正式课堂文字'):
        publication.publish(session,'system',output=first)
    second,updated=publication.publish(session,'system')
    assert second!=first and (first/'system/course.wav').read_bytes()==old
    assert updated['audio_sha256']!=receipt['audio_sha256']
    assert publication.publish(session,'system')==(second,updated) and len(rendered)==2
    (second/'system/course.vtt').write_text('WEBVTT\n旧字幕',encoding='utf-8')
    with pytest.raises(ValueError,match='音轨'):
        publication.publish(session,'system',output=second)
    monkeypatch.setattr(publication,'audit',lambda _:dict(course_complete=False))
    with pytest.raises(ValueError,match='整局讲义'):
        publication.publish(session,'system')


def test_incomplete_or_bad_render_never_becomes_a_playable_output(tmp_path, monkeypatch):
    session=tmp_path/'source'
    target=tmp_path/'published'
    monkeypatch.setattr(publication,'audit',lambda _:dict(course_complete=True))
    def broken_render(session, stage, engine, cache):
        stage.mkdir()
        (stage/'incomplete.wav').write_bytes(b'partial')
        raise subprocess.CalledProcessError(2,'test renderer')
    monkeypatch.setattr(publication,'render',broken_render)
    with pytest.raises(subprocess.CalledProcessError):
        publication.publish(session,'neural',output=target)
    assert not target.exists()
    monkeypatch.setattr(publication,'render',lambda s,stage,e,c: stage.mkdir())
    with pytest.raises((OSError,ValueError)):
        publication.publish(session,'neural',output=target)
    assert not target.exists()


def test_only_neural_renderer_receives_the_sentence_cache(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(publication.subprocess,'run',lambda cmd,**opts: calls.append(cmd))
    for engine in ('neural','system'):
        publication.render(tmp_path/'course',tmp_path/'track',engine,tmp_path/'clips.sqlite')
    assert '--clip-cache' in calls[0] and '--clip-cache' not in calls[1]
    assert all('--with-review' in cmd for cmd in calls)
