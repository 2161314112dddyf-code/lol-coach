"""Regression tests for the exact HTTP content and the separate local whole-card verdict."""
import json
from copy import deepcopy

import pytest

from lol_coach import model_api, scoped_coaching as coaching
from lol_coach.execution_review import _review_hindsight_draft
from test_deepseek_transport import KEY, listener, response


WRONG='若没看到狼就去蓝区刷野'
FACT='己方蓝营地已经清空，按本版本刷新下限至少还要 266.17 秒'
RIGHT='蓝营地已清空，别再用移动指令去蓝区，改为核实另一处营地能否刷。'


def test_path_edit_binds_the_stationary_target_before_the_three_distances(monkeypatch):
    monkeypatch.setattr(coaching,'conflict_remains',lambda *_:False)
    original='若沿原指令走，女警不动，你与她的间距会继续拉大'
    facts=('若女警停在采样点，沿原指令的起点间距约 1576 码，沿路最近约 1549 码，终点间距约 1870 码',)
    selected=coaching.Focus('path',facts,('private_source',))
    assert selected.packet(original)==dict(sentence=original,facts=list(facts))
    assert coaching.acceptable_edit({},selected,original,selected.local_explanation())
    late='若继续走，间距从1576码缩到最近1549码，再到终点1870码。先看女警是否停在采样点。'
    swapped='若女警不动，从1576码缩到最近1870码，再到终点1549码。'
    assert not coaching.acceptable_edit({},selected,original,late)
    assert not coaching.acceptable_edit({},selected,original,swapped)


def frozen(monkeypatch):
    monkeypatch.setattr(coaching,'known_empty_camps',lambda _: [dict(
        locator='ChaosBlueBuff1',camp='blue',fact_id='LOCAL_ONLY_F01',remaining_at_least=266.17)])
    return dict(decision=dict(observer_team_id=200,player_entity_id='self',at_seconds=110,build='synthetic'),
                task={},facts={},lineup=[])


def test_one_real_http_envelope_for_one_proven_clause(monkeypatch):
    frame=frozen(monkeypatch)
    frame['task']['private_note']='整张讲义都要留在本机'
    card={'immediate_action':'先在狼区确认。'+WRONG+'。留好撤退路线。',
          'notes':['这条相邻说明没有授权发送。']}
    saved=deepcopy(card)
    with listener(monkeypatch,payload=response(json.dumps({'sentence':RIGHT}))) as sent:
        client=model_api.ModelAPI(KEY,'deepseek-flash')
        client.review_account=True
        patched=coaching.correct_field(client,frame,card,[dict(path='$.immediate_action',message='内部审核意见')],[])
    assert card==saved and patched=={**card,'immediate_action':'先在狼区确认。'+RIGHT+'留好撤退路线。'}
    messages=sent[0][2]['messages']
    assert len(sent)==1 and len(messages)==2
    assert json.loads(messages[1]['content'])==dict(sentence=WRONG,facts=[FACT])
    for marker in ('狼区确认','相邻','整张讲义都要','内部审核意见','LOCAL_ONLY','撤退路线'):
        assert marker not in json.dumps(sent,ensure_ascii=False)


def test_scoped_correction_records_the_actual_reply_for_offline_replay(tmp_path,monkeypatch):
    from lol_coach.reasoning_frame import digest
    from scripts.run_review_agent import api_round_generator
    frame=frozen(monkeypatch)
    card={'immediate_action':WRONG+'。','notes':['另一个未授权字段']}
    errors=[{'path':'$.immediate_action'}]
    usage=[]
    with listener(monkeypatch,payload=response(json.dumps({'sentence':RIGHT}))) as sent:
        client=model_api.ModelAPI(KEY,'deepseek-flash')
        client.review_account=True
        write=api_round_generator(client,usage,tmp_path)
        corrected=write.correct_sentence(frame,card,errors)
    saved=json.loads((tmp_path/'scoped-receipt-01.json').read_bytes())
    assert corrected['notes']==card['notes'] and len(sent)==1
    assert saved['before_sha256']==digest(card) and saved['after_sha256']==digest(corrected)
    assert saved['usage']==usage and saved['response']=={'sentence':RIGHT}
    assert write.last_sentence_edit['receipt_sha256']==digest(saved)
    messages=sent[0][2]['messages']
    assert json.loads(messages[1]['content'])=={'sentence':WRONG,'facts':[FACT]}
    class OfflineReplay:
        def complete(self,messages,schema,**options):
            assert saved['request_sha256']==digest([messages,schema])
            return saved['response']
    assert coaching.correct_field(OfflineReplay(),frame,card,errors,[])==corrected


