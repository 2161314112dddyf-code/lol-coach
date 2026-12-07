"""Source-bound HUD camp observations, including the period after a witnessed clear."""
from functools import lru_cache
from itertools import chain
import json
from pathlib import Path
import re

from .movement_1622 import RED_JUNGLE_REPLAY, TEN_PLAYER, VERSION
from .round_camps import DEFAULT_CAMP_ROOT
from .reasoning_frame import digest, number


# This reviewed match was explicitly recorded as mode=classic in
# scripts/audit_ranked_camps.py and the map/config audit matches the cached assets.
# Keep the game mode gate when reading a second-hand clock from a captured session.
_STANDARD_CAMPS = {'blue': 300, 'red': 300, 'raptors': 135, 'gromp': 135, 'wolves': 135, 'krugs': 135}
# Time from witnessed terminal tick to the next incarnation's *creation*, which
# precedes the standard 135/300s playable respawn. Floors of matching packet
# intervals in both reviewed matches. Never assert that a new spawn survived.
_CREATION_FLOORS = {'blue': 298, 'red': 298, 'gromp': 131}
# The standard Summoner's Rift rules and the much shorter 2026 buff timer for
# the Swiftplay queue are distinct. Only enable a timer for the replay's verified build/mode.
# https://www.leagueoflegends.com/en-us/news/game-updates/patch-26-1-notes/
# https://www.leagueoflegends.com/en-us/news/game-updates/patch-11-10-notes/


@lru_cache(maxsize=16)
def _hud_rows(path, modified_ns, size):
    record = json.loads(path.read_bytes())
    checksum = record.pop('record_sha256', None)
    if digest(record) != checksum or record.get('schema') != 'personal-camp-hud/v1':
        raise ValueError('invalid_camp_hud_record')
    return record


def _frame_observations(frame):
    # Do not trust the query's clock as the time when a historical record was seen.
    d = frame['decision']
    for fid in frame.get('personal_camp_fact_ids', ()):
        fact = frame['facts'].get(fid, {})
        if (fid != 'f_' + digest(fact)[:20] or fact.get('field') != 'personal_jungle_camp_observation'
                or fact.get('temporal_scope') != 'historical_personal_camp_hud'
                or fact.get('entity_id') != d['player_entity_id']):
            continue
        value = fact['value']
        at = fact.get('observed_at_seconds')
        available = fact.get('available_at_seconds', at)
        if (number(at) and number(available) and 0 <= at <= available <= d['at_seconds']
                and value.get('observer_team_id') == d['observer_team_id']):
            yield value, at, dict(fact_id=fid)


def _hud_observations(frame, source, root):
    d = frame['decision']
    actor = d['player_entity_id']
    if (not isinstance(source, str) or not re.fullmatch(r'[a-f0-9]{64}', source)
            or not re.fullmatch(r'0x[0-9a-f]+', actor)):
        return
    path = Path(root) / source / (actor + '.json')
    if not path.is_file():
        return
    stat = path.stat()
    record = _hud_rows(path, stat.st_mtime_ns, stat.st_size)
    if ((record['source_sha256'], record['team_id'], record['actor'], record['build'])
            != (source, d['observer_team_id'], actor, d['build'])):
        raise ValueError('camp_hud_source_or_perspective_mismatch')
    for row in record['observations']:
        stamp = row['available_at_seconds']
        if number(stamp) and 0 <= stamp <= d['at_seconds']:
            yield row, stamp, dict(hud_sample_sha256=digest(row))


def _channel_observations(frame, source):
    data = frame.get('camp_channels', {})
    d = frame['decision']
    if (not source or data.get('source') != source or data.get('team') != d['observer_team_id']
            or data.get('at') != d['at_seconds'] or d.get('build') != VERSION):
        return
    for row in data['observations']:
        at = row['available_at_seconds']
        if number(at) and 0 <= at <= d['at_seconds']:
            yield row, at, dict(entity_id=row['entity_id'], packet_evidence=row['packet_evidence'])


def camp_clock_rules(d, source):
    if d.get('build') == VERSION and source in (TEN_PLAYER, RED_JUNGLE_REPLAY):
        return _CREATION_FLOORS, 'measured_minimum_before_new_creation'
    if d.get('build') == VERSION and d.get('queue_id') in (400, 420, 430, 440):
        return _STANDARD_CAMPS, 'standard_summoners_rift'
    return {}, None


def camp_resources(frame, camps, *, source=None, root=DEFAULT_CAMP_ROOT):
    """Return one row per static location, with a current state only where the POV supports it."""
    d = frame['decision']
    at = d['at_seconds']
    timers,timer_basis = camp_clock_rules(d,source)
    latest = {}
    visible = set()
    for value, when, proof in chain(_frame_observations(frame), _hud_observations(frame, source, root),
                                    _channel_observations(frame, source)):
        key = value.get('locator'), value.get('camp')
        if value.get('state') == 'alive' and value.get('current') is True and 'packet_evidence' in proof:
            visible.add(key)
        if value.get('state') not in ('engaged', 'cleared', 'alive') or (key in latest and latest[key]['at'] >= when):
            continue
        obs = dict(at=when, state=value['state'], **proof)
        if value['state'] == 'alive' and 'packet_evidence' in proof:
            obs['current'] = value.get('current') is True
        death = value.get('reward_time_seconds')
        if value['state'] == 'cleared' and number(death) and 0 <= death <= when:
            obs['reward_time_seconds'] = death
        latest[key] = obs

    result = []
    for camp in camps:
        key = camp['locator'], camp['kind']
        obs = latest.get(key)
        status, respawn = 'unknown', None
        if obs:
            if obs['state'] == 'cleared':
                if camp['kind'] in timers and 'reward_time_seconds' in obs:
                    respawn = obs['reward_time_seconds'] + timers[camp['kind']]
                if at == obs['at'] or (respawn is not None and at < respawn):
                    status = 'cleared'
            elif obs['state'] == 'alive':
                if obs.get('current'):
                    status = 'alive'
            elif at == obs['at']:
                status = 'engaged'
            elif key in visible:
                status = 'alive'
        result.append(dict(kind=camp['kind'], locator=camp['locator'], x=camp['xz'][0], z=camp['xz'][1],
                           status=status, last_observation=obs, respawn_at=respawn,
                           respawn_basis=timer_basis if respawn is not None else None))
    return result
