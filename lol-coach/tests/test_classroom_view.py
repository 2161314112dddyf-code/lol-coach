"""The classroom API separates a player's frozen evidence from subsequent play."""
import json

import pytest

from lol_coach.classroom_view import _map, _title, session_summary, step_detail, step_review
from lol_coach.classroom_camps import camp_resources
from lol_coach.reasoning_frame import digest
from test_dialogue_session import sealed_session


def test_navigation_uses_the_signed_action_when_objectives_open_with_the_same_status_check():
    first = dict(objective='先确认本人还能操作，再决定回女警身边还是留在杰斯这侧观察。',
                 immediate_action='先找女警。她还在画面里、路也看得清，就短靠过去。')
    second = dict(objective='先确认本人还能操作；在卡特当前可见的情况下，判断是否继续走。',
                  immediate_action='能走就沿西北这小段靠卡牌，把W捏住。')
    assert [_title(first), _title(second)] == ['先找女警', '能走就沿西北这小段靠卡牌']
    assert _title(dict(objective='先确认能否移动。', immediate_action='先确认能否移动，再跟队友回线。')) == '再跟队友回线'
    assert _title(dict(objective='确认塔姆的位置，再找女警。', immediate_action='先找女警。')) == '确认塔姆的位置'


def test_view_only_opens_hindsight_on_request(tmp_path):
    bundle, answer = sealed_session(tmp_path)
    (tmp_path/'01'/'execution.json').write_text('later-result-corrupted', encoding='utf-8')
    assert session_summary(tmp_path)['stops'][0]['clock'] == '00:20'
    detail = step_detail(tmp_path, 1)
    assert detail['lesson']['first_step'] == answer['immediate_action']
    assert 'execution' not in detail
    with pytest.raises(json.JSONDecodeError):
        step_review(tmp_path, 1)
    (tmp_path/'01'/'execution.json').unlink()
    assert step_review(tmp_path, 1)['available'] is False


def test_scope_change_rejected_on_summary_and_detail(tmp_path):
    sealed_session(tmp_path)
    path = tmp_path/'manifest.json'
    manifest = json.loads(path.read_bytes())
    manifest['verified_subject']['local_team_id'] = 200
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        session_summary(tmp_path)
    with pytest.raises(ValueError):
        step_detail(tmp_path, 1)


def test_newest_visibility_own_lane_and_fresh_positions_only():
    frame = dict(decision=dict(observer_team_id=200, player_entity_id='me', at_seconds=4, build='synthetic'),
                 lineup=[dict(entity_id='me', champion='A', relation='ally'),
                         dict(entity_id='them', champion='B', relation='enemy')], facts={}, lane_fact_ids=['lane'])
    facts = frame['facts']
    facts['self'] = dict(entity_id='me', field='allied_path_start_sample', observed_at_seconds=3.5,
                         value=dict(observer_team_id=200, xz=[1, 2]))
    facts['enemy'] = dict(entity_id='entity:them', field='observer_visibility', observed_at_seconds=3.6,
                          value=dict(team_id=200, visible=True, last_observed_position=dict(sampled_at=3.5, xz=[4, 5])))
    facts['lane'] = dict(entity_id='lane:bot', field='lane_current_units_and_groups', observed_at_seconds=4,
                         value=dict(observer_team_id=200, count_scope='own_team_observed_live_only', lane='bot',
                                    units=[dict(born_at=1, sampled_at=t, last_xz=[8, 9], kind='melee') for t in [1.1, 3.9]]))
    drawn = _map(frame)
    assert {unit['relation'] for unit in drawn['units']} == {'self', 'enemy'}
    assert drawn['lanes']['bot'] == dict(registered=2, recent=1)
    assert len(drawn['minions']) == 1
    facts['hidden'] = dict(entity_id='entity:them', field='observer_visibility', observed_at_seconds=3.9,
                           value=dict(team_id=200, visible=False))
    facts['wrong'] = dict(facts['enemy'], observed_at_seconds=4,
                          value=dict(facts['enemy']['value'], team_id=100))
    facts['lane']['value']['observer_team_id'] = 100
    drawn = _map(frame)
    assert [unit['champion'] for unit in drawn['units']] == ['A'] and drawn['minions'] == []


def test_camp_history_only_becomes_current_at_exact_sample():
    frame = dict(decision=dict(observer_team_id=100, player_entity_id='me', at_seconds=11))
    fact = dict(entity_id='me', field='personal_jungle_camp_observation', temporal_scope='historical_personal_camp_hud',
                observed_at_seconds=10, value=dict(observer_team_id=100, state='cleared', locator='OrderBlue', camp='blue'))
    key = 'f_' + digest(fact)[:20]
    frame.update(facts={key: fact}, personal_camp_fact_ids=[key])
    camps = [dict(kind='blue', locator='OrderBlue', xz=[2, 3])]
    resource, = camp_resources(frame, camps)
    assert resource['status'] == 'unknown' and resource['last_observation']['at'] == 10
    frame['decision']['at_seconds'] = 10
    assert camp_resources(frame, camps)[0]['status'] == 'cleared'
    frame['decision']['at_seconds'] = 9
    assert camp_resources(frame, camps)[0]['last_observation'] is None