@pytest.mark.parametrize('extra',[
    {'frame':{}},{'facts':[FACT,'另一个队友的聊天记录']},{'sentence':'第一句。第二句。'},
    {'sentence':'联系我 C:/Users/example'}, {'facts':[FACT,FACT]},
])
def test_extra_material_is_blocked_before_http(monkeypatch,extra):
    client=model_api.ModelAPI(KEY,'deepseek-flash')
    with listener(monkeypatch,payload=response('{}')) as sent:
        data={**dict(sentence=WRONG,facts=[FACT]),**extra}
        with pytest.raises(model_api.ModelAPIError):
            client.complete([dict(role='system',content=coaching.CORRECT),dict(role='user',content=json.dumps(data))],coaching.TEXT_SCHEMA)
    assert not sent


@pytest.mark.parametrize('data',[{'frame':{},'answer':{}},{'current_sections':{}},{'previous_draft':{}},
                                 {'source':{},'draft':{}},{'sealed_advice':{},'facts':{}},{'unknown_packet':'full review'}])
def test_old_whole_lesson_paths_cannot_use_the_review_account(monkeypatch,data):
    client=model_api.ModelAPI(KEY,'deepseek-flash')
    client.review_account=True
    with listener(monkeypatch,payload=response('{}')) as sent, pytest.raises(model_api.ModelAPIError):
        client.complete([dict(role='system',content='重新看一下'),dict(role='user',content=json.dumps(data))],{})
    assert not sent


def test_ambiguous_subject_and_unmatched_issue_have_no_outbound_request(monkeypatch):
    f=frozen(monkeypatch)
    assert coaching.correct_field(None,f,{'immediate_action':'先观察。'},[{'path':'$.other'}],[]) is None
    assert coaching.focus(f,'别再用移动指令去蓝区，改为就近清线或转刷其他野区。',mistake=True) is None
    assert coaching.focus(f,'别去蓝区，但下一步还是去蓝区刷野。',mistake=True)
    assert coaching.focus(f,'改去敌方蓝区刷野。',mistake=True) is None


def test_corrected_reply_with_invalid_json_sends_no_followup_or_draft(monkeypatch):
    f=frozen(monkeypatch)
    selected=coaching.focus(f,WRONG,mistake=True)
    client=model_api.ModelAPI(KEY,'deepseek-flash')
    client.repair_json=True
    with listener(monkeypatch,payload=response('{"sentence":undefined}')) as sent, pytest.raises(model_api.ModelAPIError):
        coaching.request_sentence(client,selected,WRONG)
    assert len(sent)==1


def test_actual_account_fixes_unambiguous_punctuation_without_uploading_a_second_draft(monkeypatch):
    client=model_api.ModelAPI(KEY,'deepseek-flash')
    client.repair_json=True
    messages=[dict(role='system',content='本题'),dict(role='user',content='{"decision_frame":{}}')]
    with listener(monkeypatch,payload=response('{"answer":{"title":"保留原文" "values":[1,true,]}}')) as sent:
        assert client.complete(messages,{})=={'answer':{'title':'保留原文','values':[1,True]}}
    assert len(sent)==1


def test_brief_reason_can_follow_the_correction_without_expanding_the_request(monkeypatch):
    frame=frozen(monkeypatch)
    selected=coaching.focus(frame,WRONG,mistake=True)
    answer='这一组蓝还没刷新。先看别的营地是否能刷。'
    with listener(monkeypatch,payload=response(json.dumps({'sentence':answer}))) as sent:
        assert coaching.request_sentence(model_api.ModelAPI(KEY,'deepseek-flash'),selected,WRONG)==answer
    assert json.loads(sent[0][2]['messages'][1]['content'])=={'sentence':WRONG,'facts':[FACT]}
    assert not coaching.conflict_remains(frame,answer)
    assert coaching.conflict_remains(frame,'这组蓝刚清过。去蓝区刷野。')


