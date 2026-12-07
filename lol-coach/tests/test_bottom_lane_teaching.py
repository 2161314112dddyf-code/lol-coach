from copy import deepcopy
import json
import pytest
from lol_coach.bottom_lane_teaching import bottom_lane_teaching, LANE_TEACHER_REVIEW
from lol_coach.decision_contract import output_schema
from lol_coach.execution_review import evidence_review
from lol_coach.reasoning_frame import digest
from lol_coach.reasoning_runner import _full_messages
from scripts.run_review_agent import api_round_generator
from test_round_api_backend import RecordedClient
from test_lane_opportunity import lane_case, ally_path, seen
from test_round_chain import freeze
from test_round_options import add_fact


def fixture(*, carry='Caitlyn', build='16.22.836.1077', wave_age=0, wave_gap=100, path_at=10, enemy_gap=909, enemy_support_gap=390, partner_gap=-628):
    b = lane_case(build,carry)
    f = b['frame']
    f['task'].pop('bottom_lane_review')
    f['task']['team_coordination_trigger'] = {'active':False}
    ally_path(f,'self',0,path_at)
    ally_path(f,'ally',partner_gap,10)
    seen(f,'enemy',enemy_gap,9.8)
    seen(f,'tahm',enemy_support_gap,9.9)
    add_fact(f,'lane_fact_ids', entity='lane:bot',field='lane_current_units_and_groups',when=10,
             unit=None,scope='queried_at_decision_time',value=dict(lane='bot',observer_team_id=100,
                 count_scope='own_team_observed_live_only',counts=[],units=[
                     {'sampled_at':10-wave_age,'last_xz':[wave_gap,0]}]))
    return freeze(b)


def test_four_people_with_actionable_windows_from_frozen_scope():
    b=fixture()
    original=deepcopy(b)
    context=bottom_lane_teaching(b['frame'])
    assert context['player_role']=='support'
    assert context['sampled_gaps']['support_to_enemy_carry']['sampled_gap_world_units']==909
    assert context['sampled_gaps']['support_to_enemy_support']['sampled_gap_world_units']==390
    assert context['matchup']['tahm_level_phase']=='unknown'
    assert '600' in context['same_patch_mechanics']['Pantheon']['mechanism']
    assert '不给窗口' in context['question'] and '己方搭档' in LANE_TEACHER_REVIEW
    assert b==original


@pytest.mark.parametrize('args',[{'wave_age':4},{'wave_gap':2500},{'path_at':4},
                                 {'enemy_gap':4000,'enemy_support_gap':5000},{'partner_gap':-4000}])
def test_global_lane_count_or_stale_position_does_not_trigger(args):
    assert bottom_lane_teaching(fixture(**args)['frame']) is None


def test_unrelated_role_and_global_events_do_not_trigger():
    b=fixture()
    b['frame']['task']['team_coordination_trigger']['active']=True
    assert bottom_lane_teaching(freeze(b)['frame']) is None
    b['frame']['task']['team_coordination_trigger']['active']=False
    b['frame']['decision']['player_entity_id']='someone_else'
    assert bottom_lane_teaching(freeze(b)['frame']) is None


def test_other_partner_and_build_do_not_inherit_specific_matchup_or_old_spell_data():
    b=fixture(carry='Jinx',build='new-patch')
    c=bottom_lane_teaching(b['frame'])
    assert c['actors']['carry']['champion']=='Jinx' and c['matchup'] is None
    assert not c['same_patch_mechanics']


def test_carry_can_read_from_own_verified_role_without_support_trigger():
    b=fixture()
    f=b['frame']
    f['task'].pop('bottom_lane_actors')
    f['task']['external_lane_roles']=dict(ally=dict(BOTTOM='ally',UTILITY='self'),
                                           enemy=dict(BOTTOM='enemy',UTILITY='tahm'))
    f['decision']['player_entity_id']='ally'
    assert bottom_lane_teaching(freeze(b)['frame'])['player_role']=='carry'


def test_provider_receives_local_question_in_both_stages_and_independent_review():
    b=fixture()
    f=b['frame']
    f['task'].update(personal_action_review='personal-action/v1',personal_grounding='personal-action-grounding/v1',
                     player_perspective=dict(player_entity_id='self',champion='Pantheon'))
    f['task']['previous_plan']={'previous_frame_id':'old','historical_facts':{
        'h_old':dict(entity_id='self',field='level',observed_at_seconds=8,value=2)}}
    f['references']['knowledge:K18']={'kind':'conditional_coaching_knowledge','title':'保留威胁'}
    freeze(b)
    schema=output_schema(f)
    first=dict(objective='争取补刀',immediate_action='与女警平行',open_questions=[],
               recommendation={'preferred_option_id':'continue_action'},
               continue_action={'action':'施压'},change_action={'action':'留控制'})
    model=RecordedClient(first, {'role_assignments':[]})
    messages,_=_full_messages(b,schema,lambda *_:None,True,None,6,3)
    projected=json.loads(messages[1]['content'])['decision_frame']
    assert 'value' not in projected['task']['previous_plan']['historical_facts']['h_old']
    request=dict(messages=messages,tools=[],response_schema=schema)
    card=api_round_generator(model,[])(request)['answer']
    assert len(model.requests)==2
    for messages,_ in model.requests:
        teaching=json.loads(messages[1]['content'])['decision_frame']['task']['bottom_lane_teaching']
        assert teaching['sampled_gaps']['support_to_enemy_carry']['sampled_gap_world_units']==909
        assert teaching['optional_handbook_titles']=={'knowledge:K18':'保留威胁'}
        assert 'get_reference' in teaching['limits']
    assert '对手给出窗口' in model.requests[0][0][-1]['content']
    assert '对手避开' in model.requests[1][0][-1]['content']
    # A discoverable card is still unread in this invocation.
    assert 'knowledge:K18' not in str(model.requests[0][1]['properties']['continue_action']['properties']['reference_refs'])
    def verifier(req):
        packed=json.loads(req['messages'][1]['content'])
        assert packed['frame']['task']['bottom_lane_teaching']['optional_handbook_titles']==teaching['optional_handbook_titles']
        assert LANE_TEACHER_REVIEW in req['messages'][0]['content']
        assert packed['tool_receipts']==[]
        return dict(answer_sha256=digest(card),accepted=True,issues=[])
    assert evidence_review(b,dict(answer=card,trace=[]),verifier)['accepted']
