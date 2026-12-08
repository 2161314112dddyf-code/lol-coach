import json
import os

from scripts import run_classroom


def test_newest_complete_player_course_must_have_matching_audio_and_role(tmp_path,monkeypatch):
    rows={}
    def candidate(name,order,*,team=100,role='UTILITY',passed=True,voice=True):
        folder=tmp_path/'reasoning_sessions'/('personal-'+name)
        folder.mkdir(parents=True)
        (folder/'manifest.json').write_text('{}')
        report=folder/'release-audit.json'
        report.write_text(json.dumps(dict(session=folder.name,planned=3,finished=3,autonomous_course_complete=passed)))
        os.utime(report,(order,order))
        audio=tmp_path/(folder.name+'-audio')
        audio.mkdir()
        (audio/'course-binding.json').write_text('{"edition":"complete_review"}')
        rows[folder]=dict(team=team,role=role,stops=[1,2,3],voice=voice)
        return folder,audio
    candidate('older',1)
    valid=candidate('ready',2)
    candidate('different-side',3,team=200)
    candidate('different-player-role',4,role='TOP')
    candidate('rejected',5,passed=False)
    candidate('wrong-audio',6,voice=False)
    monkeypatch.setattr(run_classroom.classroom_view,'session_summary',rows.__getitem__)
    monkeypatch.setattr(run_classroom.classroom_narration,'track',
                        lambda audio,engine,summary,sha,session: audio if summary['voice'] and engine=='neural' else None)
    assert run_classroom.latest_narrated_course(tmp_path,'blue','support')==valid
    assert run_classroom.latest_narrated_course(tmp_path,'red','jungle') is None
    session,old=valid
    (old/'course-binding.json').write_text('{"edition":"teaching_excerpt"}')
    new=tmp_path/(old.name+'-neural-new')
    new.mkdir()
    (new/'course-binding.json').write_text('{"edition":"complete_review"}')
    assert run_classroom.latest_narrated_course(tmp_path,'blue','support')==(session,new)
