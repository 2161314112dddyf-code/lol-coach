"""Synthetic cases exercise the normal writer, tool, reviewer, repair and seal boundaries."""
from copy import deepcopy
import json
from io import BytesIO
from types import SimpleNamespace

import pytest

from lol_coach.autonomous_review import (AutonomousReview, EDIT, POLICY, _inspect, _revision,
    hindsight_reviewer, verify_edit, verify_history, verdict)
from lol_coach.reasoning_frame import digest
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.review_model import LocalReviewModel
from lol_coach.round_tools import round_call
from test_personal_episode import pair


def test_lost_listener_recovers_and_checks_the_original_weights_before_retry(monkeypatch):
    import urllib.error
    reviewer=LocalReviewModel(recover_service=True)
    reviewer.model_digest='a'*64
    calls=[]
    def open_local(request,timeout):
        endpoint=request.full_url.rsplit('/',1)[-1]
        calls.append(endpoint)
        if len(calls)==1:
            raise urllib.error.URLError(ConnectionRefusedError())
        payload={'tags':{'models':[{'name':reviewer.model,'digest':'a'*64}]},
                 'show':{'details':{'format':'gguf'}},'chat':{'done':True}}[endpoint]
        return BytesIO(json.dumps(payload).encode())
    monkeypatch.setattr(reviewer.http,'open',open_local)
    monkeypatch.setattr(reviewer,'_restore_service',lambda:calls.append('restore'))
    monkeypatch.setattr('lol_coach.review_model.time.sleep',lambda duration:None)
    assert reviewer._call('chat',{'message':'synthetic'})=={'done':True}
    assert calls==['chat','restore','tags','show','chat']
    reviewer.model_digest='b'*64
    calls.clear()
    with pytest.raises(RuntimeError,match='摘要不一致'):
        reviewer._call('chat',{'message':'synthetic'})
    assert calls==['chat','restore','tags','show']


def synthetic_judgment(source,line):
    from lol_coach.review_model import claim_sources
    key,observed=next(claim_sources(source))
    return dict(quote=line.split('。')[0]+'。' if '。' in line else line,source_key=key,observed=observed,
                reason='本测试的冻结记录与这项断言矛盾。',vote='ERROR')


class Independent:
    adjudicate=staticmethod(synthetic_judgment)
    def classify(self,source,line):
        return 'ERROR' if '队友肯定跟上' in line else 'OK'

    def identity(self):
        return {'model':'synthetic:reviewer','weights_sha256':'f'*64}

    def complete(self, instructions, packet, schema):
        if instructions==EDIT:
            return dict(resolved=True,fields={key:dict(value='先看队友的位置，再决定是否往前。',
                             reason='等待可观察的跟进条件。') for key in packet['fields']})
        wrong = [key for key,line in packet['lines'].items() if '队友肯定跟上' in line['text']]
        extra = {}
        if 'groups' in packet:
            extra['a_checks'] = {g:dict(line=lines[0],source=next(iter(packet['evidence'])),comparison='对照本帧已知位置。')
                                 for g,lines in packet['groups'].items()}
        return dict(verdict='reject' if wrong else 'pass',issues=[
            dict(line=key,source=next(iter(packet['evidence'])),reason='现有位置无法证明承诺跟随。') for key in wrong],**extra)


def exercise(tmp_path):
    bundle, answer = pair()
    answer['immediate_action'] = '队友肯定跟上，所以你直接进去。'
    worker = AutonomousReview(bundle,Independent(),tmp_path)
    def write(_):
        return dict(answer=deepcopy(answer))
    write.correct_sentence = lambda *_:None
    write.local_edit,write.edit_policy = worker.edit,POLICY
    result = run_reasoning(bundle,write,round_tool_call=lambda n,a:round_call(bundle,n,a),
                           prefetch_personal_action=True,max_calls=4,max_repairs=3,
                           separate_evidence_repairs=True,answer_review=worker.review)
    return bundle,answer,result


