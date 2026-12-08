"""Static, build-pinned base orientation. This never infers a retreat's safety."""
from functools import lru_cache
import json
from math import dist
from pathlib import Path
import re

from .relative_positions import _NAMES, bearing


@lru_cache(maxsize=1)
def _nexus_anchors():
    profile=json.loads(Path(__file__).with_name('profiles').joinpath('turret_map11_16_22.json').read_bytes())
    centers={}
    for side in (100,200):
        points=[t['xz'] for t in profile['towers'] if t['team']==side and t['role']=='SR_Nexus']
        if len(points)==2:
            centers[side]=[sum(axis)/2 for axis in zip(*points)]
    return profile['version'],profile['geometry_sha256'],centers


def command_to_base(decision, command):
    version,source,anchors=_nexus_anchors()
    team=decision.get('observer_team_id')
    if not command or decision.get('build')!=version or team not in anchors:
        return None
    center=anchors[team]
    start,goal=command['start'],command['goal']
    return dict(team=team,nexus_tower_center_xz=center,static_geometry_sha256=source,
                sampled_at=command['at'],command_fact_id=command['fact_id'],
                from_start=bearing(start,center)['direction'],
                endpoint_distance_change=round(dist(goal,center)-dist(start,center),1),
                scope='正值表示走到命令终点会离本方门牙塔中心更远。位置使用静态几何；塔存亡、局部撤退与路径安全需另证。')


_RETREAT=re.compile(r'沿(?:实际(?:位移|移动|走位)方向|(?:最后(?:一条)?|当前|原)指令(?:的(?:东北|东南|西北|西南|东|西|南|北)方向)?)'
                    r'(?:继续)?(?:朝|向)(?:己方|我方|自家)基地(?:一)?侧(?:撤退|退|撤)')


def retire_direction_claims(witness,lines):
    base=witness.get('command_to_own_base') or {}
    route=witness.get('route') or {}
    if (not base or base.get('command_fact_id')!=route.get('fact') or base['endpoint_distance_change']>=-50):
        return {}
    movement=witness.get('observed_motion') or {}
    def replace(m):
        if '实际' in m[0]:
            if movement.get('gap',0)>0 and movement.get('direction')==base.get('from_start'):
                return m[0]
        elif route['first']==route['goal']:
            return m[0]
        return f"以己方基地一侧为撤退目标（原指令首段向{route['first']}，终点在起点的{route['goal']}侧）"
    changes={}
    for entry in lines.values():
        field=entry['field']
        if not (field in ('$.immediate_action','$.macro_round.map_goal') or
                re.fullmatch(r'\$\.(?:role_assignments\[\d+\]\.role|options\[\d+\]\.action)',field)):
            continue
        text=entry['text']
        fixed=_RETREAT.sub(replace,text)
        if fixed!=text:
            changes[field]=dict(value=fixed,reason='分清原指令的首段、终点和最后两次实际样点。基地侧以本方门牙塔地图位置复算。')
    return changes


def sealed_retreat_findings(bundle,lines):
    if not any(_RETREAT.search(r['text']) for r in lines.values()):
        return {}
    from .claim_witness import freeze
    from .decision_grounding import decision_grounding
    scene=decision_grounding(bundle['frame'])
    witness=freeze(bundle['frame'],scene)
    witness['command_to_own_base']=scene.get('relative_positions',{}).get('command_to_own_base')
    return {field:row['reason'] for field,row in retire_direction_claims(witness,lines).items()}


def claims_old_step_approaches(phrase, target):
    return (re.search(r'(?:走完|走到原终点|走到旧终点|继续沿原指令)[^。；]{0,20}?'
                      r'(?:向|朝|往|靠近|接近)\s*' + target + r'(?:所在侧|的方向)?(?:接近|靠)?', phrase, re.I)
            and not re.search(r'重新|另点|再点|改点|转向|掉头|不[会要]|无法|不能|能否|是否|才可能', phrase))


