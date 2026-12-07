"""Prospective wave and camp comparisons for the selected player's frozen frame."""
from math import isfinite
import re

from .reasoning_frame import number
from .round_chain import _check_bundle
from .round_options import _coordination_wave, _jungle_observation


WAVE_ACTIONS = {
    'leave': ('离开或不碰兵', '对手若留下清兵或塔前截线，先前无人干预的推向就会改变。'),
    'last_hit': ('只补尾刀', '等敌兵进入可击杀血线再出手。先看双方增援和对手是否持续打兵。'),
    'slow_push': ('慢推', '先建立少量兵力优势，再收手等下一批己方兵。对手能先清掉前波，就叠不起来。'),
    'fast_push': ('速推', '把可用普攻和技能打在敌兵上；要让兵进塔，还要等己方残兵安全走到塔前。'),
}
CAMP_NAMES = ('blue', 'gromp', 'red', 'raptors', 'krugs', 'wolves', 'scuttle', 'dragon', 'baron')


def player_forecast_text(text):
    """Translate forecast identifiers in player-facing prose, preserving the original receipt."""
    if not text:
        return text
    labels = {'compare_wave_plans':'兵线推演', 'estimate_camp_exit':'清营估算',
              'insufficient_inputs':'资料不足，暂时算不出结果'}
    # Evidence IDs remain linked from the evidence panel. A parenthesis containing only
    # those citations contributes no words to the lesson or to its synchronized audio.
    citation=r'(?:[FC]\d{2,3}|这条记录|这两条采样)'
    text=re.sub(r'[（(]\s*'+citation+r'(?:\s*[/、，,和与]\s*'+citation+r')*\s*[）)]','',text)
    return re.sub(r'[a-z]+(?:_[a-z]+)+', lambda m:labels.get(m[0], m[0]), text)


def requested_wave_lane(question):
    """Resolve an explicit single-lane comparison without guessing a player's lane or DPS."""
    if (not question or not re.search(r'比较|对比|各会|区别|哪种|哪一种', question)
            or re.search(r'(?:不用|不必|无需|不要|别|不用再|先不|不用另外|不需要)(?:再|去)?(?:比较|对比)', question)):
        return None
    lanes = [lane for lane, label in (('top','上'), ('mid','中'), ('bot','下'))
             if re.search(label + r'(?:路|线)', question)]
    actions = (r'速推|快推', r'慢推|囤线', r'尾刀', r'现在走|离开|不碰兵|不管这波')
    if len(lanes) == 1 and sum(bool(re.search(p, question)) for p in actions) >= 2:
        return lanes[0]
    return None


_WAVE = r'(?:[上中下]线|(?:这波|下一波|[上中下]路)?(?:小兵|兵线|兵群)|这波(?:[上中下]路)?兵)'
_TIME = r'(?P<seconds>\d+(?:\.\d+)?|[一二两三四五六七八九十百]+)\s*秒(?:钟)?(?:后|内|左右)?'
_ARRIVAL = r'(?P<event>进塔|撞塔|到塔|送进塔|交汇|相遇)'
_PREDICTIONS = [
    re.compile(_WAVE + r'(?:会|将在|在|还要|再过|预计|大约|约|还需|只需|要|将){0,5}' +
               _TIME + r'(?:就|会|一定|必然|才能|就能|自然|能|可|被){0,4}' + _ARRIVAL),
    re.compile(_TIME + r'(?:这波|这队)?' + _WAVE + r'(?:会|就|一定|必然|就能|自然|能|可|被){0,4}' + _ARRIVAL),
]


def wave_timing_claim_errors(bundle, trace, answer):
    """Require a matching forecast horizon, separate from time to clear the front line."""
    from .decision_grounding import _coaching_lines
    errors = []
    frame = bundle['frame']
    for path, line in _coaching_lines(answer):
        for clause in re.split('[，,。；;！？\\n]', line):
            claim = next((m for p in _PREDICTIONS if (m := p.search(clause))), None)
            if not claim or re.search(r'(?:若|如果|假设)(?:看到|发现)?$|先看|再看|看到|是否|未知|无法确认|不能确定|未必|不代表',
                                      clause[:claim.start()]) or re.search(r'是否|未必|不能确定|不确定|能否|未知',clause[claim.end():]):
                continue
            lanes = [lane for lane,label in [('top','上'),('mid','中'),('bot','下')]
                     if re.search(label+r'(?:路|线)',clause)]
            field = 'next_clash_at' if claim['event'] in ('交汇','相遇') else 'crash_at'
            receipts = [r['content'] for e in trace if e['event']=='tool_results' for r in e['results']
                        if r.get('name')=='compare_wave_plans' and r['content'].get('frame_id')==frame['frame_id']
                        and (not lanes or lanes==[r['content'].get('lane')])]
            # The implemented forecast explicitly returns null for both horizons. If
            # it gains a timing model, only certify a value from the matching query.
            if len(lanes)==1 and re.fullmatch(r'\d+(?:\.\d+)?',claim['seconds']):
                expected = frame['decision']['at_seconds'] + float(claim['seconds'])
                if any(number(r.get(field)) and abs(r[field]-expected)<0.01 and r == compare_wave_plans(
                        bundle, lanes[0], r['assumptions']) for r in receipts):
                    continue
            evidence = ('兵线工具回执缺少对应时刻' if receipts and all(r.get(field) is None for r in receipts)
                        else '本停点没有与该路和秒数吻合的兵线推演依据')
            errors.append(dict(path=path,message=f'{evidence}。清掉眼前兵群的时间不能代替进塔或下波交汇时间；请说明玩家随后要观察什么。'))
    return errors