def test_no_file_responder_and_every_edit_returns_to_reviewer(tmp_path):
    bundle,first,result = exercise(tmp_path)
    assert result['status']=='completed',result['error']
    checks = [e['result'] for e in result['trace'] if e['event']=='evidence_review']
    assert [c['accepted'] for c in checks]==[False,True]
    assert len([e for e in result['trace'] if e['event']=='model_request'])==1
    assert first['immediate_action']!=result['answer']['immediate_action']
    assert checks[-1]['answer_sha256']==digest(result['answer'])
    assert not list(tmp_path.rglob('requests'))
    (tmp_path/'claim-review.json').write_text(json.dumps(checks[-1]),'utf-8')
    (tmp_path/'claim-reviews.json').write_text(json.dumps(checks),'utf-8')
    policy = dict(method=POLICY,**Independent().identity())
    verify_history(tmp_path,bundle,result,policy)
    verify_edit(tmp_path,1,bundle['frame'],first,result['trace'],2)
    path = tmp_path/'decision-audit-02.json'
    record = json.loads(path.read_bytes())
    record['verdict'][-1]['vote']='ERROR'
    path.write_text(json.dumps(record),'utf-8')
    with pytest.raises(ValueError):
        verify_history(tmp_path,bundle,result,policy)


@pytest.mark.parametrize('bad',[
    {'verdict':'uncertain','issues':[]}, {'verdict':'pass','issues':[{}]},
    {'verdict':'reject','issues':[{'line':'L2','source':'scene','reason':'wrong'}]},
    {'verdict':'reject','issues':[{'line':'L1','source':'unseen','reason':'wrong'}]},
    {'verdict':'reject','issues':[{'line':'L1','source':'L1','reason':'wrong'}]}])
def test_uncertain_or_unbound_judgment_never_seals(bad):
    with pytest.raises(ValueError):
        verdict(bad,dict(lines={'L1':dict(field='$.lesson',text='原句')},evidence={'scene':1}))


def test_always_approving_reviewer_cannot_start_a_course():
    from lol_coach.autonomous_review import qualify
    with pytest.raises(ValueError,match='不能签收'):
        qualify(Independent())


def test_lookup_supplies_real_evidence_then_reviews_again():
    requests=[]
    class Look:
        adjudicate=staticmethod(synthetic_judgment)
        def classify(self,source,line):
            assert source=={'ready':False} and line=='现在开大'
            return 'ERROR'
        def complete(self,_,packet,schema):
            requests.append(deepcopy(packet))
            if len(requests)==1:
                return dict(verdict='lookup',issues=[],lookup=['skill'])
            return dict(a_checks={'lesson':dict(line='L1',source='skill',comparison='目前技能记录仍有冷却。')},
                        verdict='reject',issues=[dict(line='L1',source='skill',reason='技能记录有冷却。')])
    issues, replies = _inspect(Look(),dict(lines={'L1':dict(field='$.lesson',text='现在开大')},evidence={}),
                               {'skill':{'ready':False}}, {'skill':'本人大招'})
    assert len(issues)==1 and len(replies)==3
    assert 'skill' not in requests[0]['evidence'] and requests[1]['evidence']=={'skill':{'ready':False}}


def test_provisional_pass_with_lookup_actually_reads_evidence():
    class Reader(Independent):
        def complete(self,rules,packet,schema):
            if 'skill' not in packet['evidence']:
                return dict(verdict='pass',lookup=['skill'],issues=[])
            return dict(verdict='pass',lookup=[],issues=[],a_checks={'lesson':dict(line='L1',source='skill',comparison='先看图标再决定。')})
    issues,records=_inspect(Reader(),dict(lines={'L1':dict(field='$.lesson',text='先看技能图标。')},evidence={}),
                            {'skill':{'ready':None}},{'skill':'当前技能'})
    assert not issues and records[0]['lookup']==['skill'] and records[1]['a_checks']['lesson']['source']=='skill'


