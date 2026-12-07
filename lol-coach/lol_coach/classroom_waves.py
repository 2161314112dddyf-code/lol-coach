"""Allied lane-minion positions at the selected clock, with sample provenance."""
from .lane_tracking import estimate_path
from .movement_1622 import ORIGIN, VERSION
from .reasoning_frame import number


def _point(value):
    return isinstance(value, (tuple, list)) and len(value) == 2 and all(number(axis) for axis in value)


def _estimated(unit, sample, at, build):
    path = unit.get('path')
    if not isinstance(path, dict) or build != VERSION or sample['at'] == at:
        return None
    entity = path.get('entity_id')
    if type(entity) is int:
        entity = hex(entity)
    points = path.get('world_waypoints_xz')
    source = path.get('source') or {}
    if (not entity or entity != unit.get('entity_id') or source.get('stream') != 1
            or path.get('time_seconds') != sample['at'] or not isinstance(points, (list, tuple))
            or len(points) < 2 or not all(_point(p) for p in points)
            or list(points[0]) != [sample['x'], sample['z']]):
        return None
    relative = [[x - ORIGIN[0], z - ORIGIN[1]] for x, z in points]
    event = dict(kind='path_command', entity_id=entity, time_seconds=sample['at'],
                 relative_waypoints=relative, path_speed=path.get('speed'), source=source)
    try:
        result = estimate_path(event, at)
    except ValueError:
        return None
    if result['motion_state'] != 'moving_estimate':
        # Passing the scheduled endpoint provides no new position observation.
        return None
    x, z = result['relative_position_estimate']
    return dict(sample, x=x + ORIGIN[0], z=z + ORIGIN[1], status='estimated', estimate_at=at,
                sampled_xz=[sample['x'], sample['z']])


def wave_map(frame):
    decision = frame['decision']
    team, at = decision['observer_team_id'], decision['at_seconds']
    minions, last_seen = [], []
    lanes, wave_counts = {}, {}
    for fid in frame.get('lane_fact_ids', []):
        fact = frame['facts'][fid]
        value = fact['value']
        lane = value.get('lane')
        if (fact['field'] != 'lane_current_units_and_groups' or lane not in ('top', 'mid', 'bot')
                or fact['entity_id'] != 'lane:' + lane or fact['observed_at_seconds'] != at
                or fact.get('available_at_seconds', at) != at or value.get('observer_team_id') != team
                or value.get('count_scope') != 'own_team_observed_live_only'):
            continue
        if lane in lanes:
            raise ValueError('Multiple allied lane snapshots at the same clock')
        counts = dict(registered=0, recent=0, estimated=0, last_seen=0, unlocated=0)
        recent_samples = 0
        for i, unit in enumerate(value['units']):
            birth, sampled, xz = unit.get('born_at'), unit.get('sampled_at'), unit.get('last_xz')
            if not number(birth) or not 0 <= birth <= at:
                continue
            counts['registered'] += 1
            if not number(sampled) or not birth <= sampled <= at or not _point(xz):
                counts['unlocated'] += 1
                continue
            age = at - sampled
            row = dict(id=unit.get('entity_id') or f'{fid}:{i}', fact_id=fid, lane=lane, kind=unit['kind'],
                       x=xz[0], z=xz[1], at=sampled, age=age, status='recent' if age <= 1 else 'last_seen')
            if age <= 1:
                recent_samples += 1
            estimate = _estimated(unit, row, at, decision.get('build'))
            if estimate is not None:
                row = estimate
            counts[row['status']] += 1
            if row['status'] == 'last_seen':
                last_seen.append(row)
            else:
                minions.append(row)
        lanes[lane] = dict(registered=counts['registered'], recent=recent_samples)
        wave_counts[lane] = counts
    return dict(minions=minions, last_seen_minions=last_seen, lanes=lanes, wave_counts=wave_counts)
