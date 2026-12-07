from hashlib import sha256
import io
import json
from threading import Thread, current_thread, main_thread

import pytest

from lol_coach import classroom_view, classroom_voice
from lol_coach.file_model_bridge import file_sha256
from scripts import audit_playable_classroom as audit
from scripts import run_classroom
from scripts.render_classroom_audio import build
from test_dialogue_session import sealed_session
from test_render_classroom_audio import small_clip


def test_real_http_checks_each_published_phase_sentence_frame_and_file(tmp_path, monkeypatch):
    session, audio = tmp_path/'session', tmp_path/'track'
    sealed_session(session)
    (session/'execution-review.md').write_text('test')
    edition=session/'classroom-edits.json'
    edition.write_text(json.dumps(dict(schema='classroom-edits/v1',manifest_sha256=file_sha256(session/'manifest.json'),changes={})))
    review=dict(available=True, observed='回到线上。',tradeoff='河道少一个眼。',lesson='等兵线过来。',unknowns=[])
    monkeypatch.setattr(classroom_view,'step_review',lambda *_: review.copy())
    monkeypatch.setattr(classroom_voice,'render_text',small_clip)
    build(session,audio,'system',tmp_path/'unused',teaching_mix=True)
    monkeypatch.setattr(audit,'audit',lambda s:dict(course_complete=True,planned=1,retrospective=dict(with_evidence=1,sealed=1)))

    class Clock:
        end=290
        def __init__(self, raw, source, decision):
            self.source=source
        def frame(self,t):
            return dict(decision=dict(at_seconds=t),facts={})

    replay=tmp_path/'fake.rofl'
    replay.write_bytes(b'synthetic clock')
    monkeypatch.setattr(run_classroom,'ReplayClock',Clock)
    monkeypatch.setattr(classroom_view,'_map',lambda frame,source:dict(at=frame['decision']['at_seconds']))
    server=run_classroom.make_server(session,0,replay=replay,narration=audio,model_api_factory=lambda:None)
    worker=Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        result=audit.verify(session,server.server_port)
        assert result['edition_sha256']==file_sha256(edition)
        assert result['audio_sha256']==file_sha256(audio/'system/course.wav')
        assert result['verified_http_reviews']==result['verified_http_decisions']==1
        assert result['verified_vtt_cues']==result['verified_pcm_cues']==result['cue_count']>1
        assert result['phase_chapters']==dict(decision=1,retrospective=1)
        def stale_review(*_):
            return dict(review,lesson='旧回看。') if current_thread()!=main_thread() else review.copy()
        monkeypatch.setattr(classroom_view,'step_review',stale_review)
        with pytest.raises(ValueError,match='HTTP 事后讲评'):
            audit.verify(session,server.server_port)
        monkeypatch.setattr(classroom_view,'step_review',lambda *_:review.copy())
        original_detail=classroom_view.step_detail
        def stale_decision(*args,**kwargs):
            detail=original_detail(*args,**kwargs)
            if kwargs.get('replay_clock'):
                detail['lesson']['first_step']='旧建议。'
            return detail
        monkeypatch.setattr(classroom_view,'step_detail',stale_decision)
        with pytest.raises(ValueError,match='HTTP 事前讲解'):
            audit.verify(session,server.server_port)
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_detects_shifted_subtitles_wrong_pcm_and_crossed_sentence():
    raw=small_clip('锤石 <Q>。')
    cue=dict(start=0,end=.01,text='锤石 <Q>。',phase='decision',pcm_sha256=sha256(raw[-160:]).hexdigest())
    section=dict(step=1,start=0,end=.01,cues=[cue],oral_sha256=sha256(cue['text'].encode()).hexdigest())
    timeline=dict(frames=80,sample_rate=8000,duration=.01,audio_sha256=sha256(raw).hexdigest(),chapters=[section])
    captions='WEBVTT\n\n00:00:00.000 --> 00:00:00.010\n锤石 &lt;Q&gt;。\n'
    assert audit._verify_media(io.BytesIO(raw),timeline,captions,'edition')==(timeline['audio_sha256'],1)
    for wrong in [captions.replace('.010','.011'),captions.replace('锤石','机器人')]:
        with pytest.raises(ValueError,match='VTT'):
            audit._verify_media(io.BytesIO(raw),timeline,wrong,'edition')
    changed=raw[:-1]+bytes([raw[-1]^0xFF])
    with pytest.raises(ValueError,match='整课 WAV'):
        audit._verify_media(io.BytesIO(changed),timeline,captions,'edition')
    with pytest.raises(ValueError,match='逐句音频摘要'):
        audit._verify_media(io.BytesIO(changed),dict(timeline,audio_sha256=sha256(changed).hexdigest()),captions,'edition')
    assert not audit._matching_editions(section,dict(first_step='另一句。'),dict(available=False))
    cue.pop('pcm_sha256')
    assert audit._verify_media(io.BytesIO(raw),timeline,captions,None)[1]==0
    with pytest.raises(ValueError,match='逐句音频摘要'):
        audit._verify_media(io.BytesIO(raw),timeline,captions,'edition')