def test_unmodified_rejection_survives_a_new_selection():
    packet=dict(evidence={'S1':'只有移动指令'},lines={
        'L1':dict(field='$.immediate_action',text='先看自己在哪里。'),
        'L2':dict(field='$.recommendation.why',text='你已经在河道草里。')},
        previous_findings=[dict(field='$.recommendation.why',text_sha256=digest('你已经在河道草里。'),
                                source_id='S1',source_field=None,reason='指令没有确认到达。')])
    issues,log=_inspect(Independent(),packet,{}, {})
    assert len(issues)==1 and issues[0].startswith('$.recommendation.why 原句')
    assert any(row.get('unchanged_rejection') for row in log)


def test_changed_cited_fact_reopens_verbatim_claim_and_requires_adjudication():
    line='你已经到了河道。'
    previous=dict(field='$.immediate_action',text_sha256=digest(line),source_id='S1',source_field=None,
                  pair_sha256=digest(['只看到移动指令。',line]),reason='原证据只确认指令。')
    packet=dict(evidence={'S1':'本次位置观测确认你已到河道。'},lines={'L1':dict(field='$.immediate_action',text=line)},
                previous_findings=[previous])
    class Reader(Independent):
        def adjudicate(self,source,claim):
            return {**synthetic_judgment(source,claim),'vote':'OK','reason':'位置观测确认已经到达。'}
    issues,log=_inspect(Reader(),packet,{}, {})
    assert not issues and log[-1]['judgment']['vote']=='OK'
    packet['evidence']['S1']='只看到移动指令。'
    issues,log=_inspect(Reader(),packet,{}, {})
    assert issues and log[-1]['unchanged_rejection']


def test_several_rejected_sentences_can_be_corrected_one_at_a_time(tmp_path):
    bundle,answer = pair()
    answer.update(objective='队友肯定跟上，直接进场。',immediate_action='队友肯定跟上，就先手。')
    worker=AutonomousReview(bundle,Independent(),tmp_path)
    def writer(_):
        return dict(answer=deepcopy(answer))
    edits=[]
    def single(frame,card,errors):
        updated=deepcopy(card)
        key=errors[0]['message'].split(' 原句')[0].removeprefix('$.')
        updated[key]='先看队友的位置，再决定是否往前。'
        edits.append(key)
        return updated
    writer.correct_sentence=single
    writer.edit_policy=POLICY
    writer.local_edit=lambda *_:pytest.fail('逐句纠错可用时不应整表重写')
    result=run_reasoning(bundle,writer,round_tool_call=lambda n,a:round_call(bundle,n,a),
                         prefetch_personal_action=True,max_calls=4,max_repairs=3,
                         separate_evidence_repairs=True,answer_review=worker.review)
    assert result['status']=='completed',result['error']
    assert set(edits)=={'objective','immediate_action'}
    assert [e['result']['accepted'] for e in result['trace'] if e['event']=='evidence_review']==[False,False,True]


def test_current_positions_require_current_champion_evidence():
    from lol_coach.autonomous_review import _current_source
    sources={'scene.lanes':[], 'scene.relative_positions':{}, 'previous_plan':{}}
    for proposed in ('scene.lanes','previous_plan'):
        assert _current_source(dict(field='$.immediate_action',text='改向女警，回到同屏的一侧。'),
                               proposed,sources)=='scene.relative_positions'
    assert _current_source(dict(field='$.continuation.reason',text='上一次先接下路兵线。'),
                           'previous_plan',sources)=='previous_plan'
    assert _current_source(dict(field='$.objective',text='核对这波有几只远程兵。'),
                           'scene.lanes',sources)=='scene.lanes'