def old_command_claim_errors(path,text,ground):
    issues=[]
    geometry=ground.get('relative_positions',{})
    reference=geometry.get('command_to_own_base')
    heroes=geometry.get('own_to_hero',[])
    for phrase in re.split(r'[。；;！？]',text):
        if reference and 'movement_evidence' in geometry and reference['endpoint_distance_change']>50:
            # "返回方向" can mean preserving a previous return order or turning
            # around now. A detour to a named ally is not necessarily a base retreat.
            returning = re.search(
                r'(?:沿着?|按照?|顺着|照着)(?:最近|最后|上|前|刚才|原(?:来|本|有)?|旧)[^，,。；]{0,9}'
                r'(?:指令|命令|路径|路线)(?:的)?(?:返回|返程|回撤)(?:的)?方向'
                r'[^，,。；]{0,26}(?:己方|本方|自家|我方)(?:内侧|半区|基地|水晶|泉水)',phrase)
            if returning and not re.search(r'(?:若|如果|先核对|先确认)[^，,]{0,15}(?:原路|指令|基地)|'
                                           r'(?:不要|不能|并非|别|不再|不)\s*$',phrase[:returning.start()]):
                cmd=geometry['command']
                age=geometry['movement_evidence']['command_age_seconds']
                issues.append(dict(path=path,message=(
                    f'{age:.1f} 秒前的原指令指向{cmd["direction"]}，终点离己方门牙塔中心远了'
                    f' {reference["endpoint_distance_change"]:g} 码。“返回”要指明是沿这条指令还是另点地折返。'
                    '若目的是某波兵线或队友，请按当下可确认的落点说明。')))
        positive=r'(?:朝|往|向)(?:着)?(?:本方|我方|己方|自家)(?:基地|泉水|水晶|内侧)'
        span=r'[^，,]{0,28}' if 'movement_evidence' in geometry else r'.{0,28}'
        old_route=re.search(r'(?:沿|按|指令|命令|原方向)'+span+positive,phrase)
        new_order = (old_route and 'movement_evidence' in geometry and (
            re.search(r'(?:取消|收回|终止|放弃|中断|停掉|换掉)(?:最近|那条|上一条|原来的|原|旧|移动){0,3}$',
                      phrase[:old_route.start()])
            or re.search(r'重新|另点|另下|反方向|反向|转身|掉头',old_route[0])))
        if (reference and reference['endpoint_distance_change']>50 and old_route and not new_order and not
                re.search(r'(?:不是|并非|没有|并未|别|不要).{0,18}'+positive,phrase)):
            issues.append(dict(path=path,message=f'按原命令走到终点，会比起点离己方门牙塔中心远 {reference["endpoint_distance_change"]} 码。若要朝基地撤就另下命令；如指局部队友或防御位置，请点明对象及同侧证据。'))
        command=ground.get('relative_positions',{}).get('command')
        if command and command['gap']==0 and re.search(r'(?:按|沿)(?:着)?(?:最近|上一条|刚才|已下达的|已下的|当前|原有|原|旧)?(?:移动)?(?:指令|命令)(?:的)?(?:方向)?(?:继续|单独)?(?:向|往|朝)[东南西北]',phrase):
            issues.append(dict(path=path,message='上一条命令起点与终点重合，没有可延续的方位。若要往某一侧移动，说明这是新动作。'))
        for hero in heroes:
            delta=hero.get('command_gap_if_target_stays',{}).get('delta')
            aliases=(hero['champion'],*_NAMES.get(hero['champion'],()))
            target='(?:'+'|'.join(re.escape(alias) for alias in aliases)+')'
            if delta and delta > 50 and 'movement_evidence' in geometry:
                if claims_old_step_approaches(phrase, target):
                    issues.append(dict(path=path, message=f'沿原指令到终点，会离 {hero["champion"]} 的采样点'
                                       f'远约 {delta:g} 码。要接近须重新点地，并确认队友的现位置。'))
            if (delta and delta>50 and re.search(r'(?:沿|按|继续).{0,12}(?:原|当前|已有|最近).{0,10}(?:指令|命令|路线).{0,25}靠近\s*'+target+r'最近被看见的位置',phrase,re.I)):
                issues.append(dict(path=path,message=f'在 {hero["champion"]} 留在已见点的条件下，原指令终点离他反而远约 {delta:g} 码。要接近这个采样点需另下走法。'))
    return issues


def camp_clock_errors(path, text, camps):
    ages=[c['age_seconds'] for c in camps if isinstance(c.get('age_seconds'),(int,float))]
    if not ages:
        return []
    for phrase in re.split(r'[。；;！？]',text):
        stated=re.search(r'(?:这?两[个组]营地|蓝(?:和|与)蛤蟆).{0,12}?(\d+(?:\.\d+)?)\s*[—–\-至到~～]\s*(\d+(?:\.\d+)?)\s*秒前',phrase)
        if stated and all(abs(age-float(t))>max(10,.1*age) for age in ages for t in stated.groups()):
            return [dict(path=path,message='营地样本在游戏时钟上的秒数与距当前经过的秒数不同。两处样本距当前分别约为'+
                         '、'.join(f'{age:.0f}' for age in ages)+' 秒。')]
    return []


def opening_route_errors(path,text,decision,perspective):
    if (decision['at_seconds']!=0 or perspective.get('assigned_role')!='JUNGLE'
            or not re.search(r'(?:只朝.{0,16}(?:出现|可见).{0,5}活?野怪.{0,8}(?:走|移动)|不朝未确认营地方向走|没有活野怪就停在当前)',text)):
        return []
    return [dict(path=path,message='本局开局打野应能从泉水做准备并选首营、集合或守入口。允许走到已知营地附近再核对刷新和敌情，只有攻击才要求野怪已出现且在攻击距离。一直等泉水视野内有野怪没有可执行的出发条件。')]
