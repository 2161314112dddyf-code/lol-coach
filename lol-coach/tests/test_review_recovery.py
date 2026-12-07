import json
from copy import deepcopy
import pytest

from lol_coach import review_recovery as recovery
from lol_coach.file_model_bridge import atomic_json
from test_dialogue_session import sealed_session


def test_interrupted_course_reuses_only_a_verified_contiguous_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, 'ROOT', tmp_path)
    source = tmp_path/'data/private/reasoning_sessions/original'
    bundle, answer = sealed_session(source)
    manifest = json.loads((source/'manifest.json').read_bytes())
    directory = source/'01'
    atomic_json(source/'session-header.json', dict(manifest, steps=[], planned_stops=3, run_signature='v1'))
    atomic_json(directory/'sealed-step.json', manifest['steps'][0])
    (source/'03').mkdir()
    atomic_json(source/'03/sealed-step.json', manifest['steps'][0])
    atomic_json(directory/'result.json', dict(status='completed', validation={'status':'PASS'}, answer=answer))
    for name in ('damage-receipts','lesson-question','claim-reviews'):
        atomic_json(directory/(name+'.json'), {})
    (directory/'answer.md').write_text('lesson')
    (directory/'execution-answer.json').write_text('posterior')
    (source/'manifest.json').unlink()
    index = recovery.read_prefix(source,'v1')
    assert len(index['steps']) == 1
    target = tmp_path/'copied'
    target.mkdir()
    assert recovery.copy_checkpoint(source,target,1,index,bundle) == answer
    assert not (target/'execution-answer.json').exists()
    with pytest.raises(ValueError, match='改变'):
        recovery.read_prefix(source,'v2')
    with pytest.raises(ValueError, match='改变'):
        recovery.copy_checkpoint(source,target,1,index,{})
    (directory/'answer.json').write_text('{}')
    with pytest.raises(ValueError, match='审核'):
        recovery.copy_checkpoint(source,target,1,index,bundle)


def test_revalidation_pins_specific_original_run_and_rejects_foreign_evidence_before_copy(tmp_path,monkeypatch):
    monkeypatch.setattr(recovery,'ROOT',tmp_path)
    source = tmp_path/'data/private/reasoning_sessions/current'
    original,_ = sealed_session(source)
    manifest = json.loads((source/'manifest.json').read_bytes())
    header = dict(manifest, steps=[],planned_stops=4,run_signature='old-code',backend='api',variant='round_tools',
                  model='deepseek-flash',history='catalog',max_calls=5)
    atomic_json(source/'session-header.json',header)
    sealed = source/'01/sealed-step.json'
    atomic_json(sealed, manifest['steps'][0])
    sha = recovery.file_sha256(source/'session-header.json')
    current = dict(header,run_signature='improved-code',max_calls=9)
    index = recovery.revalidation_prefix(source,sha,current)
    assert len(index['steps']) == 1
    with pytest.raises(ValueError,match='摘要'):
        recovery.revalidation_prefix(source,'wrong',current)
    with pytest.raises(ValueError,match='视角'):
        recovery.revalidation_prefix(source,sha,dict(current,verified_subject={'local_team_id':200}))
    target = tmp_path/'new'
    target.mkdir()
    for change in ('evidence','previous_answer'):
        changed = deepcopy(original)
        if change=='evidence':
            changed['frame']['facts'].clear()
        else:
            changed['frame']['task']['previous_plan']={'previous_answer_sha256':'somebody-elses-draft'}
        with pytest.raises(ValueError,match='上一回合答卷已改变'):
            recovery.revalidate_checkpoint(source,target,1,index,changed,None)
        assert list(target.iterdir()) == []
    sealed.write_text(json.dumps(dict(manifest['steps'][0],reused_from='earlier-course')))
    with pytest.raises(ValueError,match='本轮原始'):
        recovery.revalidation_prefix(source,sha,current)


def test_revalidation_rejects_replaced_tool_and_an_earlier_provider_record(tmp_path):
    import os
    from lol_coach.round_tools import round_call
    from test_personal_episode import pair
    bundle,_ = pair()
    receipt = round_call(bundle,'review_personal_action',{})
    row = dict(name='review_personal_action',content=receipt)
    result = dict(trace=[dict(event='tool_results',origin='host_prefetch',results=[row])],reference_reads=[])
    assert recovery._verify_tools(bundle,result)[0]['name']=='review_personal_action'
    row['content'] = {'another_game':True}
    with pytest.raises(ValueError,match='复算已改变'):
        recovery._verify_tools(bundle,result)
    folder=tmp_path/'01'
    folder.mkdir()
    atomic_json(tmp_path/'session-header.json',{})
    stage=folder/'provider-stage-01.json'
    atomic_json(stage,{'response':'earlier'})
    os.utime(stage, (100,100))
    with pytest.raises(ValueError,match='早于本轮开始'):
        recovery._verify_author(folder,{},result,bundle['frame'],None)
