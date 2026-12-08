"""Read models for the single-player classroom. Hindsight has a separate entry point."""
import json
from pathlib import Path
import re

from .dialogue_session import load_checkpoint
from .classroom_edition import classroom_checkpoint, classroom_reason, present
from .player_review import _clock, _observed
from .reasoning_frame import digest, number
from .round_chain import _source
from .classroom_waves import wave_map
from .classroom_vision import vision_at
from .classroom_camps import camp_resources
from .resource_forecast import player_forecast_text


def _manifest(session):
    manifest = json.loads((Path(session) / 'manifest.json').read_bytes())
    if manifest.get('schema') != 'round-agent-session/v1' or manifest.get('perspective') != 'personal':
        raise ValueError('需要一份已封存的个人复盘。')
    return manifest


def _title(answer):
    text = player_forecast_text(answer.get('objective') or answer.get('change') or answer['immediate_action'])
    clauses = re.compile(r'[，。！？；\n]')
    title = clauses.split(text, maxsplit=1)[0].strip() or text
    status_only = re.compile(r'(?:先)?(?:确认|核对|检查|看一下|看看|看)?(?:本人|自己|你|角色)?'
                             r'(?:是否|是不是|能否|能不能|还能不能|还能|能|有没有)?'
                             r'(?:正常)?(?:操作|移动|动|灰屏|被控|响应)')
    if status_only.fullmatch(title):
        action = player_forecast_text(answer.get('immediate_action') or '')
        for clause in clauses.split(action) + clauses.split(text)[1:]:
            clause = clause.strip()
            if clause and not status_only.fullmatch(clause):
                return clause
    return title


def session_summary(session):
    manifest = _manifest(session)
    subject = manifest['verified_subject']
    roster = [dict(champion=hero['champion'], team=hero['team_id'], role=hero.get('assigned_role'))
              for hero in subject.get('roster', [])]
    champion, team = subject['local_champion'], subject['local_team_id']
    stops = []
    scope = None
    for index, row in enumerate(manifest['steps'], 1):
        if row['status'] != 'completed':
            continue
        bundle, answer = classroom_checkpoint(session, index)
        decision = bundle['frame']['decision']
        signature = decision['player_entity_id'], decision['build']
        at = decision['at_seconds']
        if (scope is not None and signature != scope) or (stops and at <= stops[-1]['at']):
            raise ValueError('暂停点身份、版本或顺序与会话不符。')
        scope = signature
        stops.append(dict(step=index, at=at, clock=_clock(at), title=_title(answer)))
    role = next((hero['role'] for hero in roster if (hero['champion'], hero['team']) == (champion, team)), None)
    return dict(champion=champion, team=team, role=role, build=scope[1] if scope else None,
                match_id=subject.get('match_id'), roster=roster, stops=stops,
                coverage=dict(available=len(stops), total=manifest.get('planned_stops', len(manifest['steps']))),
                duration=stops[-1]['at'] if stops else 0, duration_clock=stops[-1]['clock'] if stops else None)


def _point(xz, when, at):
    # Same 1-second freshness window as the offline replay minimap renderer.
    if (not number(when) or not 0 <= when <= at or at - when > 1 or
            not isinstance(xz, (tuple, list)) or len(xz) != 2 or not all(number(n) for n in xz)):
        return None
    return dict(x=xz[0], z=xz[1], at=when)


