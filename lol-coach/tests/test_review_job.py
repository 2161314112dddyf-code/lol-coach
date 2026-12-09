"""Synthetic restart failures. No provider, network or archived match is required."""
from copy import deepcopy

import pytest

from lol_coach import review_job as job
from lol_coach.model_api import _wire_messages
from lol_coach.reasoning_frame import digest
from lol_coach.review_wire import writer_tool_receipts
from test_round_chain import bundle_at


def prepared(tmp_path,monkeypatch):
    monkeypatch.setattr(job,'ROOT',tmp_path)
    session=tmp_path/'data/private/reasoning_sessions/original'
    session.mkdir(parents=True)
    frames=[bundle_at(12),bundle_at(19)]
    subject=dict(replay_sha256='a'*64,local_team_id=100,match_id='1',local_champion='A')
    sequence=dict(source_sha256='a'*64,team=100,match='1',champion='A',selections=[{'at':12},{'at':19}])
    binding=job.prepare_job(session,frames,sequence,dict(review_model='synthetic',port=11434,lane='bot',target='dragon',
                             max_calls=9,help_seconds=5,catalog_history=True))
    header=dict(job_sha256=binding,backend='api',model='synthetic',perspective='personal',verified_subject=subject,planned_stops=2)
    job.atomic_json(session/'session-header.json',header)
    return session,header,frames


def test_frozen_job_survives_restart_and_rejects_changed_side_actor_clock_or_bytes(tmp_path,monkeypatch):
    session,header,frames=prepared(tmp_path,monkeypatch)
    assert job.load_job(session)[2]==frames
    with job.locked_job(session),pytest.raises(ValueError,match='已有'):
        with job.locked_job(session):
            pytest.fail('Two writers acquired the same course')
    with job.locked_job(session):
        assert job.load_job(session)[0]==header
    with pytest.raises(ValueError,match='原课程'):
        job.load_job(session.parent.parent)
    for key,replacement in [('local_team_id',200),('local_champion','C'),('match_id','2')]:
        changed=deepcopy(header)
        changed['verified_subject'][key]=replacement
        job.snapshot(session/'session-header.json',changed)
        with pytest.raises(ValueError,match='玩家'):
            job.load_job(session)
    job.snapshot(session/'session-header.json',header)
    job.snapshot(session/'job-inputs/02.json',frames[0])
    with pytest.raises(ValueError,match='摘要'):
        job.load_job(session)


def write_stage(directory,messages,schema):
    outgoing=_wire_messages(messages,schema)
    reply={'answer':{'text':'synthetic'}}
    row=dict(usage=[dict(provider='deepseek',completion_tokens=3)],response=reply,response_sha256=digest(reply),
             messages_sha256=digest(outgoing),response_schema_sha256=digest(schema),input_receipts=writer_tool_receipts(outgoing))
    job.atomic_json(directory/'provider-stage-01.json',row)
    return row


def test_only_missing_stage_reaches_writer_and_changed_input_never_leaves_host(tmp_path):
    messages=[{'role':'user','content':'synthetic'}]
    schema={'type':'object'}
    row=write_stage(tmp_path,messages,schema)
    class Writer:
        calls=0
        def complete(self,messages,schema,*,usage):
            self.calls+=1
            return {'answer':{'text':'next'}}
    live=Writer()
    replay=job.RecordedDraft(tmp_path,live)
    with pytest.raises(ValueError,match='不匹配'):
        replay.complete([dict(role='user',content='different')],schema,usage=[])
    assert live.calls==0 and len(replay.rows)==1
    used=[]
    assert replay.complete(messages,schema,usage=used)==row['response'] and used==row['usage']
    assert replay.new_requests==live.calls==0
    assert replay.complete([dict(role='user',content='next')],schema,usage=used)['answer']['text']=='next'
    assert live.calls==replay.new_requests==replay.replayed==1
    offline=job.RecordedDraft(tmp_path)
    offline.complete(messages,schema,usage=[])
    with pytest.raises(ValueError,match='还未收到'):
        offline.complete(messages,schema,usage=[])
    assert offline.new_requests==0 and offline.missing_stage


def test_publication_resumes_after_interrupt_and_conflict_cannot_replace_a_seal(tmp_path,monkeypatch):
    directory=tmp_path/'01'
    directory.mkdir()
    attempt=job.new_attempt(directory)
    row=dict(status='completed')
    for f in ('answer.json','answer.md','claim-review.json','claim-reviews.json','lesson-question.json',
              'damage-receipts.json','result.json','decision-audit-01.json','step.json'):
        job.atomic_json(attempt/f,row)
    job.select_attempt(directory,attempt,row)
    calls=[]
    def verify(directory,header,steps,expected,actual):
        calls.append(actual)
        if len(calls)==1:
            raise ValueError('simulated interruption before seal')
        assert actual==row
    monkeypatch.setattr(job,'_check_seal',verify)
    with pytest.raises(ValueError,match='interruption'):
        job.finish_selection(directory,{},[],{})
    assert not (directory/'sealed-step.json').exists()
    assert job.finish_selection(directory,{},[],{})==row
    assert job.finish_selection(directory,{},[],{})==job.read(directory/'sealed-step.json')
    original=(directory/'sealed-step.json').read_bytes()
    job.snapshot(attempt/'answer.json',{'altered':True})
    with pytest.raises(ValueError,match='改变'):
        job.finish_selection(directory,{},[],{})
    assert (directory/'sealed-step.json').read_bytes()==original


