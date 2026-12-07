"""Local teaching opportunity in the selected bottom laner's own visible wave."""
from math import dist

from lol_coach.lane_opportunities import FAR_RADIUS, FRESH_SECONDS, LOCAL_RADIUS
from lol_coach.lane_opportunity import _MECHANICS, _actor_observations, _matchup, _sample_gap
from lol_coach.movement_1622 import VERSION
from lol_coach.player_action import allied_paths
from lol_coach.reasoning_frame import number
from lol_coach.review_sightings import enemy_sightings
from lol_coach.round_options import _checked_facts


def _duo(frame):
    task = frame['task']
    actors = task.get('bottom_lane_actors')
    if actors is None:
        roles = task.get('external_lane_roles', {})
        sides = (('support','ally','UTILITY'),('carry','ally','BOTTOM'),
                 ('enemy_support','enemy','UTILITY'),('enemy_carry','enemy','BOTTOM'))
        actors = {key:roles.get(side,{}).get(role) for key,side,role in sides}
    relations = {h['entity_id']:h['relation'] for h in frame['lineup']}
    keys = ('support','carry','enemy_support','enemy_carry')
    if (not isinstance(actors,dict) or set(actors)!=set(keys) or not all(isinstance(a,str) for a in actors.values())
            or len(set(actors.values()))!=4
            or any(relations.get(actors[k]) != ('enemy' if k.startswith('enemy_') else 'ally') for k in keys)):
        return None
    return actors


def _local_bottom_wave(frame, own):
    """Use actual sampled minion coordinates; a global lane count is insufficient."""
    at = frame['decision']['at_seconds']
    for fid, fact in _checked_facts(frame, 'lane_fact_ids'):
        if (fact['field']!='lane_current_units_and_groups' or fact['entity_id']!='lane:bot'
                or fact['observed_at_seconds']!=at):
            continue
        v = fact['value']
        if v.get('observer_team_id')!=frame['decision']['observer_team_id'] or v.get('lane')!='bot':
            continue
        for unit in v.get('units', []):
            if (v.get('count_scope')!='own_team_observed_live_only'
                    and unit.get('team_id')!=frame['decision']['observer_team_id']):
                continue
            p, sampled = unit.get('last_xz'), unit.get('sampled_at')
            if (number(sampled) and 0<=at-sampled<=FRESH_SECONDS and isinstance(p,list) and len(p)==2
                    and all(number(n) for n in p) and dist(own['xz'],p)<=LOCAL_RADIUS):
                return fid
    return None


def bottom_lane_teaching(frame):
    task, decision = frame['task'], frame['decision']
    if task.get('team_coordination_trigger',{}).get('active') is not False:
        return None
    actors = _duo(frame)
    if not actors or decision['player_entity_id'] not in (actors['support'],actors['carry']):
        return None
    paths = allied_paths(frame)
    own = paths.get(decision['player_entity_id'])
    if not own or own['age_seconds']>FRESH_SECONDS:
        return None
    wave = _local_bottom_wave(frame, own)
    if not wave:
        return None
    heroes = {h['entity_id']:h for h in frame['lineup']}
    champions = {role:heroes[actor]['champion'] for role,actor in actors.items()}
    samples = _actor_observations(frame,actors,heroes,enemy_sightings(frame),paths)
    pairings = [('support','carry'),('support','enemy_carry'),('support','enemy_support'),
                ('carry','enemy_carry'),('carry','enemy_support')]
    gaps = {a+'_to_'+b:_sample_gap(samples[a],samples[b]) for a,b in pairings}
    nearby = {pair for pair, measurement in gaps.items()
              if measurement and measurement['sampled_gap_world_units']<=FAR_RADIUS}
    if 'support_to_carry' not in nearby or not any('enemy_' in pair for pair in nearby):
        return None
    positions = {role:dict(champion=champions[role],entity_id=actor, team_visible=samples[role]['visible'],
                           visibility_fact_id=samples[role]['visibility_fact_id']) for role,actor in actors.items()}
    build = decision['build']
    study = _matchup(decision['at_seconds'],build,champions,samples)
    mechanics = {c:dict(sha256=_MECHANICS[c][0],mechanism=_MECHANICS[c][1],
                        source_url=f'https://ddragon.leagueoflegends.com/cdn/16.22.1/data/zh_CN/champion/{c}.json') for c in champions.values()
                 if build==VERSION and c in _MECHANICS}
    handbook = {rid:frame['references'][rid]['title'] for rid in ('knowledge:K18','knowledge:K15','knowledge:K17')
                if frame.get('references',{}).get(rid,{}).get('kind')=='conditional_coaching_knowledge'}
    role = 'support' if actors['support']==decision['player_entity_id'] else 'carry'
    question = ('这次下路四人对线，你能用哪项普攻、技能或站位让谁为补刀付出代价？关键技能该交还是留？'
                '对手给出窗口时核对搭档到同一目标的采样。两人靠近不足以确定搭档能跟，采样也排不出未来谁先接触。'
                '说清画面出现什么再进、对方搭档如何干扰；不给窗口时，教玩家具体接哪一步。'
                '本人若是射手，从自己的补刀、消耗和走位出发；若是辅助，注意射手能否安全跟进。'
                '威胁未成立时，写可观察的下一次机会和眼下能保住什么。普通对线无需跨路巡图。')
    return dict(player_role=role,actors=positions,local_wave_fact_id=wave,own_position_fact_id=own['fact_id'],
                sampled_gaps=gaps, same_patch_mechanics=mechanics, optional_handbook_titles=handbook,
                matchup=({k:study[k] for k in ('tahm_level_phase','pre_six_plan','from_six_plan')} if study else None),
                question=question, limits='位置是带时间的采样，静态射程不证明实时已学、冷却就绪、可施放或一定命中。手册目录仅列标题，引用某卡的内容须先 get_reference 读卡。')


LANE_TEACHER_REVIEW = (
    '只在附有 bottom_lane_teaching 时复核四人下路。通读整张卡，学生是否知道威胁的对象或须先保护的人、'
    '己方搭档怎样才跟得到、敌方搭档可能怎样阻止，以及对手肯给与不肯给窗口时分别做什么。'
    '核对距同一目标的两个端点；搭档距本人近无法推出立刻接控制。按可见位置提醒先防谁，别断言谁最先接触。'
    '若眼下确实开不了，可以教留技能、争取补刀或处理当前线，并指出下一次能够动手的可见信号。'
    '以合理自拟的打法和明确的止损条件为准。不要要求照抄问题、每句话重述操作前提或固定交某个技能。'
    '若两种走法实际相同且始终只有“跟队、确认、后退”，缺少与本局对线有关的行动指导，请指出具体原句和遗漏。'
)
