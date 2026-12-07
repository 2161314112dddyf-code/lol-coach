from copy import deepcopy

import pytest

from lol_coach.classroom_waves import wave_map
from lol_coach.movement_1622 import VERSION


def scene():
    path = dict(entity_id=5, time_seconds=10, source={'stream': 1}, speed=10,
                world_waypoints_xz=[[100, 200], [100, 210], [200, 210]])
    return dict(decision=dict(at_seconds=13, observer_team_id=100, build=VERSION),
                lane_fact_ids=['lane'], facts={'lane': dict(field='lane_current_units_and_groups',
                entity_id='lane:bot', observed_at_seconds=13, value=dict(lane='bot', observer_team_id=100,
                count_scope='own_team_observed_live_only', units=[
                    dict(entity_id='0x5', kind='melee', born_at=1, sampled_at=10, last_xz=[100, 200], path=path),
                    dict(entity_id='0x6', kind='ranged', born_at=2, sampled_at=12.75, last_xz=[100, 200]),
                    dict(entity_id='0x7', kind='ranged', born_at=3, sampled_at=11, last_xz=[100, 200]),
                    dict(entity_id='0x8', kind='ranged', born_at=4, sampled_at=None, last_xz=None),
                    dict(entity_id='0x9', kind='melee', born_at=14, sampled_at=15, last_xz=[900, 900])
                ]))})


def test_allied_markers_partition_roster_and_interpolate_around_turn():
    view = wave_map(scene())
    assert view['lanes']['bot'] == {'registered': 4, 'recent': 1}
    assert view['wave_counts']['bot'] == dict(registered=4, recent=1, estimated=1, last_seen=1, unlocated=1)
    first, second = view['minions']
    assert (first['x'], first['z'], first['at'], first['age'], first['estimate_at']) == (120, 210, 10, 3, 13)
    assert first['sampled_xz'] == [100, 200]
    assert second['status'] == 'recent' and second['id'] == '0x6'
    assert [row['id'] for row in view['last_seen_minions']] == ['0x7']


@pytest.mark.parametrize('change', [dict(time_seconds=14), dict(entity_id=9), dict(source={'stream': 2}),
                        dict(world_waypoints_xz=[[99, 200], [120, 200]]), dict(speed=0), dict(speed=5000)])
def test_no_foreign_future_or_unconfirmed_arrival_position(change):
    frame = scene()
    frame['facts']['lane']['value']['units'][0]['path'].update(change)
    view = wave_map(frame)
    assert view['wave_counts']['bot']['estimated'] == 0
    assert [(row['id'], row['x']) for row in view['last_seen_minions']] == [('0x5', 100), ('0x7', 100)]


def test_different_clock_or_pov_cannot_supply_live_roster():
    frame = scene()
    for key, value in [('observer_team_id', 200), ('at_seconds', 14)]:
        changed = deepcopy(frame)
        changed['decision'][key] = value
        assert wave_map(changed)['lanes'] == {}
