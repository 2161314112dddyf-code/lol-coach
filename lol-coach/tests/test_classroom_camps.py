import json
from pathlib import Path

import pytest

from lol_coach.classroom_camps import camp_resources
from lol_coach.classroom_camp_packets import CampPacketIndex
from lol_coach.classroom_clock import ReplayClock, _Series
from lol_coach.file_model_bridge import file_sha256
from lol_coach.movement_1622 import RED_JUNGLE_REPLAY, TEN_PLAYER, VERSION
from lol_coach.reasoning_frame import digest


CAMP = dict(kind='gromp', locator='ChaosOwlBear', xz=[1, 2])
SOURCE = 'a' * 64
ACTOR = '0x400000b4'


@pytest.mark.parametrize('wrong_origin, extra_reward, early_leave', [
    (False, False, False), (True, False, False), (False, True, False), (False, False, True)])
def test_single_monster_needs_independent_spawn_anchor_and_own_view_and_unique_reward(
        wrong_origin, extra_reward, early_leave):
    eid = 123
    xz = [2118, 8450] if wrong_origin else [2112, 8450]
    evidence = _Series([dict(time_seconds=1.05, source=dict(chunk=1, offset=12), world_waypoints_xz=[xz])])
    index = CampPacketIndex(TEN_PLAYER, 100, {eid: evidence})

    def packet(at, op, payload, actor=eid):
        index.consume(dict(time=at, opcode=op, payload=payload, param=actor, stream=1, chunk=1, offset=op))

    packet(1, 0x224, bytes(8) + bytes.fromhex('b3962571c4b0b079b8b7429fb14e0acf'))
    packet(2, 0x4d5, bytes.fromhex('56fb'))
    assert index.at(2)['observations'] == []
    packet(3, 0x4d5, bytes.fromhex('56fd'))
    if early_leave:
        packet(9, 0x35b, bytes.fromhex('56fd'))
    packet(10, 0x47e, bytes.fromhex('f5'))
    packet(10, 0x0c, bytes(18))
    packet(10, 0x267, bytes(8), actor=0)
    if extra_reward:
        packet(10, 0x0c, bytes(18))
        packet(10, 0x267, bytes(8), actor=0)
    packet(10, 0x2e7, bytes(33))
    active = index.at(8)['observations']
    ending = index.at(10)['observations']
    if wrong_origin:
        assert active == ending == []
        return
    assert active[0]['state'] == 'alive' and active[0]['current']
    assert 'spawn' not in active[0]['packet_evidence']
    if early_leave or extra_reward:
        assert not ending[0]['current'] and ending[0]['state'] == 'alive'
    else:
        assert ending[0]['state'] == 'cleared'
        assert set(ending[0]['packet_evidence']) == {'enter', 'flag', 'terminal', 'last_hit', 'reward'}


def test_real_blue_gromp_disappears_and_opponent_camp_stays_unknown():
    folder = Path.home() / 'Documents/League of Legends/Replays'
    path = next((p for p in folder.glob('*.rofl') if file_sha256(p)==TEN_PLAYER),None)
    if not path or not path.is_file():
        pytest.skip('Reviewed ten-player ROFL is private.')
    clock = ReplayClock(path.read_bytes(), TEN_PLAYER, frame(0, observer_team_id=100,
                        player_entity_id='0x400000b2')['decision'])
    from lol_coach.classroom_assets import map_info
    def read(at):
        rs = camp_resources(clock.frame(at), map_info(VERSION)['camps'], source=TEN_PLAYER)
        return {r['locator']: r for r in rs}

    samples = read(259.19)
    assert samples['OrderOwlBear']['status'] == 'alive'
    assert samples['ChaosOwlBear']['status'] == 'unknown'
    cleared = read(259.2)['OrderOwlBear']
    assert cleared['status'] == 'cleared' and cleared['last_observation']['at'] == pytest.approx(259.1946, abs=.002)
    assert cleared['respawn_at'] == pytest.approx(390.1946, abs=.002)
    assert read(350)['OrderOwlBear']['status'] == 'cleared'
    assert read(391.5)['OrderOwlBear']['status'] == 'unknown'
    assert read(404.2)['OrderOwlBear']['status'] == 'alive'
    assert read(405.2)['OrderOwlBear']['status'] == 'unknown'
    assert read(406)['OrderOwlBear']['status'] == 'alive'
    assert read(427)['OrderOwlBear']['status'] == 'cleared'


