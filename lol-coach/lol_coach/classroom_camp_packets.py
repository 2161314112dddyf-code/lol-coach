"""Single-monster camp lifetimes corroborated by Map11 spawn paths and team entity channels."""
from bisect import bisect_left, bisect_right
from collections import defaultdict

from .movement_1622 import RED_JUNGLE_REPLAY, TEN_PLAYER


# Independently observed first 0x482 X/Z and 0x224 family on both matches.
# Each of these map locators houses one monster. A large monster's death alone
# cannot establish a wolf, raptor or krug camp clear.
ANCHORS = {
    'ed3410717ff0f37a99a7b69fb14e16ae': ('OrderBlueBuff1', 'blue', (3822, 7900)),
    '6ce1d3717da8c57a85d3b19fb14e16ae': ('ChaosBlueBuff1', 'blue', (11030, 6992)),
    '9128a3717637607ad7592b9fbaa136ae': ('OrderRedBuff1', 'red', (7764, 4022)),
    '8e98e5717e48d77965ca4c9fbaa136ae': ('ChaosRedBuff1', 'red', (7102, 10900)),
    'b3962571c4b0b079b8b7429fb14e0acf': ('OrderOwlBear', 'gromp', (2112, 8450)),
    '79474e71cb9f777a348f729fb14e0acf': ('ChaosOwlBear', 'gromp', (12678, 6430)),
}
TEAM = {b'\x56\xfd': 100, b'\x56\xfb': 200}


def _ref(p):
    return [p['chunk'], p['offset']]


class CampPacketIndex:
    def __init__(self, source, team, paths):
        self.supported = source in (TEN_PLAYER, RED_JUNGLE_REPLAY)
        self.source, self.team, self.paths = source, team, paths
        self.active = {}
        self.periods = []
        self.deaths = []
        self.rewards = defaultdict(list)
        self.last_hit = None

    def consume(self, p):
        if not self.supported or p['stream'] != 1:
            return
        op, body, eid, at = p['opcode'], p['payload'], p['param'], p['time']
        # The reward packet uses outer actor zero. Bind it to the immediately
        # preceding target's 0x0c on the same game tick, as in both HUD controls.
        # Other camps and lane CS can award gold during this same server tick.
        hit = self.last_hit
        self.last_hit = (at, eid, _ref(p)) if op == 0x0c and eid in self.active else None
        if op == 0x267 and eid == 0 and len(body) == 8 and hit and hit[0] == at:
            self.rewards[(at, hit[1])].append(dict(last_hit=hit[2], reward=_ref(p)))
        if op == 0x224:
            self._close(eid, at)
            self.active.pop(eid, None)
            anchor = ANCHORS.get(body[8:24].hex())
            series = self.paths.get(eid)
            if not anchor or series is None:
                return
            i = bisect_left(series.times, at)
            if i == len(series.times) or series.times[i] - at > .20:
                return
            path = series.rows[i]
            if tuple(path['world_waypoints_xz'][0]) != anchor[2]:
                return
            self.active[eid] = dict(locator=anchor[0], camp=anchor[1], bound=series.times[i],
                                    spawn=_ref(p), origin=[path['source'][k] for k in ('chunk', 'offset')],
                                    period=None, flag=None)
            return
        unit = self.active.get(eid)
        if unit is None:
            return
        if op in (0x4d5, 0x35b):
            observer = TEAM.get(body)
            if observer and observer != self.team:
                return
            self._close(eid, at)
            if observer == self.team and op == 0x4d5:
                period = dict(unit=unit, eid=eid, start=max(at, unit['bound']), end=float('inf'), enter=_ref(p))
                self.periods.append(period)
                unit['period'] = period
        elif op == 0x47e and body == b'\xf5':
            unit['flag'] = at, _ref(p)
        elif op in (0x2e7, 0x36c):
            period = unit['period']
            flag = unit['flag']
            if (op == 0x2e7 and len(body) == 33 and period and period['start'] <= at
                    and flag and flag[0] == at):
                self.deaths.append(dict(unit=unit, eid=eid, at=at, enter=period['enter'],
                                        flag=flag[1], terminal=_ref(p)))
            self._close(eid, at)
            self.active.pop(eid)

    def _close(self, eid, at):
        unit = self.active.get(eid)
        if unit and unit['period']:
            unit['period']['end'] = at
            unit['period'] = None

    def at(self, at):
        latest = {}
        for p in self.periods:
            if not p['start'] <= at or p['start'] >= p['end']:
                continue
            series = self.paths[p['eid']]
            # An enter identifies the model in this team's view. Only retain subsequent
            # path samples from that visible interval. Never send the global path.
            i = (bisect_right(series.times, at) if at < p['end'] else bisect_left(series.times, p['end'])) - 1
            stamp, evidence = p['start'], dict(enter=p['enter'])
            if i >= 0 and series.times[i] >= stamp:
                stamp = series.times[i]
                evidence['path'] = [series.rows[i]['source'][k] for k in ('chunk', 'offset')]
            # A resting visible unit sends no movement until it is pulled. Its team's enter
            # remains in force until an explicit leave, invalidation or lifetime end.
            self._observe(latest, p, stamp, 'alive', evidence, at < p['end'])
        for event in self.deaths:
            t = event['at']
            rewards = self.rewards.get((t, event['eid']), ())
            if t > at or len(rewards) != 1:
                continue
            evidence = {k: event[k] for k in ('enter', 'flag', 'terminal')}
            evidence.update(rewards[0])
            self._observe(latest, event, t, 'cleared', evidence, t == at)
        return dict(source=self.source, team=self.team, at=at, observations=list(latest.values()))

    @staticmethod
    def _observe(latest, event, at, state, evidence, current):
        unit = event['unit']
        key = unit['locator']
        if key in latest and latest[key]['available_at_seconds'] > at:
            return
        # Spawn and origin may predate this team's first sight. Retain those
        # references in the private index, outside the public map response.
        proof = dict(evidence)
        row = dict(locator=key, camp=unit['camp'], state=state, available_at_seconds=at,
                   current=current, entity_id=hex(event['eid']), packet_evidence=proof)
        if state == 'cleared':
            row['reward_time_seconds'] = at
        latest[key] = row