def test_autonomous_budget_follows_the_actual_field_and_still_stops_a_repeated_mistake():
    from lol_coach.autonomous_review import _at,_path
    bundle,answer=pair()
    paths=['$.objective','$.immediate_action','$.recommendation.why','$.options[0].action']
    def simulate(rejected):
        pending=list(rejected)
        def writer(_):return dict(answer=deepcopy(answer))
        def review(result):
            if not pending:return dict(accepted=True,issues=[])
            field=pending.pop(0)
            return dict(accepted=False,issues=[field+' 原句需要核对。'])
        def correct(_,card,errors):
            path=_path(errors[0]['message'].split(' 原句')[0])
            updated=deepcopy(card)
            parent=_at(updated,path[:-1]);parent[path[-1]]+=' 先看清站位。'
            return updated
        writer.correct_sentence=correct
        writer.edit_policy=POLICY
        return run_reasoning(bundle,writer,round_tool_call=lambda n,a:round_call(bundle,n,a),
                 prefetch_personal_action=True,max_calls=9,max_repairs=3,separate_evidence_repairs=True,answer_review=review)
    result=simulate(paths)
    assert result['status']=='completed',result['error']
    repeated=simulate([paths[0]]*4)
    assert repeated['status']=='invalid_answer' and repeated['model_calls']==4


def test_partial_progress_only_changes_the_named_fields():
    answer={'immediate_action':'旧句','objective':'等待条件'}
    targets={'E1':dict(path=['immediate_action'],original='旧句'),'E2':dict(path=['objective'],original='等待条件')}
    patch=_revision(answer,targets,dict(edits=[dict(id='E1',value_json='"新句"',reason='修正依据'),
                                               dict(id='E2',value_json='"等待条件"',reason='仍待核对')]))
    assert [e['path'] for e in patch['edits']]==[['immediate_action']]


def test_forged_tool_receipt_stops_before_model(tmp_path):
    bundle,answer = pair()
    trace = [dict(event='tool_results',origin='host_prefetch',results=[
        dict(name='review_personal_action',content={'forged':True})])]
    with pytest.raises(ValueError, match='复算'):
        AutonomousReview(bundle,None,tmp_path).review(dict(answer=answer,trace=trace,reference_reads=[]))


def test_unknown_timing_downgrades_only_the_recommendation(tmp_path):
    from lol_coach.autonomous_review import _adjustments, _edit_context
    from lol_coach.local_decision_edit import apply_frame_edits
    bundle,answer = pair()
    frame=bundle['frame']
    answer['facts_used'].append(dict(fact_id='ally_hp',value=frame['facts']['ally_hp']['value']))
    answer['recommendation']['confidence']='supported'
    error=[dict(path='$.recommendation.confidence',message='存在未知时间或条件依赖，只能给条件推荐。')]
    targets=_adjustments(frame,answer,error)
    reviewer=AutonomousReview(bundle,None,tmp_path)
    patch=reviewer._edit_fields(frame,answer,targets,_edit_context(frame,answer,[],targets))
    corrected=apply_frame_edits(frame,answer,patch)
    expected=deepcopy(answer)
    expected['recommendation']['confidence']='conditional'
    assert corrected==expected


