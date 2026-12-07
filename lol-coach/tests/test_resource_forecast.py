"""Synthetic counterfactuals and strict evidence scope for conditional resource tools."""
from copy import deepcopy
import pytest

from lol_coach.reasoning_frame import compile_frame
from lol_coach.resource_forecast import compare_wave_plans, estimate_camp_exit
from lol_coach.round_tools import ROUND_TOOLS, round_call
from test_macro_snapshot import bundles, query
from test_round_options import add_fact


@pytest.fixture
def bundle(bundles):
    return compile_frame(query(bundles, player='self', at=8))


def lane_fact(frame):
    add_fact(frame, 'lane_fact_ids', entity='lane:mid', field='lane_current_units_and_groups',
             value=dict(counts=[dict(team_id=100,kind='ranged',count=3)], lane='mid',
                        observer_team_id=100, count_scope='own_team_observed_live_only'),
             unit=None, scope='queried_at_decision_time')


def camp_fact(frame, when=8):
    frame['decision']['build'] = '16.22.836.1077'
    add_fact(frame,'personal_camp_fact_ids',entity='self',field='personal_jungle_camp_observation',
             value=dict(camp='gromp',state='engaged',observer_team_id=100,full_hp=2000,monster_hp=1500,last_full_at=4),
             unit=None,scope='historical_personal_camp_hud',when=when)


def test_single_side_sample_does_not_invent_enemy_or_crash(bundle):
    lane_fact(bundle['frame'])
    original = deepcopy(bundle)
    result = compare_wave_plans(bundle, 'mid', {})
    assert result['observed']['enemy_coverage'] == 'outside_source_coverage'
    assert result['observed']['visible_counts'] == [dict(team_id=100,kind='ranged',count=3)]
    assert len(result['options']) == 4 and result['crash_at'] is None
    assert all(r['outcome_before_reinforcement'] == 'insufficient_inputs' for r in result['options'])
    assert bundle == original


def test_wave_changes_with_action_and_reinforcement_window(bundle):
    lane_fact(bundle['frame'])
    values = dict(ally_front_hp=[100,100], enemy_front_hp=[150,150],
                  damage_per_second_to_allies=[10,10], allied_minion_dps_to_enemies=[10,10],
                  player_dps_by_action=dict(last_hit=[0,1],slow_push=[4,6],fast_push=[15,20]),
                  next_reinforcement_in_seconds=[20,22])
    def results():
        return {o['action']:o for o in compare_wave_plans(bundle, 'mid', values)['options']}
    rows=results()
    assert rows['leave']['outcome_before_reinforcement']=='ally_front_cleared_first'
    assert rows['last_hit']['outcome_before_reinforcement']=='ally_front_cleared_first'
    assert rows['slow_push']['outcome_before_reinforcement']=='clear_order_or_arrival_overlaps'
    assert rows['fast_push']['seconds_to_clear_enemy_if_uninterrupted']==[5,6]
    assert rows['fast_push']['outcome_before_reinforcement']=='enemy_front_cleared_first'
    values['next_reinforcement_in_seconds']=[1,2]
    assert all(o['outcome_before_reinforcement']=='reinforcement_before_either_clear' for o in results().values())
    values['next_reinforcement_in_seconds']=[5,5]
    assert results()['fast_push']['outcome_before_reinforcement']=='clear_order_or_arrival_overlaps'
    assert compare_wave_plans(bundle, 'mid', values)['crash_at'] is None


def test_fresh_camp_hp_and_explicit_damage_budget(bundle):
    camp_fact(bundle['frame'])
    values = dict(effective_camp_dps=[100,150],starting_hp_fraction=[.65,.75],
                  incoming_damage_fraction=[.1,.2],healing_fraction=[.03,.04])
    row = estimate_camp_exit(bundle, 'gromp', values)
    assert row['remaining_seconds_if_dps_held']==[10,15]
    assert row['last_damage_rate_scenario']['seconds_if_rate_held']==12
    assert row['hp_fraction_on_finish_if_uninterrupted']==pytest.approx([.48,.69])
    assert estimate_camp_exit(bundle,'blue',values)['hp_fraction_on_finish_if_uninterrupted'] is None
    values.update(incoming_damage_fraction=[.75,.75], healing_fraction=[1,1])
    row = estimate_camp_exit(bundle, 'gromp', values)
    assert row['hp_fraction_on_finish_if_uninterrupted'][0]==0
    assert row['survival']=='may_die_or_be_interrupted'


def test_past_camp_is_not_present_even_with_caller_rates(bundle):
    camp_fact(bundle['frame'], when=7)
    r = estimate_camp_exit(bundle,'gromp',{'effective_camp_dps':[50,100]})
    assert r['remaining_seconds_if_dps_held'] is None
    assert r['last_damage_rate_scenario'] is None
    assert r['selected_camp_observations'][0]['age_seconds']==1


def test_query_through_official_tool_dispatch(bundle):
    catalog = {tool['function']['name'] for tool in ROUND_TOOLS}
    for name, context in [('compare_wave_plans', {'lane':'mid'}), ('estimate_camp_exit', {'camp':'gromp'})]:
        assert name in catalog
        arguments = {**context, 'assumptions':{}}
        assert round_call(bundle, name, arguments)['frame_id'] == bundle['frame']['frame_id']
        with pytest.raises(ValueError, match='round_scope_is_locked'):
            round_call(bundle, name, {**arguments, 'at_seconds':1000})


@pytest.mark.parametrize('invalid',[{'team_id':200},{'ally_front_hp':[-1,10]},
    {'ally_front_hp':[False,8]}, {'player_dps_by_action':{'leave':[100,100]}},
    {'next_reinforcement_in_seconds':[8,7]}, {'damage_per_second_to_allies':[1,float('inf')]}])
def test_scope_and_bounds(bundle,invalid):
    with pytest.raises(ValueError):
        compare_wave_plans(bundle,'mid',invalid)
