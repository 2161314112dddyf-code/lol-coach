"""Give the coach a destination to plan towards before a camp is visible."""
from functools import lru_cache
import json
from pathlib import Path
import re

from .relative_positions import bearing
from .round_options import _camp_profile
from .classroom_camps import camp_clock_rules, _frame_observations
from .reasoning_frame import number

CAMP_CLOCK_VERSION='known-camp-empty-window/v1'

_CAMP_NAMES = {
    'blue': r'蓝(?:区(?:入口)?|营(?:地)?|[ ]*buff)',
    'red': r'红(?:区(?:入口)?|营(?:地)?|[ ]*buff)',
    'gromp': r'(?:蛤蟆|魔沼蛙|蛙营)', 'wolves': r'(?:狼营|狼区|三狼)',
    'raptors': r'(?:锋喙鸟|六鸟|鸟营)', 'krugs': r'(?:石甲虫|石头人营)',
}


def known_empty_camps(frame):
    """Use only clear observations already present in the frozen player's frame."""
    d=frame['decision']
    source=frame['task'].get('review_origin',{}).get('replay_sha256')
    timers,basis=camp_clock_rules(d,source)
    latest={}
    for value,when,proof in _frame_observations(frame):
        locator=value.get('locator')
        if locator and (locator not in latest or when>latest[locator][0]):
            latest[locator]=(when,value,proof['fact_id'])
    result=[]
    for locator,(when,value,fid) in sorted(latest.items()):
        kind=value.get('camp')
        death=value.get('reward_time_seconds')
        if value.get('state')!='cleared' or kind not in timers or not number(death) or not 0<=death<=when:
            continue
        earliest=death+timers[kind]
        if d['at_seconds']<earliest:
            result.append(dict(locator=locator,camp=kind,fact_id=fid,cleared_at=death,
                               floor_seconds=timers[kind],empty_until_at_least=earliest,
                               remaining_at_least=round(earliest-d['at_seconds'],2),basis=basis))
    return result


@lru_cache(maxsize=1)
def _opening():
    return json.loads(Path(__file__).with_name('profiles').joinpath('jungle_opening_16_22.json').read_bytes())


def jungle_departure(decision, ground):
    rules=_opening()
    map_profile=_camp_profile()
    team=decision['observer_team_id']
    if (ground['perspective'].get('assigned_role')!='JUNGLE' or team not in (100,200)
            or decision.get('build')!=rules['build'] or map_profile['build']!=rules['build']):
        return None
    at=decision['at_seconds']
    camp_set=[camp for camp in map_profile['camps']
              if camp['locator'].startswith({100:'Order',200:'Chaos'}[team])]
    clocked='known_empty_camps' in ground
    if clocked:
        empty={camp['locator'] for camp in ground['known_empty_camps']}
        camp_set=[camp for camp in camp_set if camp['locator'] not in empty]
    geometry=ground['relative_positions']
    command=geometry['command']
    if at==0:
        origin=rules['reference_fountain_points'][str(team)]
        reference=dict(xz=origin,source=rules['calibration_replay_sha256'],scope=rules['point_scope'])
        # Provide both sides of the player's own jungle without implying a mandatory start.
        choices=[c for c in camp_set if c['kind'] in ('blue','red')]
        instruction='买打野起始装、学本回合用到的技能，从己方泉水选红或蓝一侧的首营。可在刷新前经过己方入口，按队友和入侵信息改线；无需先在泉水看见野怪。'
    elif command and at-command['at']<=1:
        origin=command['start']
        reference=dict(xz=origin,at=command['at'],fact_id=command['fact_id'],scope='本人近期命令起点')
        choices=sorted(camp_set,key=lambda camp:bearing(origin,camp['xz'])['gap'])[:2]
        instruction='空闲且能控制时可向已知地标核对一组野或观察同侧入口；没见到怪只影响能否开打。若附近已有敌情或队友事件，先比较支援与刷野，别因缺少营地现况而要求一直原地等。'
    else:
        return None
    destinations=[]
    for camp in choices:
        vector=bearing(origin,camp['xz'])
        place=dict(camp=camp['kind'],locator=camp['locator'],xz=camp['xz'],
              river_half='上半区' if camp['xz'][1]>camp['xz'][0] else '下半区',
              direction=vector['direction'],dx=vector['dx'],dz=vector['dz'],straight_gap=vector['gap'],
              scheduled_first_spawn=rules['scheduled_first_spawn_seconds'].get(camp['kind']))
        if clocked:
            place['landmark_type']='营地中心地标；入口、岔路、草丛等位置需另证'
        destinations.append(place)
    allies=[v for v in geometry.get('own_to_hero',[]) if v['relation']=='ally'
            and not any(d['victim']==v['champion'] and at-d['at']<=5 for d in geometry.get('public_deaths',[]))]
    ally=min(allies,key=lambda v:v['gap'],default=None)
    nearby=dict(champion=ally['champion'],direction=ally['direction'],gap=ally['gap'],fact_ids=ally['fact_ids']) if ally else None
    return dict(origin=reference,choices=destinations,nearest_sampled_ally=nearby,
                control=ground.get('control',{}).get('state','unknown'),instruction=instruction,
                map_config_sha256=map_profile['config_sha256'],schedule_source=rules['schedule_source'],
                scope='候选地标和首刷规则可用于规划。路径是否畅通、路程、实时怪物存活、敌人及安全性要另查。到场看见可攻击目标，再确认距离、血蓝与所需技能或惩戒。')