def test_visible_teammate_is_not_an_observed_follow_up(tmp_path):
    from lol_coach.autonomous_review import _adjustments, _edit_context
    from lol_coach.local_decision_edit import apply_frame_edits
    from lol_coach.review_wire import bind_ally_observations
    from lol_coach.decision_contract import output_schema
    bundle,answer=pair()
    frame=bundle['frame']
    actor=next(r['entity_id'] for r in frame['lineup'] if r['relation']=='ally' and r['entity_id']!=frame['decision']['player_entity_id'])
    req=dict(actor_id=actor,required_action='和我一起向前走',status='observed',fact_refs=['ally_hp'])
    answer['options'][0]['ally_requirements']=[req]
    need='$.options[0].ally_requirements[0]'
    errors=[dict(path=need+'.action_key',message='已观测行动必须提供与事实匹配的 action_key。'),
            dict(path=need+'.fact_refs',message='已观测行动必须引用同一队友、同一 action_key 的当前行动观测。')]
    def edit():
        targets=_adjustments(frame,answer,errors)
        assert [t['path'] for t in targets.values()]==[['options',0,'ally_requirements',0]]
        patch=AutonomousReview(bundle,None,tmp_path)._edit_fields(frame,answer,targets,_edit_context(frame,answer,[],targets))
        return apply_frame_edits(frame,answer,patch)['options'][0]['ally_requirements'][0]
    schema=output_schema(frame)['properties']['options']['items']
    bind_ally_observations(schema,frame,frame['facts'])
    fields=schema['properties']['ally_requirements']['items']['properties']
    assert 'observed' not in fields['status']['enum'] and 'action_key' not in fields
    assert edit()==dict(req,status='conditional')
    frame['facts']['follow']=dict(entity_id=actor,field='action_observation',temporal_scope='observed_action',
                                 value=dict(action_key='advance',status='in_progress'),observed_at_seconds=20)
    req['action_key']='advance'
    assert edit()==dict(req,fact_refs=['follow'])
    schema=output_schema(frame)['properties']['options']['items']
    bind_ally_observations(schema,frame,frame['facts'])
    proof=schema['properties']['ally_requirements']['items']['anyOf'][1]['properties']
    assert proof['actor_id']=={'const':actor} and proof['action_key']=={'const':'advance'}
    assert proof['fact_refs']=={'contains':{'enum':['follow']}}


def test_one_uncertain_field_cannot_discard_a_supported_independent_edit():
    from lol_coach.autonomous_review import _typed_edits
    seen=[]
    class Split:
        def complete(self,rules,packet,schema):
            keys=list(packet['fields'])
            seen.append((keys,list(packet['evidence'])))
            if keys==['E1']:
                return dict(resolved=True,fields={'E1':dict(value='看女警是否已经靠过来。',reason='能看见她还须观察其行动。')})
            return dict(resolved=False,fields={})
    card=dict(immediate_action='队友一定会跟。',change='塔姆不见了。')
    targets={key:dict(path=[path],original=card[path],issues=['核对原句']) for key,path in
             [('E1','immediate_action'),('E2','change')]}
    reply=_typed_edits(Split(),dict(evidence={'E1':{'队友':'可见'},'E2':{'对手':'未知'}}),targets)
    patch=_revision(card,targets,reply)
    assert [row['path'] for row in patch['edits']]==[['immediate_action']]
    assert seen==[(['E1','E2'],['E1','E2']),(['E1'],['E1']),(['E2'],['E2'])]


def test_local_editor_only_receives_the_rejected_part_and_keeps_the_preceding_move(tmp_path):
    from lol_coach.autonomous_review import _adjustments, _edit_context
    from lol_coach.local_decision_edit import apply_frame_edits
    bundle,answer=pair()
    frame=bundle['frame']
    first='把下一段落点改到女警旁边；'
    wrong='她已经决定和我一起上。'
    answer['immediate_action']=first+wrong
    issue=f'$.immediate_action 原句“{first}{wrong}”。“{wrong}”与记录“只有队友位置”对照：不能确认她已跟。（依据 scene.relative_positions）'
    targets=_adjustments(frame,answer,[dict(path='evidence',message=issue)])
    class SentenceEditor:
        def complete(self,rules,packet,schema):
            assert packet['fields']['E1']['original']==wrong
            return dict(resolved=True,fields={'E1':dict(value='等她真的向前走再接。',reason='需要看她的下一步。')})
    patch=AutonomousReview(bundle,SentenceEditor(),tmp_path)._edit_fields(
        frame,answer,targets,_edit_context(frame,answer,[],targets))
    revised=apply_frame_edits(frame,answer,patch)
    assert revised['immediate_action']==first+'等她真的向前走再接。'