PAIR = {'type': 'array', 'minItems': 2, 'maxItems': 2,
        'items': {'type': 'number', 'minimum': 0}}


def _object(properties):
    return {'type': 'object', 'properties': properties, 'additionalProperties': False}


WAVE_INPUT = _object({
    **{k: PAIR for k in ('ally_front_hp', 'enemy_front_hp', 'damage_per_second_to_allies',
                         'allied_minion_dps_to_enemies', 'next_reinforcement_in_seconds')},
    'player_dps_by_action': _object({k: PAIR for k in WAVE_ACTIONS if k != 'leave'}),
})
CAMP_INPUT = _object({k: PAIR for k in ('effective_camp_dps', 'starting_hp_fraction',
                                        'incoming_damage_fraction', 'healing_fraction')})


def _bounds(value, *, fraction=False):
    if (not isinstance(value, list) or len(value) != 2 or not all(number(v) for v in value)
            or not 0 <= value[0] <= value[1] or (fraction and value[1] > 1)):
        raise ValueError('expected a finite nonnegative ordered interval')
    return list(value)


def _inputs(value, schema):
    if not isinstance(value, dict) or set(value) - schema['properties'].keys():
        raise ValueError('unknown resource forecast input or scope override')
    result = {}
    for key, val in value.items():
        field = schema['properties'][key]
        result[key] = (_inputs(val, field) if field['type'] == 'object'
                       else _bounds(val, fraction=key == 'starting_hp_fraction'))
    return result


def _depletion(hp, rate):
    if not hp or not rate or rate[0] <= 0:
        return None
    if not all(isfinite(v) for v in rate):
        raise ValueError('forecast exceeds finite range')
    seconds = [hp[0]/rate[1], hp[1]/rate[0]]
    if not all(isfinite(t) for t in seconds):
        raise ValueError('forecast exceeds finite range')
    return seconds


def _wave_branch(common, key):
    extra = [0, 0] if key == 'leave' else common.get('player_dps_by_action', {}).get(key)
    base = common.get('allied_minion_dps_to_enemies')
    applied = [a+b for a, b in zip(base, extra)] if base is not None and extra is not None else None
    enemy = _depletion(common.get('enemy_front_hp'), applied)
    ally = _depletion(common.get('ally_front_hp'), common.get('damage_per_second_to_allies'))
    arrival = common.get('next_reinforcement_in_seconds')
    outcome = 'insufficient_inputs'
    if ally and enemy:
        if ally[1] < enemy[0]:
            losing, finish = 'ally_front_cleared_first', ally
        elif enemy[1] < ally[0]:
            losing, finish = 'enemy_front_cleared_first', enemy
        else:
            losing, finish = 'either_front_may_clear_first', None
        if arrival is None:
            outcome = 'reinforcement_arrival_unknown'
        elif arrival[1] < min(ally[0], enemy[0]):
            outcome = 'reinforcement_before_either_clear'
        elif finish and finish[1] < arrival[0]:
            outcome = losing
        else:
            outcome = 'clear_order_or_arrival_overlaps'
    label, condition = WAVE_ACTIONS[key]
    return dict(action=key, label=label, inspect=condition,
                seconds_to_clear_enemy_if_uninterrupted=enemy, seconds_to_lose_allies_if_uninterrupted=ally,
                outcome_before_reinforcement=outcome)


