"""Read the map at a game clock, independently of the teaching checkpoints."""

from bisect import bisect_right
from collections import defaultdict
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re

from .classroom_camp_packets import CampPacketIndex
from .hero_sight import reviewed_heroes, visible_path_starts
from .movement_1622 import MAP11_REPLAYS, VERSION, iter_path_samples, minion_birth, minion_class
from .replay_container import container_info, packets


class _Series:
    def __init__(self, rows):
        self.rows = sorted(
            rows, key=lambda row: (row['time_seconds'], row['source']['chunk'], row['source']['offset'])
        )
        self.times = [row['time_seconds'] for row in self.rows]

    def latest(self, at):
        i = bisect_right(self.times, at) - 1
        return self.rows[i] if i >= 0 else None


class ReplayClock:
    def __init__(self, raw, expected_sha, decision):
        from scripts.export_vision_channels import channels_22

        self.source = sha256(raw).hexdigest()
        info = container_info(raw)
        if (
            self.source != expected_sha
            or self.source not in MAP11_REPLAYS
            or info['version'] != VERSION
            or decision['build'] != VERSION
        ):
            raise ValueError('逐秒地图的回放或版本与课程不符。')
        self.decision = decision
        self.team = decision['observer_team_id']
        self.end = info['metadata']['gameLength'] / 1000
        heroes = reviewed_heroes(self.source)
        actor = int(decision['player_entity_id'], 16)
        if actor not in heroes or heroes[actor]['team_id'] != self.team:
            raise ValueError('逐秒地图的玩家与回放阵容不符。')
        self.lineup = [
            dict(
                entity_id=hex(key),
                champion=h['name'],
                relation='ally' if h['team_id'] == self.team else 'enemy',
            )
            for key, h in heroes.items()
        ]
        samples = list(iter_path_samples(raw, streams=(1,), map_id=11))
        paths = defaultdict(list)
        for row in samples:
            paths[row['entity_id']].append(row)
        self.paths = {k: _Series(v) for k, v in paths.items()}
        observations, _, _ = channels_22(raw, self.source)
        channels, sightings = defaultdict(list), defaultdict(list)
        for row in observations:
            if row['team_id'] == self.team and row['mode'] == 'transition':
                channels[row['subject']].append(row)
        for row in visible_path_starts(samples, heroes, observations):
            if row['team_id'] == self.team:
                sightings[row['subject']].append(row)
        self.visibility = {k: _Series(v) for k, v in channels.items()}
        self.sightings = {k: _Series(v) for k, v in sightings.items()}
        self.camps = CampPacketIndex(self.source, self.team, self.paths)
        self.lifetimes = []
        alive = {}
        for packet in packets(raw):
            if packet['stream'] != 1:
                continue
            self.camps.consume(packet)
            entity, op, t = packet['param'], packet['opcode'], packet['time']
            if op == 0x456:
                side = minion_birth(packet['payload'])
                if not side:
                    continue
                if entity in alive:
                    alive.pop(entity)['end'] = t
                if side[0] == self.team:
                    life = dict(
                        actor=entity,
                        born=t,
                        end=float('inf'),
                        birth_order=(packet['chunk'], packet['offset']),
                        lane={'top': 'top', 'middle': 'mid', 'bottom': 'bot'}[side[1]],
                        kind=minion_class(packet['payload']) or 'unknown',
                    )
                    alive[entity] = life
                    self.lifetimes.append(life)
            elif op == 0x2E7 and entity in alive:
                alive.pop(entity)['end'] = t

    def frame(self, at):
        if not isfinite(at) or not 0 <= at <= self.end:
            raise ValueError('地图时间超出了回放范围。')
        facts = {}
        for hero in self.lineup:
            eid = hero['entity_id']
            if hero['relation'] == 'ally':
                series = self.paths.get(int(eid, 16))
                row = series.latest(at) if series else None
                if row:
                    facts[eid] = dict(
                        entity_id=eid,
                        field='allied_path_start_sample',
                        observed_at_seconds=row['time_seconds'],
                        value=dict(observer_team_id=self.team, xz=row['world_waypoints_xz'][0]),
                    )
            else:
                key = 'entity:' + eid
                if key not in self.visibility or key not in self.sightings:
                    continue
                channel, row = self.visibility[key].latest(at), self.sightings[key].latest(at)
                if (
                    channel
                    and channel['visible'] is True
                    and row
                    and row['time_seconds'] >= channel['time_seconds']
                ):
                    facts[key] = dict(
                        entity_id=key,
                        field='observer_visibility',
                        observed_at_seconds=at,
                        value=dict(
                            team_id=self.team,
                            visible=True,
                            last_observed_position=dict(xz=row['xz'], sampled_at=row['time_seconds']),
                        ),
                    )
        lanes = {k: [] for k in ('top', 'mid', 'bot')}
        for life in self.lifetimes:
            if not life['born'] <= at < life['end']:
                continue
            actor = life['actor']
            row = self.paths[actor].latest(at) if actor in self.paths else None
            if row and (row['time_seconds'], row['source']['chunk'], row['source']['offset']) < (
                life['born'],
                *life['birth_order'],
            ):
                row = None
            unit = dict(
                entity_id=hex(actor),
                kind=life['kind'],
                born_at=life['born'],
                sampled_at=row['time_seconds'] if row else None,
                last_xz=row['world_waypoints_xz'][0] if row else None,
                path=row,
            )
            lanes[life['lane']].append(unit)
        for name, units in lanes.items():
            facts[name] = dict(
                entity_id='lane:' + name,
                field='lane_current_units_and_groups',
                observed_at_seconds=at,
                value=dict(
                    lane=name,
                    units=units,
                    observer_team_id=self.team,
                    count_scope='own_team_observed_live_only',
                ),
            )
        return dict(
            decision={**self.decision, 'at_seconds': at},
            lineup=self.lineup,
            facts=facts,
            camp_channels=self.camps.at(at),
            lane_fact_ids=list(lanes),
        )


def resolve_replay(match_id, explicit=None):
    if explicit is not None:
        return Path(explicit)
    if not re.fullmatch(r'[0-9]{1,20}', str(match_id)):
        return None
    folder = Path.home() / 'Documents/League of Legends/Replays'
    found = list(folder.glob(f'*-{match_id}.rofl'))
    return found[0] if len(found) == 1 else None
