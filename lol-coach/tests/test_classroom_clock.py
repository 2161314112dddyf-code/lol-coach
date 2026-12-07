import hashlib
from math import nextafter

import pytest

from lol_coach import classroom_clock
from scripts import export_vision_channels


@pytest.fixture
def clock(monkeypatch):
    raw = b'fixture'
    source = hashlib.sha256(raw).hexdigest()
    own, other, creep = 1, 2, 3
    def row(when, offset, **rest):
        return dict(time_seconds=when, source=dict(chunk=1, offset=offset, stream=1), **rest)
    def path(when, offset, eid, x):
        return row(when, offset, entity_id=eid, world_waypoints_xz=[[x, 10], [x+30, 10]], speed=10)
    def packet(when, offset, opcode):
        return dict(time=when, param=creep, stream=1, chunk=1, offset=offset, opcode=opcode, payload=b'')
    def channel(when, offset, state):
        return row(when, offset, subject='entity:0x2', team_id=100, mode='transition', visible=state)
    monkeypatch.setattr(classroom_clock, 'MAP11_REPLAYS', {source})
    monkeypatch.setattr(classroom_clock, 'container_info', lambda _: {
        'version': classroom_clock.VERSION, 'metadata': {'gameLength': 10000}})
    monkeypatch.setattr(classroom_clock, 'reviewed_heroes', lambda _: {
        own: dict(name='Ally', team_id=100), other: dict(name='Enemy', team_id=200)})
    monkeypatch.setattr(classroom_clock, 'minion_birth', lambda _: (100,'top'))
    monkeypatch.setattr(classroom_clock, 'minion_class', lambda _: 'melee')
    monkeypatch.setattr(classroom_clock, 'packets', lambda _: iter([
        packet(2, 3, 0x456), packet(5, 6, 0x2e7), packet(7, 9, 0x456)]))
    monkeypatch.setattr(classroom_clock, 'iter_path_samples', lambda *a,**kw: iter([
        path(1, 1, own, 10), path(2, 2, creep, 9000), path(3, 4, creep, 30),
        path(4, 5, other, 40), path(6, 8, other, 60), path(8, 12, other, 80)]))
    monkeypatch.setattr(export_vision_channels, 'channels_22', lambda *a: ([
        channel(3, 4, True), channel(5, 6, False), channel(7, 10, True)], {}, {}))
    return classroom_clock.ReplayClock(raw, source, dict(build=classroom_clock.VERSION, observer_team_id=100,
                                                          player_entity_id='0x1'))


def test_clock_minions_follow_half_open_lifetime_and_drop_prior_incarnation(clock):
    def top(at):
        return clock.frame(at)['facts']['top']['value']['units']
    assert top(nextafter(2, 0)) == []
    assert top(2)[0]['last_xz'] is None  # A same-tick position packet came before this birth.
    assert top(3)[0]['last_xz'] == [30, 10]
    assert top(nextafter(5, 0))[0]['born_at'] == 2
    assert top(5) == []
    assert top(7)[0]['sampled_at'] is None
    assert top(4)[0]['sampled_at'] == 3  # Rewinding after reuse returns the original lifetime.


def test_clock_enemy_needs_an_observation_in_the_current_visible_interval(clock):
    def enemy(at):
        return clock.frame(at)['facts'].get('entity:0x2')
    assert enemy(3) is None
    assert enemy(4)['value']['last_observed_position'] == dict(xz=[40,10], sampled_at=4)
    assert enemy(nextafter(5, 0)) is not None
    assert enemy(5) is None and enemy(6) is None
    assert enemy(7) is None  # The hidden movement at 6 must not appear on re-entry.
    assert enemy(8)['value']['last_observed_position'] == dict(xz=[80,10], sampled_at=8)


@pytest.mark.parametrize('bad', [-0.01, 10.01, float('nan')])
def test_clock_rejects_invalid_game_time(clock, bad):
    with pytest.raises(ValueError):
        clock.frame(bad)