def frame(at, **decision):
    return dict(decision=dict(dict(at_seconds=at, build=VERSION, queue_id=420,
                                   observer_team_id=200, player_entity_id=ACTOR), **decision), facts={})


def save(path, rows, **changes):
    path.parent.mkdir(exist_ok=True)
    record = dict(dict(schema='personal-camp-hud/v1', source_sha256=SOURCE, actor=ACTOR,
                       team_id=200, build=VERSION, observations=rows), **changes)
    path.write_text(json.dumps(dict(record, record_sha256=digest(record))), encoding='utf-8')


def test_clock_reads_prefix_even_without_a_lesson_at_that_time(tmp_path):
    def row(state, stamp, **extra):
        return dict(locator=CAMP['locator'], camp=CAMP['kind'], state=state, available_at_seconds=stamp, **extra)
    path = tmp_path / SOURCE / (ACTOR + '.json')
    save(path, [row('engaged', 7), row('cleared', 9.25, reward_time_seconds=9.1), row('engaged', 155)])

    def check(at, **decision):
        return camp_resources(frame(at, **decision), [CAMP], source=SOURCE, root=tmp_path)[0]

    assert check(6)['last_observation'] is None
    assert check(7)['status'] == 'engaged'
    assert check(8)['status'] == 'unknown'
    assert check(9.2)['last_observation']['state'] == 'engaged'
    assert check(9.25)['status'] == 'cleared'
    assert check(85)['respawn_at'] == pytest.approx(144.1)
    assert check(144)['status'] == 'cleared'
    assert check(144.1)['status'] == 'unknown'
    assert check(155)['status'] == 'engaged'
    assert check(85, queue_id=480)['respawn_at'] is None
    assert check(85, player_entity_id='0xdead')['last_observation'] is None
    assert camp_resources(frame(85), [CAMP], source='b' * 64, root=tmp_path)[0]['last_observation'] is None
    with pytest.raises(ValueError, match='perspective_mismatch'):
        check(85, observer_team_id=100)


def test_hud_fails_closed_on_damaged_or_misfiled_record(tmp_path):
    path = tmp_path / SOURCE / (ACTOR + '.json')
    save(path, [], source_sha256='b' * 64)
    with pytest.raises(ValueError, match='source_or_perspective_mismatch'):
        camp_resources(frame(12), [CAMP], source=SOURCE, root=tmp_path)
    data = json.loads(path.read_text(encoding='utf-8'))
    data['source_sha256'] = SOURCE
    data['extra'] = True
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError, match='invalid_camp_hud_record'):
        camp_resources(frame(12), [CAMP], source=SOURCE, root=tmp_path)


def test_private_ranked_hud_blue_buff_and_gromp_when_available():
    from lol_coach.classroom_assets import map_info
    from lol_coach.round_camps import DEFAULT_CAMP_ROOT
    if not (DEFAULT_CAMP_ROOT / RED_JUNGLE_REPLAY / (ACTOR + '.json')).exists():
        pytest.skip('The reviewed ranked HUD observations are private.')

    def check(at):
        rows = camp_resources(frame(at, queue_id=None), map_info(VERSION)['camps'], source=RED_JUNGLE_REPLAY)
        return {r['locator']: r for r in rows}

    assert check(78.5)['ChaosBlueBuff1']['status'] == 'engaged'
    assert check(78.7)['ChaosBlueBuff1']['last_observation']['at'] == 78.5
    assert check(78.75)['ChaosBlueBuff1']['status'] == 'cleared'
    at_82 = check(82)
    assert at_82['ChaosBlueBuff1']['status'] == 'cleared'
    assert at_82['ChaosOwlBear']['status'] == 'engaged'
    assert check(101)['ChaosOwlBear']['status'] == 'cleared'
    at_231 = check(231)
    assert at_231['ChaosOwlBear']['status'] == 'cleared'
    assert at_231['ChaosOwlBear']['respawn_at'] == pytest.approx(231.7596)
    assert check(232)['ChaosOwlBear']['status'] == 'unknown'
    assert check(376)['ChaosBlueBuff1']['status'] == 'cleared'
    assert check(377)['ChaosBlueBuff1']['status'] == 'unknown'
    assert all(r['last_observation'] is None for loc, r in at_231.items()
               if loc not in ('ChaosOwlBear', 'ChaosBlueBuff1'))