def test_unresolved_instruction_uses_only_the_selected_action_and_is_rechecked():
    from lol_coach.autonomous_review import _selected_instruction
    bundle,answer=pair()
    frame=bundle['frame']
    actor=frame['decision']['player_entity_id']
    answer['role_assignments']=[dict(actor_id=actor),dict(actor_id='different')]
    selected=next(o['action'] for o in answer['options'] if o['id']==answer['recommendation']['preferred_option_id'])
    target=dict(original='我已跟上。',issues=['$.immediate_action 原句“我已跟上。”。当前无到达记录。'])
    assert _selected_instruction(frame,answer,dict(target,path=['immediate_action']))==selected
    assert _selected_instruction(frame,answer,dict(target,path=['role_assignments',0,'role']))==selected
    assert _selected_instruction(frame,answer,dict(target,path=['role_assignments',1,'role'])) is None
    assert _selected_instruction(frame,answer,dict(target,path=['recommendation','why'])) is None


def test_editing_a_proposed_move_cannot_invent_a_cast_or_nonexecution():
    from lol_coach.autonomous_review import _changes_plan_to_event
    source='把移动改向女警；W先不交，看到对手进范围再考虑。'
    assert _changes_plan_to_event(source,'W未施放，对手还没有靠近。')
    assert _changes_plan_to_event(source,'未执行‘把落点改到女警身旁’。')
    assert not _changes_plan_to_event(source,'先保留W，看大嘴有没有走进范围。')
    assert not _changes_plan_to_event(source,'无法确认W已施放，先看技能栏。')


def test_editor_cannot_choose_an_unflagged_field():
    targets = {'E1':dict(path=['immediate_action'],original='旧句')}
    with pytest.raises(ValueError,match='未被退回'):
        _revision({'immediate_action':'旧句'},targets,dict(edits=[dict(id='E2',value_json='"跳过"',reason='改')] ))


def test_unavailable_local_model_and_remote_weights_fail_closed(monkeypatch):
    for tag in ('model-cloud:latest','https://example.invalid/v1','model:cloud'):
        with pytest.raises(ValueError):
            LocalReviewModel(tag)
    local=LocalReviewModel()
    def remote(path,body=None):
        if path=='tags':
            return {'models':[{'name':local.model,'digest':'e'*64}]}
        return {'details':{'format':'gguf'},'remote_host':'example.invalid'}
    monkeypatch.setattr(local,'_call',remote)
    with pytest.raises(RuntimeError,match='离线'):
        local.identity()


def test_hindsight_runs_its_own_reviewer_and_scoped_patch():
    reviewer=hindsight_reviewer(Independent())
    source=dict(sealed_advice='跟进须有队友位置依据',observed={'1':{'observation':'移动采样'}},coverage={})
    draft=dict(tradeoff='队友肯定跟上',lesson='先看队友位置',unknowns=[],evidence_ids=['1'],observed_actions='移动采样')
    msg=lambda obj:dict(role='user',content=json.dumps(obj,ensure_ascii=False))
    check=reviewer(dict(messages=[dict(content='独审'),msg(dict(source=source,draft=draft))]))
    assert not check['accepted']
    req=dict(response_schema={'required':['tradeoff','lesson','unknowns','evidence_ids']},
             messages=[dict(content='讲课'),msg(source),msg(dict(previous_draft=draft,issues=check['issues']))])
    patched=reviewer(req)
    assert patched['tradeoff']!=draft['tradeoff'] and patched['lesson']==draft['lesson']
    assert reviewer(dict(messages=[dict(content='独审'),msg(dict(source=source,draft=patched))]))['accepted']



def test_replay_edit_accepts_a_missing_optional_ping_field_and_rejects_a_different_target(tmp_path,monkeypatch):
    bundle,answer=pair()
    answer['team_coordination']={'trigger':'等下一个信号。'}
    frame=bundle['frame']
    worker=AutonomousReview(bundle,Independent(),tmp_path)
    errors=[dict(path='$.team_coordination.ping_kind',message='本帧需填写可核实的信号类型。')]
    path=['team_coordination','ping_kind']
    revision=dict(answer_sha256=digest(answer),edits=[dict(path=path,value='on_my_way',reason='核对该信号。')])
    monkeypatch.setattr(worker,'_edit_fields',lambda *_:revision)
    trace=[dict(event='validation',result=dict(errors=errors))]
    worker.edit(frame,answer,errors,trace)
    trace.append(dict(event='local_editor_revision',policy=POLICY,call=2))
    assert verify_edit(tmp_path,1,frame,answer,trace,2)==revision
    record=tmp_path/'decision-edit-01.json'
    payload=json.loads(record.read_bytes())
    payload['revision']['edits'][0]['path']=['team_coordination','trigger']
    record.write_text(json.dumps(payload),'utf-8')
    with pytest.raises(ValueError,match='未被退回'):
        verify_edit(tmp_path,1,frame,answer,trace,2)