def test_a_candidate_failing_independent_check_leaves_frontier_open(tmp_path,monkeypatch):
    attempt=job.new_attempt(tmp_path)
    def reject(*args,**kwargs):
        raise ValueError('wrong input receipt')
    monkeypatch.setattr(job,'_check_seal',reject)
    with pytest.raises(ValueError,match='wrong input'):
        job.publish_candidate(tmp_path,attempt,{},[],{},dict(status='completed'))
    assert job.read(attempt/'publication-rejection.json')['reason']=='wrong input receipt'
    assert not (tmp_path/'selected-attempt.json').exists() and not (tmp_path/'sealed-step.json').exists()


def test_no_hindsight_before_all_planned_stops_are_sealed(tmp_path):
    from lol_coach.execution_review import finish_execution_review
    row={'status':'completed'}
    job.atomic_json(tmp_path/'manifest.json',dict(job_sha256='synthetic',steps=[row],planned_stops=2))
    with pytest.raises(ValueError,match='不能读取'):
        finish_execution_review(tmp_path,None,None)


def test_offline_job_command_uses_only_its_bound_subject_inputs_and_no_live_provider(tmp_path,monkeypatch):
    import asyncio
    from lol_coach.model_api import ModelAPI
    from scripts import resume_review_job
    session,header,frames=prepared(tmp_path,monkeypatch)
    monkeypatch.setattr(ModelAPI,'from_env',lambda **_:pytest.fail('Offline repair requested a cloud key'))
    monkeypatch.setattr(resume_review_job,'review_model_for',lambda *_,**kw:'on-device')
    async def capture(args,inputs,_sequence,subject,out,writer,reviewer,*,job_header):
        assert args.job_mode=='repair' and args.decisions_only and args.personal_actions and args.baseline is False
        assert (inputs,out,subject,job_header)==(frames,session,header['verified_subject'],header)
        assert writer is None and reviewer=='on-device'
        return 0
    monkeypatch.setattr(resume_review_job,'run_frozen',capture)
    assert asyncio.run(resume_review_job.resume(session,write=False,timeout=180))==0


def test_player_job_does_not_retry_when_a_runner_fails_before_creating_an_attempt(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from scripts import review_match
    attempt=tmp_path/'01/attempts/01'
    attempt.mkdir(parents=True)
    job.atomic_json(attempt/'result.json',{'status':'invalid_answer'})
    calls=[]
    def failed(command,**kw):
        calls.append(command)
        return SimpleNamespace(returncode=2)
    monkeypatch.setattr(review_match.subprocess,'run',failed)
    assert review_match.finish_job(['python'],tmp_path,None,None).returncode==2
    assert calls==[['python','scripts.resume_review_job',tmp_path,'--write']]


def test_revision_preserves_the_prefix_and_only_the_original_writer_at_the_failed_stop(tmp_path,monkeypatch):
    from lol_coach import round_chain
    original,header,frames=prepared(tmp_path,monkeypatch)
    job.atomic_json(original/'reviewer-qualification.json',{'example':True})
    for step,frame in enumerate(frames,1):
        directory=original/f'{step:02}'
        attempt=directory/'attempts'/'01'
        attempt.mkdir(parents=True)
        for name,value in [('bundle.json',frame),('answer.json',{'old':step}),('selected-attempt.json',{'files':{'answer.json':'example'}}),
                           ('sealed-step.json',{'status':'completed','n':step}),('provider-stage-01.json',{'original':step}),
                           ('execution.json',{'hindsight':True})]:
            job.atomic_json(directory/name,value)
        job.atomic_json(attempt/'result.json',{'status':'completed'})
    monkeypatch.setattr(job,'first_teaching_issue',lambda p:(2,{'$.immediate_action':'缺少分支'}) if p==original else None)
    monkeypatch.setattr(round_chain,'attach_previous_plan',lambda frame,*args,**kwargs:frame)
    monkeypatch.setattr(job,'sealed_step',lambda s,i,h,rows,b:(job.read(s/f'{i:02}'/'sealed-step.json'),{'old':i}))
    child=job.teaching_revision(original)
    assert child!=original and job.teaching_revision(original)==child
    assert job.read(child/'01'/'answer.json')=={'old':1}
    assert job.read(child/'02'/'provider-stage-01.json')=={'original':2}
    assert not (child/'01'/'execution.json').exists() and not (child/'02'/'answer.json').exists()
    assert job.verify_revision(child,job.load_job(child)[1])['inherited_sealed_stops']==1
    assert [r['first_reassessed_stop'] for r in job.verified_revision_history(child,job.load_job(child)[1])]==[2]
    job.snapshot(child/'01'/'answer.json',{'changed':True})
    with pytest.raises(ValueError,match='前缀'):
        job.teaching_revision(original)
    assert job.read(original/'01'/'answer.json')=={'old':1}


def test_player_entrypoint_recovers_a_rejected_hindsight_draft_offline(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from scripts import review_match
    (tmp_path/'01').mkdir()
    job.atomic_json(tmp_path/'01'/'execution-candidate.json',{'draft':'synthetic'})
    job.atomic_json(tmp_path/'session-header.json',{'model':'synthetic'})
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=int('scripts.finish_personal_review' in command and
                                             '--existing-drafts-only' not in command))
    monkeypatch.setattr(review_match.subprocess,'run',run)
    assert review_match.finish_job(['python'],tmp_path,'sequence','replay').returncode==0
    assert len(commands)==3 and commands[-1]==[*commands[-2],'--existing-drafts-only']
    job.atomic_json(tmp_path/'01'/'execution-receipt.json',{'sealed':'synthetic'})
    commands.clear()
    assert review_match.finish_job(['python'],tmp_path,'sequence','replay').returncode==1
    assert len(commands)==2
