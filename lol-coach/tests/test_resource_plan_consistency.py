"""A timer or a cooldown rules out one action, not everything in the area."""
from copy import deepcopy

import pytest

from lol_coach.assist_branch import assist_branch_errors
from lol_coach.jungle_departure import camp_plan_scope_errors, empty_camp_claim_errors, known_empty_camps
from lol_coach.movement_1622 import VERSION
from lol_coach.teaching_evidence import EVIDENCE_VERSION
from test_assist_travel import calc, case
from test_jungle_departure_clock import recent_blue


def timed_camp(at=110.513):
    f = recent_blue(at=at)
    return (dict(perspective={'team':200}, known_empty_camps=known_empty_camps(f)),
            f['personal_camp_fact_ids'][0])


def camp_plan(action, follow, refs):
    return {'follow_through':{'steps':[{'action':action, 'if_confirmed':follow, 'fact_refs':refs}]}}


def test_camp_proof_only_invalidates_attack_on_the_cited_group_before_its_timer():
    g, fid = timed_camp()
    line = '己方蓝营地现在还有没有活怪仍然不清楚，路上是否会遇敌也不知道。'
    attack = '若看到活怪进入攻击距离就开打。'
    assert camp_plan_scope_errors(camp_plan(line, attack, [fid]), g)[0]['path']=='$.follow_through.steps[0].action'
    later, _ = timed_camp(376.679)
    assert not camp_plan_scope_errors(camp_plan(line, attack, [fid]), later)
    assert not camp_plan_scope_errors(camp_plan(line, attack, ['other_group']), g)
    assert not camp_plan_scope_errors(camp_plan(line.replace('己方','敌方'), attack, [fid]), g)
    assert not camp_plan_scope_errors(camp_plan(line, '看见队友就从入口接应。', [fid]), g)
    assert not camp_plan_scope_errors(camp_plan('蓝区入口是否有活怪未知；只去布眼。', attack, [fid]), g)
    assert not empty_camp_claim_errors('$.action','去己方蓝区入口放眼，若遇到敌人再攻击。',g)
    assert not empty_camp_claim_errors('$.action','去蓝区入口，随后去狼营刷野。',g)


_FRAME = {'decision':{'build':VERSION}, 'lineup':[{'champion':'Pantheon'}, {'champion':'Jhin'}]}


def travel_plan(step):
    return dict(immediate_action=step, recommendation={'preferred_option_id':'join'},
                follow_through={'option_id':'join', 'steps':[{'action':'大招可用且有人先手才飞，否则走路去支援。'}]})


@pytest.mark.parametrize(('step','reject'), [
    ('若他们撤退，或你的R没转好，就取消支援。',True),
    ('大招不可用就放弃这波支援。',True),
    ('大招还在冷却，先看步行路程和交战还能撑多久，赶不上就回到原路线。',False),
    ('如果队友都已撤并且R还没好，就取消支援。',False),
    ('如果步行赶不上，R还没好就回到原路线。',False),
    ('如果烬的大招不可用就取消支援。',False),
    ('R冷却就不飞，若队友退了就回到原路径。',False),
])
def test_refusing_an_entire_join_requires_more_than_one_disabled_travel_method(step, reject):
    card = travel_plan(step)
    assert bool(assist_branch_errors(card, _FRAME, {'champion':'Pantheon'})) == reject
    assert not assist_branch_errors(card, _FRAME, {'champion':'Jhin'})
    card['follow_through']['option_id']='another_plan'
    assert not assist_branch_errors(card, _FRAME, {'champion':'Pantheon'})


def test_no_assumed_walk_when_plan_needs_the_spell_and_does_not_offer_a_walk():
    card = travel_plan('大招不可用就取消支援。')
    card['follow_through']['steps'] = [{'action':'等待开大条件。进场后走路接队友。'}]
    assert not assist_branch_errors(card, _FRAME, {'champion':'Pantheon'})


def test_mcp_travel_readout_keeps_fight_deadline_unknown_even_with_a_walk_scenario():
    frame, _ = case()
    old = calc(frame)
    prepared = deepcopy(frame)
    prepared.setdefault('task', {})['teaching_evidence_version']=EVIDENCE_VERSION
    current = calc(prepared)
    assert 'on_unavailable_R' not in old
    assert current['on_unavailable_R']['fight_deadline_seconds'] is None
    assert not current['on_unavailable_R']['walking_arrival_guaranteed']
    assert current['walk_scenario']==old['walk_scenario']