def test_wrong_prose_container_can_be_repaired_only_by_preserving_every_authored_line():
    from lol_coach.autonomous_review import _authored_prose
    lines=['看女警的站位。','先找安全的停点。']
    target=dict(path=['options',0,'end_state'],original=lines,issues=['类型错误，要求 string'])
    text=_authored_prose(target)
    assert text=='\n'.join(lines)
    def edit(value):
        return _revision({'options':[dict(end_state=lines)]},{'E1':target},
                         dict(edits=[dict(id='E1',value_json=json.dumps(value),reason='校正字段类型。')]))
    assert edit(text)['edits'][0]['value']==text
    for bad in ('少了一行',None):
        with pytest.raises(ValueError):
            edit(bad)
    assert _authored_prose({**target,'original':[{'steps':lines}]}) is None
    assert _authored_prose({**target,'issues':['换个目标']}) is None


def test_hindsight_receipt_replays_after_json_key_reordering_and_detects_changed_window():
    from lol_coach.autonomous_review import verify_hindsight_checks
    model=Independent()
    reviewer=hindsight_reviewer(model)
    source=dict(sealed_advice='看清队友的位置才走。',observed={'1':{'observation':'看见一次本人位置采样。'}},coverage='短窗')
    draft=dict(unknowns=['对手后来去了哪里。'],observed_actions='看见一次本人位置采样。',tradeoff='等队友时可能少看一波兵。',
               lesson='先看画面里的队友。',evidence_ids=['1'])
    decision=reviewer(dict(messages=[{'content':'核对短窗。'},
                        {'content':json.dumps(dict(source=source,draft=draft),ensure_ascii=False)}]))
    assert decision['accepted']
    check=dict(checks=reviewer.last_checks,reviewer=model.identity())
    assert verify_hindsight_checks(source,dict(reversed(list(draft.items()))),check)
    assert not verify_hindsight_checks(dict(source,coverage='扩大观察时窗'),draft,check)
    changed=deepcopy(check)
    pair=next(item for item in changed['checks']['responses'] if 'pair_sha256' in item)
    pair['pair_sha256']='0'*64
    with pytest.raises(ValueError):
        verify_hindsight_checks(source,draft,changed)


def test_hindsight_reviewer_sees_both_opponents_in_time_order_and_knows_when_the_advice_applied():
    from lol_coach.autonomous_review import _hindsight_packet, _pair_evidence
    source=dict(sealed_advice={'first_step':'塔姆未见，先等女警。'},coverage='仅取样点',observed={
        '1':dict(seconds_after_pause=25.4,observation='大嘴距本人约 495 码。'),
        '2':dict(seconds_after_pause=0.1,observation='塔姆距本人约 1194 码。')})
    draft=dict(tradeoff='事前塔姆未见，后来才看到他。',lesson='如果下次对手进五百码，就先拉开。',
               unknowns=['女警有没有看见，未知。'])
    packet=_hindsight_packet(source,draft,window_roles=True,timed_window=True)
    by_field={row['field']:key for key,row in packet['lines'].items()}
    for field,phase in [('$.tradeoff','comparison'),('$.lesson','next_match'),('$.unknowns[0]','unknown')]:
        key=by_field[field]
        assert packet['lines'][key]['teaching_context']['phase']==phase
        evidence=_pair_evidence(packet,key,'2')
        assert evidence['暂停时封存的建议']==source['sealed_advice']
        assert evidence['暂停之后的观察（按时刻）']==[source['observed'][i]['observation'] for i in ('2','1')]
    legacy=_hindsight_packet(source,draft,window_roles=True)
    assert 'hindsight_timeline' not in legacy and 'teaching_context' not in legacy['lines'][by_field['$.tradeoff']]