def waiting_only_errors(answer, ground):
    packet=ground.get('jungle_departure')
    choices=answer.get('options',[])
    if not packet or packet['control']=='dead' or not isinstance(choices,list) or len(choices)<2:
        return []
    for option in choices:
        action=option.get('action','') if isinstance(option,dict) else ''
        waiting=re.search(r'一直等|原地(?:等|停|核对|观察)|停在(?:原地|当前|这里)|停步等(?:下|对方|队友)',action)
        if not waiting:
            return []
        # Checking the HUD briefly, interrupting a channel or holding an ambush are
        # valid decisions. Reject redundant indefinite waits attributed to blind camps.
        if not re.search(r'营地|野怪|活野|刷野|看不见目标|没有可见目标',action):
            return []
        if re.search(r'(?:朝|向|往|沿|去)(?:最近的?|当前|本人|己方|本方|可见|采样|这条|该|当时|屏幕中的?|刚才|已下达的){0,4}'
                     r'(?:队友|首营|入口|蓝营|红营|红buff|蓝buff|红区|蓝区|兵线|指令|命令|小地图|\s*[A-Z][a-z])',action):
            return []
    return [dict(path='$.options',message='两种走法都因没有可见野怪而停在原地。若本人能行动，请至少比较一种向已知地标或已见队友移动再核对的走法，说明何时停、何时退；到场能否开打另验。')]


def empty_camp_claim_errors(path,text,ground):
    issues=[]
    team=ground['perspective']['team']
    for camp in ground.get('known_empty_camps',[]):
        label=_CAMP_NAMES.get(camp['camp']) if camp['camp'] in ('blue','red','gromp') else None
        if not label or not camp['locator'].startswith({100:'Order',200:'Chaos'}.get(team,'?')):
            continue
        for clause in re.split(r'[。；;！？]',text):
            if re.search(r'(?:敌方|对面|对方).{0,5}'+label,clause,re.I):
                continue
            to=rf'(?:改走|改朝|改去|转向|改道|前往|去|转去|移向|核对).{{0,8}}{label}'
            for aim in re.finditer(to,clause,re.I):
                prefix=re.split('[，,]',clause[:aim.start()])[-1]
                if re.search(r'(?:别|不要|不能|无需|不用|避免|放弃|不再|不应|不可|不必|不该)[^，,]{0,18}$',prefix):
                    continue
                tail=re.split(r'[，,]\s*(?:再去|再到|随后去|然后去|接着去)',clause[aim.start():])[0]
                if (re.search(r'做眼|放眼|插眼|排眼|扫眼|支援|接队友|接应',tail)
                        and not re.search(r'打(?:蓝|红|野)|刷(?:蓝|红|野)|攻击(?:这组|野怪)',tail)):
                    continue
                if (re.search(r'刷|开打|活野|有野|有怪|攻击|核对.{0,5}(?:营地|活怪|存活)',tail)
                        and not re.search(r'不能刷|仍空|来不及刷新|尚未刷新|不为刷野',tail)):
                    issues.append(dict(path=path,message=f'{camp["locator"]} 确证已清，按本版本时钟至少还有 {camp["remaining_at_least"]:g} 秒才能重新创建。请换一个可核对的营地。若只经这里布眼或支援，请说明目的。'))
                    break
    return issues


def camp_plan_scope_errors(answer, ground):
    """An entrance can be scouted even during a known camp vacancy.

    Check a named opportunity only within its own action/step and only when
    the step actually cites that exact camp's clear and proposes attacking.
    """
    issues = []
    blocks = [('options', answer.get('options', [])),
              ('follow_through.steps', (answer.get('follow_through') or {}).get('steps', []))]
    for path, rows in blocks:
        for i, row in enumerate(rows):
            action = row.get('action', '')
            attempt = action + '。' + row.get('if_confirmed', '')
            if not re.search(r'(?:活野怪|活怪|有怪|野怪).{0,28}(?:开打|再打|再攻击|普攻|惩戒)', attempt):
                continue
            if re.search(r'只(?:为|去|经过|是去)?.{0,5}(?:布眼|做眼|插眼|支援|接应)|(?:别的|其他|另一组)(?:可打的)?野怪', attempt):
                continue
            for camp in ground.get('known_empty_camps', []):
                label = _CAMP_NAMES.get(camp['camp'])
                if not label or camp['fact_id'] not in row.get('fact_refs', []):
                    continue
                if not camp['locator'].startswith({100:'Order', 200:'Chaos'}.get(ground['perspective']['team'], '?')):
                    continue
                for sentence in re.split(r'[。；;！？]', action):
                    if (re.search(r'(?:对方|敌方|对面).{0,5}' + label, sentence, re.I)
                            or re.search(r'其他(?:组|营地|野怪)|另一(?:组|处|营地)|刷新后|重生后', sentence)):
                        continue
                    if re.search(label + r'.{0,8}(?:是否有|有没有|有无|还有没有)(?:可打的)?(?:活野怪|活怪|野怪|怪)'
                                 r'[^。；;！？]{0,22}(?:未知|不清楚|不确定|没证据)', sentence, re.I):
                        issues.append(dict(path=f'$.{path}[{i}].action', message=
                            f'这条刷野分支引用的 {camp["locator"]} 已清，暂停时至少还有 {camp["remaining_at_least"]:g} 秒才可能刷新。'
                            '当前不能以这里可能有这组野为出发理由。相邻入口的通路、视野与其他营地仍可未知；'
                            '如果是去做眼、支援或打另一组，请说明实际目标。'))
                        break
    return issues