def compare_wave_plans(bundle, lane, assumptions):
    """Compare the local contacting groups, excluding detached cohorts and future arrivals."""
    frame = _check_bundle(bundle)
    if lane not in ('top', 'mid', 'bot'):
        raise ValueError('unknown lane')
    d = frame['decision']
    values = _inputs(assumptions, WAVE_INPUT)
    obs = _coordination_wave(frame, lane)
    return dict(frame_id=frame['frame_id'], observer_team_id=d['observer_team_id'], actor_id=d['player_entity_id'],
                at_seconds=d['at_seconds'], lane=lane, observed=obs,
                model='conditional_constant_effective_damage_until_first_clear_or_reinforcement',
                assumptions=values, options=[_wave_branch(values, k) for k in WAVE_ACTIONS],
                scope='各区间由调用方明示，只模拟已接敌前排到一方清空或首次增援。整路兵力、基地出生钟不能充当接敌人数和到线时钟。',
                checks=['只对当前接敌的双方兵群取血量，其他出生批次另算；无敌方覆盖时保留多种可能。',
                        '尾刀与慢推使用实际能打在敌兵上的有效输出。掉血、换目标、技能耗尽或对手介入后重算。',
                        '若单人不能安全破线、敌兵会先获得增援，且打野能在窗口内到场，才考虑喊打野护送或解线。'],
                crash_at=None, next_clash_at=None)


def _personal_hp(frame):
    d = frame['decision']
    hero = next(h for h in frame['lineup'] if h['entity_id'] == d['player_entity_id'])
    samples = []
    for fid in hero.get('current_fact_ids', []):
        f = frame['facts'][fid]
        if f['entity_id'] != d['player_entity_id'] or f['field'] != 'personal_hud_state':
            continue
        bounds = f['value'].get('health_fraction_interval')
        if bounds is not None:
            samples.append(dict(fact_id=fid, sampled_at=f['observed_at_seconds'], age_seconds=f['age_seconds'],
                                hp_fraction=_bounds(bounds, fraction=True)))
    return max(samples, key=lambda r:r['sampled_at'], default=None)


def _remaining_hp(start, harm, heal):
    if start is None or harm is None or heal is None:
        return None
    # Healing may occur before damage and be wasted at full HP. Death stops further healing.
    lower = max(0, min(1, start[0]+heal[0]) - harm[1]) if start[0] > harm[1] else 0
    upper = min(1, max(0, start[1]+heal[1]-harm[0]))
    if start[1] == 0:
        upper = 0
    return [lower, upper]


def estimate_camp_exit(bundle, camp, assumptions):
    """Use only prefix observations; a completed camp is never a target to attack now."""
    frame = _check_bundle(bundle)
    if camp not in CAMP_NAMES:
        raise ValueError('unknown camp')
    d = frame['decision']
    values = _inputs(assumptions, CAMP_INPUT)
    actor = d['player_entity_id']
    obs = _jungle_observation(frame, actor)
    sampled_hp = _personal_hp(frame)
    camp_rows = [s for s in obs['last_personal_observations'] if s['camp'] == camp]
    fresh = next((s for s in camp_rows if s['age_seconds'] == 0 and s['state'] == 'engaged'), None)
    rate = obs['constant_damage_rate_scenario']
    if not fresh or not rate or rate['evidence_id'] != fresh['fact_id']:
        rate = None
    monster = fresh.get('monster_hp') if fresh else None
    duration = _depletion([monster, monster], values.get('effective_camp_dps')) if number(monster) else None
    start = values.get('starting_hp_fraction')
    if start is None and sampled_hp and sampled_hp['age_seconds'] == 0:
        start = sampled_hp['hp_fraction']
    end_hp = _remaining_hp(start, values.get('incoming_damage_fraction'), values.get('healing_fraction')) if fresh else None
    previous = [dict(camp=s['camp'], fact_id=s['fact_id'], observed_at=s['sampled_at'],
                     observed_elapsed_seconds=s['observed_clear_seconds'])
                for s in obs['last_personal_observations'] if s['state'] == 'cleared']
    return dict(frame_id=frame['frame_id'], observer_team_id=d['observer_team_id'], actor_id=actor,
                at_seconds=d['at_seconds'], camp=camp, selected_camp_observations=camp_rows,
                observed_completed_camps=previous, latest_player_hp=sampled_hp, assumptions=values,
                remaining_seconds_if_dps_held=duration, last_damage_rate_scenario=rate,
                hp_fraction_on_finish_if_uninterrupted=end_hp,
                survival='may_die_or_be_interrupted' if end_hp is not None and end_hp[0] == 0 else 'unverified',
                scope='仅本人当刻正在打的营地可外推。假设伤害与回血都以同一最大生命计，最多回满；拉脱、升级改变上限或英雄介入即失效。',
                checks=['保留惩戒与交惩分别指定有效输出；未观测到惩戒、宠物、药水或技能时不默认触发。',
                        '离营后再计到场路程、可用技能以及队友能否继续等；敌方打野的位置和剩血仍须独立可见证据。'])
