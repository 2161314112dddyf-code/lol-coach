from copy import deepcopy

from lol_coach.brief_update import bind_brief, brief_context
from lol_coach.combat_catalog import preload_combat
from lol_coach.decision_contract import validate_decision
from lol_coach.decision_grounding import VERSION, decision_grounding, grounding_errors, inventory_contradictions
from lol_coach.personal_episode import bind_personal_checkpoint
from lol_coach.round_tools import round_call
from test_brief_update import answer, contact_bundle
from test_combat_catalog import Source, frame, pinned, publish
from test_round_chain import freeze


def test_historical_loadout_gets_pinned_localized_names_without_becoming_current(tmp_path, monkeypatch):
    publish(tmp_path, monkeypatch, Source('版本甲'))
    b = frame()
    row = b['frame']['facts']['self_panel']
    row.update(field='last_observed_personal_build', observed_at_seconds=102)
    b['frame']['facts']['late'] = {**row, 'available_at_seconds':450,
                                   'value':dict(inventory=[dict(item_id=9999, count=1)])}
    assert decision_grounding(b['frame'])['inventory']['fact_id']=='self_panel'
    del b['frame']['facts']['late']
    b, = preload_combat([freeze(b)], tmp_path)
    p = decision_grounding(b['frame'])['inventory']
    assert (p['current'],p['at'],p['fact_id'],p['static_release']) == (False,102,'self_panel','16.22.1')
    assert p['items'] == [dict(item_id=3133,count=1,name='版本甲')]
    assert not pinned(b)['inventory_observed'] and pinned(b)['items'] == {}
    assert p == decision_grounding(deepcopy(b['frame']))['inventory']


def test_delayed_kill_never_leaks_into_brief_or_authorizes_immediate_movement():
    b, selection = contact_bundle()
    f = b['frame']
    actor = f['decision']['player_entity_id']
    f['facts']['stop'] = dict(entity_id=actor, field='personal_movement_sample', observed_at_seconds=18, temporal_scope='observed',
                              value={'start_xz':[0,0],'commanded_path_xz':[[0,0]],'speed':0})
    f['facts']['late_kill'] = dict(entity_id='event:42', field='public_kill_feed', observed_at_seconds=18,
                                   available_at_seconds=20.8, value={'victim_entity_id':actor})
    assert not decision_grounding(f)['control']['reported_deaths']
    del f['facts']['late_kill']
    b = bind_brief(bind_personal_checkpoint(freeze(b)), selection)
    f = b['frame']
    p = brief_context(f)
    assert p == round_call(b,'review_personal_action',{})
    assert p['decision_grounding']['control']['check_before_moving']
    assert p['decision_grounding']['control']['reported_deaths'] == []
    assert 'late_kill' not in p['facts']
    a = answer(f)
    assert validate_decision(a,f)['status']=='FAIL'
    a['immediate_action']='先看自己是否灰屏。灰屏只报点，还能操作再往队友身边靠。'
    assert validate_decision(a,f)['status']=='PASS'
    a['switch_if']='你/队友灰屏，就维持回撤并报点'
    assert validate_decision(a,f)['status']=='FAIL'


def test_resource_checks_preserve_conditional_coaching_and_separate_waves():
    b, _ = contact_bundle()
    f = b['frame']
    f['task']['personal_grounding'] = VERSION
    f['facts']['wave'] = dict(entity_id='lane:mid',field='lane_current_units_and_groups',observed_at_seconds=20,
        value=dict(lane='mid',count_scope='own_team_observed_live_only',counts=[],
                   units=[dict(born_at=t) for t in (1,2,19)],wave_spawn_clock={'observed_starts':[1,18]}))
    lane, = decision_grounding(f)['lanes']
    assert lane['allied_birth_groups']==[dict(start=1,surviving_samples=2),dict(start=18,surviving_samples=1)]
    for sentence in ('顺手收掉中路现成的一波己方兵线','吃下己方中路兵线','若营地空了，说明被反，立刻改方向。'):
        assert grounding_errors({'immediate_action':sentence},f)
    assert not grounding_errors({'immediate_action':'己方兵不能补刀。看见可补的敌兵再留下，没有活野怪就先确认其他营地。'},f)


