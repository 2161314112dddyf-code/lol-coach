"""Current changes, frozen facts and handbook references stay in separate namespaces."""
from copy import deepcopy
import json
import pytest

from lol_coach.decision_contract import output_schema, validate_decision
from lol_coach.review_wire import change_labels, continuation_schema, revise_decision, translate_changes
from scripts.run_review_agent import api_round_generator
from test_brief_update import contact_bundle
from test_round_api_backend import RecordedClient
from test_round_continuation_contract import answer as valid_answer, frame as transition_frame


def test_wire_and_targeted_revision_share_visible_change_catalog():
    frame = contact_bundle()[0]['frame']
    frame['task']['personal_grounding'] = 'personal-action-grounding/v1'
    frame['task']['player_perspective'] = {'player_entity_id':frame['decision']['player_entity_id']}
    frame['task']['previous_plan'] = {'previous_frame_id':'old', 'historical_facts':{}}
    cid = 'change_' + 'd'*20
    frame['task']['round_transition'] = {'changes':{cid:{'current_fact_id':'sighting', 'field':'observer_visibility'}}}
    original = deepcopy(frame)
    schema = output_schema(frame)
    request = dict(messages=[dict(role='system',content=''),dict(role='user',content=json.dumps(
        {'decision_frame':frame,'output_schema':schema}))], tools=[], response_schema=schema)
    first = dict(objective='等一下',immediate_action='看敌人',open_questions=[],
        recommendation={'preferred_option_id':'continue_action'},continue_action={'action':'等'},
        change_action={'action':'走'})
    response = dict(disposition='revise',previous_action_execution='unknown',reason='眼前多了敌人',
                    current_fact_refs=[],change_refs=['C01'])
    model = RecordedClient(first, {'continuation':deepcopy(response)},
                           {'continuation':{**response,'change_refs':['principle:L02']}})
    generate = api_round_generator(model, [])
    result = generate(request)['answer']['continuation']
    assert result['change_refs']==[cid] and result['current_fact_refs']==['sighting']
    for messages, _ in model.requests:
        changes = json.loads(messages[1]['content'])['decision_frame']['task']['round_transition']['changes']
        assert list(changes)==['C01']
        assert changes['C01']['current_observation']['value']['visible'] is True
    wire = model.requests[1][1]['properties']['continuation']
    assert wire['properties']['change_refs']['items']=={'enum':['C01']}
    assert wire['allOf'][0]['then']['properties']['change_refs']['minItems']==1
    request['messages'].append(dict(role='user',content=json.dumps({'validation_errors':[
        {'path':'$.continuation.change_refs','message':'重新核对所依据的变化'}]})))
    with pytest.raises(ValueError,match='错句'):
        generate(request)
    assert len(model.requests)==2
    assert original==frame


def test_wrong_namespace_stays_rejected_and_prior_plan_keeps_its_ids():
    frame = transition_frame()
    aliases = change_labels(frame)
    ids = {short:cid for cid,short in aliases.items()}
    for wrong in ('F01', 'C99', 'principle:L02'):
        card = valid_answer('revise')
        card['continuation']['change_refs'] = [wrong]
        card = translate_changes(card, ids)
        errors = validate_decision(card,frame)['errors']
        assert any(err['path']=='$.continuation.change_refs[0]' for err in errors)
    sample = {'change_id':'C01','previous_plan':{'change_refs':['C01']}, 'reason':'原句 C01'}
    assert translate_changes(sample,ids)=={**sample,'change_id':ids['C01']}


def test_no_change_disallows_revising_or_cancelling():
    template = output_schema()['properties']['continuation']
    assert continuation_schema(template,{})['properties']['disposition']=={'enum':['retain']}
    assert template['properties']['disposition']['enum']==['retain','revise','cancel']


def test_movement_repair_exposes_the_actual_own_sample_and_accepts_option_only():
    frame = contact_bundle()[0]['frame']
    wire = output_schema(frame)
    player = frame['decision']['player_entity_id']
    frame['allied_path_fact_ids'] = ['own','other']
    for fid, entity in [('own',player),('other','another_player')]:
        frame['facts'][fid] = dict(field='allied_path_start_sample',entity_id=entity,
                                   value={'xz':[10,20]},observed_at_seconds=19,age_seconds=1)
    prior = dict(recommendation=dict(preferred_option_id='continue_action',fallback_option_id='change_action'),
        options=[dict(id='continue_action',fact_refs=[],action='继续'),dict(id='change_action',fact_refs=[],action='改走')])
    message = dict(role='user',content=json.dumps({'validation_errors':[
        {'path':'$.recommendation.preferred_option_id','message':'须核对本人位置'}]}))
    messages = [dict(role='system',content=''),dict(role='user',content='{}'),message]
    model = RecordedClient({'continue_action':{'action':'等下一步','fact_refs':['F01']}})
    repaired = revise_decision(model, [], messages, wire, frame, prior, {'own':'F01','other':'F02'})['answer']
    note = json.loads(model.requests[0][0][-1]['content'])
    assert note['player_path_start_evidence']==[dict(fact_id='F01',xz=[10,20],sampled_at=19,age_seconds=1)]
    assert {'continue_action','recommendation'} <= set(note['editable'])
    assert repaired['options'][0]['fact_refs']==['F01'] and prior['options'][0]['fact_refs']==[]
    # Supplying a record for consideration must never select it on behalf of the model.
    unselected = RecordedClient({'continue_action':{'action':'等下一步','fact_refs':[]}})
    unchanged = revise_decision(unselected, [], messages, wire, frame, prior, {'own':'F01'})['answer']
    assert unchanged['options'][0]['fact_refs']==[] and unchanged['facts_used']==[]


def test_null_fallback_unlocks_the_other_option():
    frame = contact_bundle()[0]['frame']
    prior = dict(recommendation=dict(preferred_option_id='change_action',fallback_option_id=None),
        options=[dict(id='continue_action',status='ruled_out'), dict(id='change_action',status='conditional')])
    request = dict(role='user',content=json.dumps({'validation_errors':[
        {'path':'$.recommendation.fallback_option_id','message':'须有退路'}]}))
    m = RecordedClient({'continue_action':dict(status='conditional',preconditions=['敌方撤开']),
                        'recommendation':dict(preferred_option_id='change_action',fallback_option_id='continue_action')})
    result = revise_decision(m,[],[{}, {}, request],output_schema(frame),frame,prior,{})['answer']
    schema=m.requests[0][1]
    assert 'continue_action' in schema['properties'] and 'change_action' not in schema['properties']
    assert result['recommendation']['fallback_option_id']=='continue_action'
    assert result['options'][0]['preconditions']==['敌方撤开']
