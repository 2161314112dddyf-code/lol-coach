from types import SimpleNamespace

from scripts import review_match, run_review_agent


def test_player_entrypoint_uses_an_independent_editor_and_a_continuous_chain(monkeypatch, tmp_path):
    subject=dict(replay_sha256='a'*64,match_id='1',local_team_id=100,local_champion='Pantheon',
                 roster=[dict(team_id=100,champion='Pantheon',assigned_role='UTILITY')])
    monkeypatch.setattr(review_match,'load_review_subject',lambda *_:subject)
    monkeypatch.setattr(run_review_agent,'read_json',lambda _:dict(source_sha256='a'*64,match='1',team=100,champion='Pantheon'))
    monkeypatch.setattr(run_review_agent,'match_sequence_paths',lambda _:['frame'])
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence','s',
                        '--local-editor','--revalidate-from',str(tmp_path),'--source-header-sha256','b'*64])
    commands=[]
    voices=[]
    def narrate(session, engine):
        target=tmp_path/'audio'
        voices.append((session,engine,target))
        return target, dict(chapters=1,verified_vtt_cues=5)
    monkeypatch.setattr(review_match,'publish',narrate)
    def capture(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(review_match.subprocess,'run',capture)
    assert review_match.main() == 0
    command,archive_gate=commands
    assert 'scripts.audit_course_run' in archive_gate and '--require-course' in archive_gate
    assert '--local-judge' in command and '--local-editor' in command and '--continue-on-error' not in command
    assert command[command.index('--source-header-sha256')+1] == 'b'*64
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence','s'])
    assert review_match.main()==0
    command,live_gate=commands[-2:]
    assert 'scripts.audit_fresh_course' in live_gate and live_gate[live_gate.index('--require')+1]=='autonomous-course'
    assert '--local-judge' not in command and '--local-editor' not in command and '--continue-on-error' not in command
    assert command[command.index('--review-model')+1]=='qwen3:4b-instruct'
    assert [v[1] for v in voices]==['neural','neural']

    commands.clear()
    monkeypatch.setattr(review_match.sys,'argv',
                        ['review_match','--replay','r','--game-log','g','--sequence','s','--serve','--voice-engine','system'])
    assert review_match.main()==0
    _,gate,serve=commands
    assert 'scripts.audit_fresh_course' in gate
    assert voices[-1][1]=='system'
    assert serve[serve.index('--narration')+1]==voices[-1][2]
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence','s','--text-only'])
    assert review_match.main()==0 and len(voices)==3
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence','s','--prepare-only'])
    assert review_match.main()==0 and len(voices)==3
    commands.clear()
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence','s'])
    def broken_receipt(command,**kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=2 if 'scripts.audit_fresh_course' in command else 0)
    monkeypatch.setattr(review_match.subprocess,'run',broken_receipt)
    assert review_match.main()==2 and len(commands)==2 and len(voices)==3


def test_player_only_opens_the_media_that_passed_publication(monkeypatch,tmp_path):
    import json
    subject=dict(replay_sha256='a'*64,match_id='1',local_team_id=100,local_champion='Pantheon',
                 roster=[dict(team_id=100,champion='Pantheon',assigned_role='UTILITY')])
    monkeypatch.setattr(review_match,'ROOT',tmp_path)
    monkeypatch.setattr(review_match,'uuid4',lambda:SimpleNamespace(hex='a'*32))
    monkeypatch.setattr(review_match,'load_review_subject',lambda *_:subject)
    monkeypatch.setattr(run_review_agent,'match_sequence_paths',lambda _:['frame'])
    sequence=tmp_path/'sequence.json'
    sequence.write_text(json.dumps(dict(source_sha256='a'*64,match='1',team=100,champion='Pantheon')))
    session=tmp_path/'data/private/reasoning_sessions/personal-aaaaaaaaaaaa'
    session.mkdir(parents=True)
    (session/'manifest.json').write_text('{}')
    target=tmp_path/'data/private/personal-aaaaaaaaaaaa-audio'
    target.mkdir()
    def publish(selected,engine):
        assert selected==session and engine=='neural'
        return target,dict(chapters=1,verified_vtt_cues=5)
    monkeypatch.setattr(review_match,'publish',publish)
    monkeypatch.setattr(review_match.sys,'argv',['review_match','--replay','r','--game-log','g','--sequence',str(sequence),'--serve'])
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(review_match.subprocess,'run',run)
    assert review_match.main()==0 and any('scripts.run_classroom' in c for c in commands)
    assert all('scripts.render_classroom_audio' not in c for c in commands)
    def bad_audio(*_):
        raise ValueError('字幕与声音不一致')
    monkeypatch.setattr(review_match,'publish',bad_audio)
    commands.clear()
    assert review_match.main()==2 and all('scripts.run_classroom' not in c for c in commands)