def test_player_hindsight_rejects_editor_notes_and_reconstructs_cost_from_the_same_advice_and_selected_events():
    from lol_coach.hindsight_teaching import replacement,sourced_lines,writing_issues
    source=dict(sealed_advice={'expected_costs':['可能来不及接应女警。'],'switch_if':['看见她后撤就停。']},
                observed={'1':dict(kind='nearby_opponent_seen_by_team',seconds_after_pause=2,observation='塔姆距本人约 712 码。'),
                          '2':dict(kind='nearby_opponent_seen_by_team',seconds_after_pause=3,observation='大嘴距本人约 485 码。')})
    draft={'lesson':'先看女警。\\n\\n【证据对照】resolved=true','tradeoff':'该方向决策缺乏实证，收益未明确。'}
    assert {v.partition(' 原句')[0] for v in writing_issues(draft)}=={'$.tradeoff','$.lesson'}
    lines=sourced_lines(source,['1'])
    assert '接应女警' in lines['tradeoff'] and '712' in lines['tradeoff'] and '485' not in lines['tradeoff']
    assert '485' in sourced_lines(source,['1','2'])['tradeoff'] and '后撤就停' in lines['lesson']
    assert not writing_issues(lines)
    assert replacement(['unknowns',0],'本人是否与女警同屏未知。',lines)==lines['camera']
    assert replacement(['unknowns',0],'那次龙是谁拿的。',lines) is None
    source['observed']['3']={'kind':'player_camera','seconds_after_pause':4,'observation':'测试镜头'}
    assert 'camera' not in sourced_lines(source,['1'])
    assert writing_issues({'lesson':'先停住至少一个采样周期再走。'})
    assert writing_issues({'lesson':'评估敌方是否可见，若可见则不得靠近。'})
    assert not writing_issues({'lesson':'盾亮就靠近。若对手走到你和女警中间，先退回兵线。'})
    source['sealed_advice']['switch_if']=['若灰屏则先等。','若女警后撤就回兵线。']
    assert '女警后撤' in sourced_lines(source,['1'],prefer_tactical=True)['lesson']
    from lol_coach.hindsight_teaching import observation_limits
    limits=observation_limits(source)
    assert replacement(['unknowns',0],'队友是否收到了信号。',limits)==limits['ack']
    assert replacement(['unknowns',0],'哪一招当时就绪。',limits)==limits['spells']
    assert replacement(['unknowns',0],'技能是否就绪。',limits)==limits['spells']
    source['observed']['4']={'kind':'own_cast_position','observation':'测试施法'}
    source['observed']['5']={'kind':'ping_acknowledged','observation':'测试接收回执'}
    assert 'ack' not in observation_limits(source)
    assert 'spells' not in observation_limits(source)


def test_truncated_local_output_retries_with_the_same_input_and_larger_window(monkeypatch):
    model=LocalReviewModel()
    monkeypatch.setattr(model,'identity',lambda:{})
    calls=[]
    def respond(path,body):
        calls.append(deepcopy(body))
        return dict(model=model.model,done=True,done_reason='length' if len(calls)==1 else 'stop',
                    prompt_eval_count=1000,message={'content':'{' if len(calls)==1 else '{"ok":true}'})
    monkeypatch.setattr(model,'_call',respond)
    assert model.complete('核验一项',{'input':'原句'},{'type':'object'})=={'ok':True}
    assert len(calls)==2 and calls[0]['messages']==calls[1]['messages'] and calls[0]['format']==calls[1]['format']
    assert calls[0]['options']['num_ctx']<calls[1]['options']['num_ctx']