def test_unusable_correction_is_explained_from_its_single_local_fact(monkeypatch):
    frame=frozen(monkeypatch)
    class Unsupported:
        def complete(self,*args,**kwargs):
            return {'sentence':'在 37 秒内传送去抓人。'}
    receipt={}
    prior={'immediate_action':WRONG+'。'}
    fixed=coaching.correct_field(Unsupported(),frame,prior,[{'path':'$.immediate_action'}],[],receipt)
    assert '266.17' in fixed['immediate_action'] and '37' not in fixed['immediate_action']
    assert receipt['method']=='local_fact_explanation' and receipt['fact_count']==1


def test_options_draw_the_cost_of_the_players_actual_choice_from_the_sealed_card(monkeypatch):
    frame=frozen(monkeypatch)
    card={'options':[dict(id='a',action='继续清营',costs=['会晚到线。']),dict(id='b',action='去线边',costs=['会留下一组野。'])],
          'recommendation':dict(preferred_option_id='b',fallback_option_id='a')}
    no_cloud=lambda:pytest.fail('比较已封存的选择只需本机讲义')
    assert '晚到线' in coaching.classroom_turn(no_cloud,frame,card,'另一种走法呢？')['reply']
    assert '留下一组野' in coaching.classroom_turn(no_cloud,frame,card,'我想这样走：去线边')['reply']


@pytest.mark.parametrize(('question','expected'),[
    ('我的第一步怎么走？','先看伊泽还在不在西北，再重新点地。'),
    ('下一步怎么做？','先看伊泽还在不在西北，再重新点地。'),
    ('为什么选这一步？','上路太远，伊泽暂时离你最近。'),
    ('条件变了怎么办？','敌人分开再改选。'),
    ('什么情况下换手？','敌人分开再改选。'),
    ('下一眼该看哪里？','敌人分开再改选。')])
def test_local_questions_answer_the_asked_part_of_the_lesson(monkeypatch,question,expected):
    frame=frozen(monkeypatch)
    no_cloud=lambda:pytest.fail('不应调用模型')
    for card in [
        dict(recommendation=dict(why='上路太远，伊泽暂时离你最近。',switch_conditions=['敌人分开再改选。'])),
        dict(change='上路太远，伊泽暂时离你最近。',switch_if='敌人分开再改选。')]:
        card['immediate_action']='先看伊泽还在不在西北，再重新点地。'
        assert coaching.classroom_turn(no_cloud,frame,card,question)['reply']==expected


def test_hindsight_candidate_resumes_only_through_local_review(tmp_path):
    remote=[]
    local=[]
    def write(req):
        remote.append(req)
        return dict(tradeoff='先核对位置。',lesson='下次等信号。',unknowns=[],evidence_ids=['1'])
    write.local_card_review=True
    data=dict(sealed_advice={'first_step':'等'},observed={'1':{'seconds_after_pause':1,'observation':'看到一次移动。'}},
              window_seconds=4,coverage='测试')
    req=dict(messages=[dict(role='system',content='首次写作'),dict(role='user',content=json.dumps(data))],
             response_schema={'required':['tradeoff','lesson','unknowns','evidence_ids']})
    for _ in range(2):
        with pytest.raises(ValueError,match='本地'):
            _review_hindsight_draft(write,req,tmp_path)
    assert remote==[req] and not list(tmp_path.glob('execution-audit-*'))
    def judge(request):
        local.append(request)
        return dict(accepted=True,issues=[])
    write.local_judge=judge
    out=_review_hindsight_draft(write,req,tmp_path)
    assert len(remote)==1 and len(local)==1 and out['observed_actions']=='看到一次移动。'
    assert _review_hindsight_draft(write,req,tmp_path)==out and len(local)==len(remote)==1


def test_hindsight_offline_retry_never_initializes_a_provider_and_reports_a_missing_original(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from lol_coach.execution_review import review_generator
    from lol_coach.model_api import ModelAPI
    def unexpected(*args,**kwargs):
        pytest.fail('offline recheck initialized a provider')
    monkeypatch.setattr(ModelAPI,'from_env',unexpected)
    writer=review_generator(tmp_path,SimpleNamespace(backend='api',existing_drafts_only=True,local_judge=False))
    with pytest.raises(ValueError,match='之前保存'):
        writer({})
    assert not list(tmp_path.iterdir())