def test_wrong_confirmed_gear_is_caught_but_hypothetical_purchase_is_allowed(tmp_path,monkeypatch):
    class DistinctItems(Source):
        def fetch(self, source_id, url, **kwargs):
            evidence,payload = super().fetch(source_id,url,**kwargs)
            if url.endswith('item.json'):
                payload['data']['9999']['name']='另一件装备'
            return evidence,payload
    publish(tmp_path,monkeypatch,DistinctItems('甲装备'))
    b, = preload_combat([frame()],tmp_path)
    b['frame']['task']['personal_grounding'] = VERSION
    assert inventory_contradictions(b,{'objective':'你上次可见的装备是另一件装备。'})
    assert not inventory_contradictions(b,{'objective':'若你的装备是另一件装备，再改变走法。'})
    assert not inventory_contradictions(b,{'objective':'你上次可见的装备是甲装备。'})


def test_frozen_role_survives_roam_and_mcp_order_is_invariant():
    b,_ = contact_bundle()
    f=b['frame']
    actor=f['decision']['player_entity_id']
    f['task'].update(personal_grounding=VERSION,bottom_lane_actors={'support':actor},
                     round_comparison={'lane':'mid'})
    assert decision_grounding(f)['perspective']['position']=='辅助'
    changed=deepcopy(f)
    changed['facts']=dict(reversed(list(f['facts'].items())))
    assert decision_grounding(f)==decision_grounding(changed)
    assert grounding_errors({'objective':'你作为中单，准备对线。'},f)
    assert not grounding_errors({'objective':'你可以在推线后短暂支援中路。'},f)


def test_either_ready_does_not_enable_a_single_required_spell():
    b,_=contact_bundle()
    f=b['frame']
    f['task']['personal_grounding']=VERSION
    option={'action':'等他走近，用 Q 消耗。','preconditions':['Q/W 至少有一个可用']}
    assert grounding_errors({'options':[option]},f)
    option['preconditions']=['确认 Q 可用并且目标进入 Q 的距离。']
    assert not grounding_errors({'options':[option]},f)


def test_resource_landmarks_are_opt_in_for_existing_frozen_frames():
    from lol_coach.decision_grounding import RESOURCE_LANDMARK_VERSION
    b,_=contact_bundle()
    b=bind_personal_checkpoint(b)
    f=b['frame']
    assert f['task']['resource_landmark_version']==RESOURCE_LANDMARK_VERSION
    f['decision'].update(at_seconds=0,build='16.22.836.1077')
    f['task']['external_lane_roles']={'ally':{'JUNGLE':f['decision']['player_entity_id']}}
    assert len(decision_grounding(f)['jungle_departure']['choices'])==2
    answer={'immediate_action':'没有活野怪就停在当前位置等下一屏。'}
    assert grounding_errors(answer,f)
    del f['task']['resource_landmark_version']
    assert 'jungle_departure' not in decision_grounding(f)
    assert not grounding_errors(answer,f)
def test_lane_count_uses_only_this_side_and_clock_and_does_not_compare_a_single_wave():
    from lol_coach.decision_grounding import lane_total_errors
    frame=dict(decision={'at_seconds':90,'observer_team_id':100},facts={'w':{'observed_at_seconds':90}})
    lane=dict(fact_id='w',lane='bot',count_scope='observer_filtered_visible_units',
              counts=[dict(team_id=100,count=n) for n in (3,6,1)]+[dict(team_id=200,count=4)])
    wrong='下路还有己方9个兵的存活采样需要有人照应。'
    assert lane_total_errors('why',wrong,frame,[lane])
    assert not lane_total_errors('why',wrong.replace('9','10'),frame,[lane])
    assert not lane_total_errors('why','这波下路还有己方9个兵。',frame,[lane])
    frame['facts']['w']['observed_at_seconds']=85
    assert not lane_total_errors('why',wrong,frame,[lane])