def _map(frame, source=None):
    from .classroom_assets import map_info

    decision = frame['decision']
    team, at = decision['observer_team_id'], decision['at_seconds']
    lineup = {hero['entity_id']: hero for hero in frame['lineup']}
    latest = {}
    waves = wave_map(frame)
    for fid, fact in frame['facts'].items():
        field, value = fact['field'], fact['value']
        observed = fact['observed_at_seconds']
        if not 0 <= observed <= fact.get('available_at_seconds', observed) <= at:
            continue
        if field in ('allied_path_start_sample', 'observer_visibility'):
            actor = fact['entity_id'].removeprefix('entity:')
            hero = lineup.get(actor)
            if not hero:
                continue
            if field == 'allied_path_start_sample':
                if hero['relation'] != 'ally' or value.get('observer_team_id') != team:
                    continue
                point = _point(value.get('xz'), observed, at)
            else:
                if hero['relation'] != 'enemy' or value.get('team_id') != team:
                    continue
                pos = value.get('last_observed_position') or {}
                point = _point(pos.get('xz'), pos.get('sampled_at'), at) if value.get('visible') is True else None
            if actor not in latest or observed > latest[actor][0] or (observed == latest[actor][0] and point is None):
                latest[actor] = observed, point, fid

    units = []
    for actor, hero in lineup.items():
        if actor not in latest:
            continue
        _, point, fid = latest[actor]
        if point:
            relation = 'self' if actor == decision['player_entity_id'] else hero['relation']
            units.append(dict(champion=hero['champion'], relation=relation, fact_id=fid, **point))
    info = map_info(decision['build']) or {}
    resources = camp_resources(frame, info.get('camps', []), source=source)
    vision = vision_at(decision['build'], team, at, units, waves['minions'], source_sha256=source)
    return dict(units=units, resources=resources, extent=info.get('extent'), vision=vision, **waves)


def step_detail(session, step, *, replay_clock=None):
    bundle, answer = classroom_checkpoint(session, step)
    frame = bundle['frame']
    decision = frame['decision']
    actor = decision['player_entity_id']
    durable=(Path(session)/'job.json').is_file()
    def show(text):
        from .position_observations import player_map_wording
        from .teaching_phase import player_switch_action
        value=player_forecast_text(text)
        return player_map_wording(frame,player_switch_action(value,answer.get('options',[]))) if durable else value
    champion = next(hero['champion'] for hero in frame['lineup'] if hero['entity_id'] == actor)
    rec = answer.get('recommendation') or {}
    options = [dict(action=show(row['action']), gains=[show(v) for v in row.get('gains', [])],
                    costs=[show(v) for v in row.get('costs', [])])
               for row in answer.get('options', [])]
    switch = [answer['switch_if']] if answer.get('switch_if') else rec.get('switch_conditions', [])
    map_frame = frame
    if replay_clock:
        map_frame = replay_clock.frame(decision['at_seconds'])
        for fid in frame.get('personal_camp_fact_ids', []):
            map_frame['facts'][fid] = frame['facts'][fid]
        map_frame['personal_camp_fact_ids'] = frame.get('personal_camp_fact_ids', [])
    return dict(step=step, at=decision['at_seconds'], clock=_clock(decision['at_seconds']), champion=champion,
                team=decision['observer_team_id'], build=decision['build'], title=_title(answer),
                lesson=dict(objective=show(answer.get('objective') or answer.get('change')),
                            first_step=show(answer['immediate_action']),
                            why=show(classroom_reason(session, step, answer)),
                            options=options, switch_if=[show(s) for s in switch]),
                map=_map(map_frame, _source(bundle)))


def step_review(session, step):
    session = Path(session)
    _, answer = load_checkpoint(session, step)
    steps = _manifest(session)['steps']
    current = steps[step - 1]
    until = current['at_seconds'] + 30
    if step < len(steps):
        until = min(until, steps[step]['at_seconds'])
    directory=session/f'{step:02}'
    reply = _observed(directory, current, digest(answer), until)
    data = reply or {}
    detail = {}
    if reply is None:
        if (directory/'execution-receipt.json').is_file() and (directory/'execution-answer.json').is_file():
            # _observed checked the receipt, empty selection, scope, player and clock above.
            detail['empty_reason']='这段回放已经核过，短窗里没有能确认的后续动作。'
        elif step==len(steps) and (session/'execution-course.json').is_file():
            from .file_model_bridge import file_sha256
            course=json.loads((session/'execution-course.json').read_bytes())
            if (course.get('manifest_sha256')==file_sha256(session/'manifest.json')
                    and number(course.get('replay_end')) and course['replay_end']<=current['at_seconds']):
                detail['empty_reason']='这一停已经到回放结尾，没有后续时间可回看。'
    result = dict(available=reply is not None, observed=data.get('observed_actions'),
                  tradeoff=data.get('tradeoff'), lesson=data.get('lesson'), unknowns=data.get('unknowns', []), **detail)
    return present(session, step, 'review', result)
