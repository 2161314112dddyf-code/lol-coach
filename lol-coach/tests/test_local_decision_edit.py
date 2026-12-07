from copy import deepcopy
import pytest

from lol_coach.local_decision_edit import apply_edits
from lol_coach.model_api import ModelDraftSyntaxError
from lol_coach.reasoning_frame import digest
from lol_coach.reasoning_runner import run_reasoning
from test_personal_episode import pair


def test_local_field_revisions_bind_the_rejected_draft_and_preserve_its_identity():
    original={'frame_id':'example','options':[{'action':'旧句','costs':['原代价']}], 'facts_used':[]}
    change={'path':['options',0,'action'],'value':'新句','reason':'终点实际会拉远。'}
    packet={'answer_sha256':digest(original),'edits':[change]}
    revised=apply_edits(original,packet)
    assert original['options'][0]['action']=='旧句'
    assert revised['options']==[{'action':'新句','costs':['原代价']}]
    with pytest.raises(ValueError):
        apply_edits(revised,packet)
    for bad in ([dict(change,path=['frame_id'])],[dict(change,path=['facts_used'])],
                [change,change],[change,dict(change,path=['options'])]):
        with pytest.raises(ValueError):
            apply_edits(original,{**packet,'edits':bad})


def test_first_transport_retry_contains_no_rejected_answer_or_feedback():
    bundle, card=pair()
    calls=[]
    def author(req):
        calls.append(deepcopy(req))
        if len(calls)==1:
            raise ModelDraftSyntaxError('malformed envelope')
        return {'answer':card}
    author.retry_initial_shape=True
    author.correct_sentence=lambda *args:None
    output=run_reasoning(bundle,author,max_calls=2)
    assert len(calls)==2 and calls[0]==calls[1]
    assert any(e['event']=='fresh_request_retry' for e in output['trace'])


def test_review_is_repeated_after_a_local_edit():
    bundle,card=pair()
    initial=deepcopy(card)
    first_line=initial['immediate_action']
    approvals=[]
    def judge(result):
        accepted=result['answer']['immediate_action']!=first_line
        approvals.append(accepted)
        return {'answer_sha256':digest(result['answer']),'accepted':accepted,'issues':[] if accepted else ['核对新的走法。']}
    def writer(req):
        return {'answer':initial}
    writer.correct_sentence=lambda *args:None
    writer.local_edit=lambda frame,answer,errors,trace:{**answer,'immediate_action':first_line+'先看队友有没有跟上。'}
    result=run_reasoning(bundle,writer,max_calls=3,max_repairs=1,answer_review=judge)
    assert approvals==[False,True] and result['status']=='completed'
    assert any(e['event']=='local_editor_revision' for e in result['trace'])


def test_multiple_independent_findings_are_fixed_locally_before_a_new_full_review():
    bundle,card=pair()
    original=card['immediate_action']
    def judge(result):
        passed=result['answer']['immediate_action']!=original
        return dict(answer_sha256=digest(result['answer']),accepted=passed,
                    issues=[] if passed else ['$.immediate_action 原句“错一”。','$.recommendation.why 原句“错二”。'])
    def author(_):
        return {'answer':card}
    author.correct_sentence=lambda *_:pytest.fail('two different claims must stay local in this mode')
    author.local_edit=lambda frame,answer,errors,trace:{**answer,'immediate_action':original+'先看一眼。'}
    assert run_reasoning(bundle,author,max_calls=2,max_repairs=1,answer_review=judge)['status']=='completed'
