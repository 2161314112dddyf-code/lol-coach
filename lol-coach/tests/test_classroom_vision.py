import pytest

from lol_coach import classroom_vision as vision
from lol_coach.ngrid import Grid


CELL = vision.EXTENT[2] / vision.RESOLUTION


def point(row, col):
    return (col + 0.5) * CELL, vision.EXTENT[3] - (row + 0.5) * CELL


def cells(result):
    return {(row, col) for row, start, end in result['estimated_runs'] for col in range(start, end)}


@pytest.fixture
def evidence(monkeypatch):
    # A vertical opaque wall at column 31 and an isolated brush cell at (32, 28).
    n = vision.RESOLUTION
    flags = [2 if c == 31 else 0 for z in range(n) for c in range(n)]
    flags[(n - 1 - 32) * n + 28] = 1
    grid = Grid((0, 0, 0), (n * CELL, 10, n * CELL), CELL, n, n, flags, {})
    monkeypatch.setattr(vision, '_terrain', lambda: ([grid, grid], []))
    index = dict(observations=[], end_seconds=300, ward_placements=[], faelight_intervals=[])
    monkeypatch.setattr(vision, '_index', lambda replay: index if replay == 'fixture' else None)
    return index


def snapshot(team, time, units=(), minions=(), source='fixture', build=vision.BUILD):
    return vision.vision_at(build, team, time, units, minions, source_sha256=source)


def test_sight_stops_at_terrain_and_uses_only_fresh_own_samples(evidence):
    x, z = point(32, 30)
    own = dict(x=x, z=z, at=49.5, relation='self', team=100)
    far_x, far_z = point(6, 6)
    far = dict(x=far_x, z=far_z, at=50, relation='ally')
    unit_rows = [own, dict(far, relation='enemy'), dict(far, team_id=200), dict(far, at=51),
                 dict(far, at=48), dict(far, alive=False)]
    # A movement estimate can only contribute at the fresh underlying sample.
    minion = dict(far, status='estimated', kind='melee', sampled_xz=[x, z])
    result = snapshot(100, 50, unit_rows, [minion, dict(minion, team=200), dict(minion, status='last_seen')])
    assert result['sources'] == {'champion': 1, 'minion': 1}
    lit = cells(result)
    assert (32, 30) in lit and (32, 29) in lit
    assert (32, 32) not in lit and (32, 28) not in lit and (6, 6) not in lit
    assert result['outside'] == 'unknown'


def test_exact_probe_belongs_to_one_team_clock_and_replay(evidence):
    name = 'ground:blue-side-gromp-camp'
    for time, visible in [(40, True), (42, False), (46, None)]:
        evidence['observations'].append(dict(subject=name, team_id=100, mode='transition', visible=visible,
            time_seconds=time, source=dict(kind='rofl_packet', chunk=4, offset=7, opcode='0x4d5')))
    assert snapshot(100, 39)['probes'] == []
    probe, = snapshot(100, 41)['probes']
    assert (probe['x'], probe['z']) == vision.PROBES[name] and probe['visible']
    assert probe['sampled_at'] == 40 and probe['records'][0]['offset'] == 7
    assert snapshot(100, 42)['probes'][0]['visible'] is False
    assert snapshot(100, 46)['probes'] == [] and snapshot(200, 41)['probes'] == []
    assert snapshot(100, 41, source='other')['probes'] == []
    assert cells(snapshot(100, 41)) == set()


def test_ward_activity_and_faelight_use_team_and_active_lifetime(evidence):
    origin = list(point(40, 12))
    def ward(entity, team, family, end):
        return dict(entity_id=entity, team_id=team, family=family, start_seconds=10, end_seconds=end,
                    placement_source={}, positions=[dict(time_seconds=11, world_xz=origin, source={})])
    evidence['ward_placements'] = [ward(7, 100, 'control_ward', 17), ward(8, 200, 'control_ward', 60),
                                   ward(9, 100, 'sight_ward', None), ward(10, 100, 'farsight_ward', None)]
    evidence['faelight_intervals'] = [dict(entity_id=7, team_id=100, start_seconds=12, end_seconds=59,
        polygon_xz=[point(5, 5), point(6, 8), point(9, 6)], pad_name='Pad', start_sources=[])]
    assert snapshot(100, 10)['sources'] == {}
    assert snapshot(100, 11)['sources'] == {'ward': 2}
    active = snapshot(100, 14)
    assert active['sources'] == {'ward': 2, 'faelight': 1} and (7, 6) in cells(active)
    assert {w['family'] for w in active['wards']} == {'control_ward', 'sight_ward'}
    assert all(set(w) == {'x','z','family','placed_at','sampled_at'} and w['sampled_at'] <= 14 for w in active['wards'])
    assert snapshot(200, 14)['sources'] == {'ward': 1}
    ended = snapshot(100, 17)
    assert ended['sources'] == {'ward': 1} and (7, 6) not in cells(ended)
    assert len(ended['wards']) == 1 and snapshot(100, 100)['wards'] == []
    assert snapshot(200, 14)['wards'] == [dict(x=origin[0], z=origin[1], family='control_ward', placed_at=10, sampled_at=11)]


def test_unavailable_terrain_never_lights_guessed_geometry(evidence, monkeypatch):
    x, z = point(5, 5)
    own = dict(x=x, z=z, team=100, relation='self', at=10)
    assert snapshot(100, 10, [own], build='different')['terrain'] == 'unavailable'
    monkeypatch.setattr(vision, '_terrain', lambda: None)
    result = snapshot(100, 10, [own])
    assert result['terrain'] == 'unavailable' and result['estimated_runs'] == []
    assert result['outside'] == 'unknown'


def test_tower_stops_at_destruction_and_never_backfills_late_identity(evidence, monkeypatch):
    tower = dict(team_id=100, registered={'at': 0}, available_at_seconds=5,
                 destroyed={'at': 12}, map_reference_xz=list(point(41, 22)))
    monkeypatch.setattr(vision, '_towers', lambda replay: dict(end_seconds=200, towers=[tower]))
    vision._tower_cells.cache_clear()
    assert snapshot(100, 4)['estimated_runs'] == []
    assert (41, 22) in cells(snapshot(100, 5))
    assert snapshot(200, 8)['sources'] == {}
    assert snapshot(100, 12)['sources'] == {}
