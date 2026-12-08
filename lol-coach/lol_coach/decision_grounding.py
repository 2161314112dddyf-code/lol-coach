"""Ground personal advice in facts available on the selected team's clock."""
from bisect import bisect_right
from collections import Counter
from math import dist
import re

from .reasoning_frame import digest, number
from .relative_positions import relation_errors, scene_positions
from .teaching_evidence import EVIDENCE_VERSION, area_visibility_errors, event_claim_errors, switch_errors


VERSION = 'personal-action-grounding/v1'
RESOURCE_LANDMARK_VERSION = 'map11-resource-landmarks/v1'

POSITIONS = {'TOP':'上单', 'JUNGLE':'打野', 'MIDDLE':'中单', 'BOTTOM':'下路核心', 'UTILITY':'辅助'}


def assigned_perspective(frame):
    """Use match assignments only; location and intended destination never assign a role."""
    actor = frame['decision']['player_entity_id']
    heroes = {h['entity_id']: h for h in frame['lineup']}
    roles = {side:dict(rows) for side,rows in frame['task'].get('external_lane_roles',{}).items()}
    bottom = frame['task'].get('bottom_lane_actors') or {}
    for key,side,role in [('support','ally','UTILITY'),('carry','ally','BOTTOM'),
                          ('enemy_support','enemy','UTILITY'),('enemy_carry','enemy','BOTTOM')]:
        if bottom.get(key):
            roles.setdefault(side,{}).setdefault(role,bottom[key])
    def champion(side,role):
        h = heroes.get(roles.get(side,{}).get(role),{})
        return h.get('champion') if h.get('relation')==side else None
    own_role = next((r for r,v in roles.get('ally',{}).items() if v==actor and r in POSITIONS),None)
    result = dict(champion=heroes[actor]['champion'], actor=actor, team=frame['decision']['observer_team_id'],
                  assigned_role=own_role, position=POSITIONS.get(own_role), scope='赛前分工；停点位置和临时支援目的地不能改写分路身份。')
    if own_role in ('BOTTOM','UTILITY'):
        result.update(lane_partner=champion('ally','UTILITY' if own_role=='BOTTOM' else 'BOTTOM'),
                      opposing_carry=champion('enemy','BOTTOM'), opposing_support=champion('enemy','UTILITY'))
    elif own_role:
        result['assigned_counterpart'] = champion('enemy',own_role)
    return result


def scoped_rows(frame):
    decision = frame['decision']
    at, team = decision['at_seconds'], decision['observer_team_id']
    for fid, row in sorted(frame['facts'].items()):
        seen, val = row.get('observed_at_seconds'), row.get('value')
        if not isinstance(val, dict):
            continue
        available = row.get('available_at_seconds', val.get('available_at_seconds', seen))
        if (number(seen) and number(available) and 0 <= seen <= available <= at
                and val.get('observer_team_id', team) == team):
            yield fid, row


def inventory_sample(frame):
    actor = frame['decision']['player_entity_id']
    samples = [(r['observed_at_seconds'], r['field'] == 'personal_client_state', fid, r)
               for fid, r in scoped_rows(frame) if r['entity_id'] == actor
               and r['field'] in ('personal_client_state', 'last_observed_personal_build')
               and isinstance(r['value'].get('inventory'), list)]
    if samples:
        _, _, fid, sample = max(samples, key=lambda x: x[:3])
        return fid, sample
    return None


def _lane_view(value):
    starts = sorted(t for t in value.get('wave_spawn_clock', {}).get('observed_starts', []) if number(t))
    groups = Counter()
    for unit in value.get('units', []):
        born = unit.get('born_at')
        i = bisect_right(starts, born) if number(born) else 0
        if i:
            groups[starts[i-1]] += 1
    return dict(lane=value.get('lane'), count_scope=value.get('count_scope'), counts=value.get('counts', []),
                allied_birth_groups=[dict(start=t, surviving_samples=n) for t,n in sorted(groups.items())]
                if value.get('count_scope') == 'own_team_observed_live_only' else [])


def observed_allied_minion_total(lane, team):
    counts=lane.get('counts')
    if (lane.get('count_scope') not in ('own_team_observed_live_only','observer_filtered_visible_units')
            or not isinstance(counts,list)
            or any(not isinstance(r,dict) or type(r.get('count')) is not int or r['count']<0
                   or r.get('team_id') not in (100,200) for r in counts)):
        return None
    return sum(r['count'] for r in counts if r['team_id']==team)


def lane_total_errors(path, text, frame, lanes):
    names={'上路':'top','中路':'mid','下路':'bot'}
    issues=[]
    for clause in re.split(r'[。；;，,！？!?]',text):
        subject=re.search(r'(上路|中路|下路)(?:目前|现在|本帧|当前|共|合计|登记|观测|看到|采样|到|了|还|有|的|剩下|\s)*'
                          r'(?:己方|我方|本方)(?:一共|共|合计|登记|还剩|有|\s)*(\d+)\s*(?:个|只|名)(?:小兵|兵)(?!种)',clause)
        if not subject:
            subject=re.search(r'(上路|中路|下路)(?:当前|本帧|目前|的|\s)*(?:己方|我方|本方)'
                              r'(?:登记的|观测到的|存活的?|活着的|的|\s)*小兵(?:数量)?\s*'
                              r'(?:已到|共有|有|合计|为|还剩)\s*(\d+)\s*(?:个|只|名)',clause)
        if not subject or re.search(r'若|假如|如果|假设|可能|至少|至多|身边|附近|这波|下一波|上一波|这组',clause):
            continue
        active=[lane for lane in lanes if lane.get('lane')==names[subject[1]]
                and frame['facts'].get(lane['fact_id'],{}).get('observed_at_seconds')==frame['decision']['at_seconds']]
        if len(active)==1:
            total=observed_allied_minion_total(active[0],frame['decision']['observer_team_id'])
            if total is not None and total!=int(subject[2]):
                issues.append(dict(path=path,message=f"{subject[1]}当帧登记的己方各兵种合计{total}只，原句写成{subject[2]}只。该数只代表本次观测。"))
    return issues


def decision_grounding(frame, *, for_validation=False):
    d = frame['decision']
    actor, at = d['player_entity_id'], d['at_seconds']
    allies = {h['entity_id']: h['champion'] for h in frame['lineup'] if h['relation'] == 'ally'}
    life, deaths, movement, lanes, camps = [], {}, [], [], []
    paths, sight = {}, {}
    for fid, row in scoped_rows(frame):
        field, val = row['field'], row['value']
        seen, owner = row['observed_at_seconds'], row['entity_id']
        if field == 'personal_client_state' and owner == actor and type(val.get('is_dead')) is bool:
            life.append((seen, fid, val['is_dead']))
        elif field == 'personal_movement_sample' and owner == actor:
            movement.append((seen, fid, val.get('speed')))
        elif field == 'allied_path_start_sample' and owner in allies:
            if owner not in paths or paths[owner][0] < seen:
                paths[owner] = (seen, fid, val.get('xz'), row.get('unit'))
        elif field == 'observer_visibility' and val.get('team_id',d['observer_team_id'])==d['observer_team_id']:
            enemy_id = owner.removeprefix('entity:')
            if enemy_id not in sight or sight[enemy_id][0] < seen:
                sight[enemy_id] = (seen, fid, val.get('visible'))
        elif field == 'public_kill_feed' and (victim := val.get('victim_entity_id')) in allies:
            if victim not in deaths or seen > deaths[victim][0]:
                deaths[victim] = (seen, fid)
        elif field == 'lane_current_units_and_groups':
            lanes.append(dict(fact_id=fid, **_lane_view(val)))
        elif field == 'personal_jungle_camp_observation' and owner == actor:
            camps.append(dict(fact_id=fid, camp=val.get('camp'), state=val.get('state'), sampled_at=seen))
    observed = max(life, default=None)
    last_motion = max(movement, default=None)
    death = deaths.get(actor)
    # A path command, stationary sample, death in the past or lack of a death feed
    # cannot establish a current life state. Do not look up any subsequent event.
    status = 'unknown'
    if observed and observed[0] == at and not (death and death[0] > observed[0]):
        status = 'dead' if observed[2] else 'alive'
    active = frame['task'].get('team_coordination_trigger', {}).get('active') or frame['task'].get('brief_contact_fact_ids')
    require_check = status == 'dead' or (status == 'unknown' and bool(
        (death and (not observed or death[0] >= observed[0]))
        or (active and last_motion and last_motion[2] == 0)))
    control = dict(state=status, check_before_moving=require_check,
                   last_self_life=dict(at=observed[0], fact_id=observed[1], dead=observed[2]) if observed else None,
                   reported_deaths=[dict(champion=allies[v], at=t, fact_id=f) for v,(t,f) in sorted(deaths.items())])
    if require_check:
        control['instruction'] = '第一步先确认本人是否灰屏。灰屏只做观察、计时或报点，仍可操作或复活后才移动、施法。接应队友也要单独确认。'
    inventory = None
    if sample := inventory_sample(frame):
        fid, row = sample
        meta = frame.get('references', {}).get(frame['task'].get('combat_reference'), {})
        labels = meta.get('observed_item_names', {})
        inventory = dict(fact_id=fid, at=row['observed_at_seconds'], current=row['observed_at_seconds']==at,
                         static_release=meta.get('static_release'),
                         items=[dict(item_id=item['item_id'], count=item.get('count'),
                                     name=labels.get(str(item['item_id'])))
                                for item in row['value']['inventory'] if isinstance(item, dict) and 'item_id' in item],
                         scope='仅在采样时拥有。名称空缺时只报编号。')
    geometry = scene_positions(frame,scoped_rows(frame),include_team=True)
    # Show team distances when this decision concerns teammates or a locally visible opponent.
    keep_comparisons = for_validation and frame['task'].get('teaching_evidence_version') == EVIDENCE_VERSION
    if not keep_comparisons and not active and not any(v['relation']=='enemy' and v['gap']<=1800 for v in geometry['own_to_hero']):
        geometry['own_to_hero']=[]
        geometry.pop('ally_comparison', None)
    result = dict(perspective=assigned_perspective(frame), control=control, inventory=inventory, lanes=lanes, camps=camps,
                  relative_positions=geometry,
                  resource_scope='己方兵不可补刀，敌兵数量、经济及进塔要另证。同一路可有多波存活，不可合为一团。营地只在采样时见到接触或清除，不能据此认定现在有野可刷、仍空或被敌人反掉。')
    if last_motion:
        t,fid,_ = last_motion
        val = frame['facts'][fid]['value']
        path = val.get('commanded_path_xz')
        start = val.get('start_xz')
        if start and path and len(start)==len(path[-1])==2 and all(number(n) for n in (*start,*path[-1])):
            result['last_movement_command'] = dict(at=t,fact_id=fid,start_xz=start,command_goal_xz=path[-1],
                identical_endpoints=list(start)==list(path[-1]),straight_gap=round(dist(start,path[-1]),1),
                scope='起点是采样位置，命令终点属于计划；两点间距不是本人已经移动的距离、到达证明或目标营地。')
    if frame['task'].get('teaching_evidence_version') == EVIDENCE_VERSION:
        result['event_scope'] = '击杀播报给出双方和时刻，缺事发位置；最近的阵亡者重新接应前要确认复活并到场。移动或施法受限时先区分灰屏与短暂控制。地图间距单位为码。'
        result['vision_scope'] = '本帧可核对个别可见目标和眼的采样。整片区域和沿途地面是否有本队视野，需另看画面。'
    own = paths.get(actor)
    if own and own[3]=='map11_world_xz' and d['build']=='16.22.836.1077' and own[2]:
        from .classroom_assets import EXTENT
        x,z = own[2]
        _,_,w,h = EXTENT
        if 0 <= x <= w and 0 <= z <= h:
            horizontal = ('西','中','东')[min(2,int(3*x/w))]
            vertical = ('南','中','北')[min(2,int(3*z/h))]
            result['sample_region'] = dict(horizontal=horizontal,vertical=vertical,
                at=own[0],fact_id=own[1],basis='Map11 版本小地图边界三等分，仅作方位；坐标不证明草丛、营地、塔、路线或当前正在刷野。')
    if active:
        result['team_window'] = dict(
            allied_position_gaps=[dict(champion=allies[who],gap=round(dist(pos,own[2])),fact_ids=[own[1],fid])
                for who,(seen,fid,pos,_) in paths.items() if who!=actor and own and pos and own[2]
                and max(at-seen, at-own[0])<=1],
            enemies_without_current_sight=[h['champion'] for h in frame['lineup'] if h['relation']=='enemy'
                                          and sight.get(h['entity_id'],(None,None,None))[2] is not True],
            scope='距离是一秒内两个采样起点的直线间距。队友意愿、技能、是否已赶到和能否出手仍需确认。消失者可能支援。')
    if frame['task'].get('resource_landmark_version')==RESOURCE_LANDMARK_VERSION:
        from .base_approach import command_to_base
        from .jungle_departure import jungle_departure
        base=command_to_base(d,geometry['command'])
        if base:
            geometry['command_to_own_base']=base
        for camp in camps:
            camp['age_seconds']=round(at-camp['sampled_at'],2)
        from .jungle_departure import CAMP_CLOCK_VERSION, known_empty_camps
        if frame['task'].get('camp_clock_version')==CAMP_CLOCK_VERSION:
            result['known_empty_camps']=known_empty_camps(frame)
            if result['known_empty_camps']:
                result['resource_scope']+=' 经本人清营与本版刷新时钟确认的空营地列在 known_empty_camps，在其时间下界前排除为可刷目标。地标是营地中心，不代表入口或路口。'
        departure=jungle_departure(d,result)
        if departure:
            result['jungle_departure']=departure
    return result


# Check concrete contradictions in displayed prose, leaving nuanced choices to
# the separate evidence reviewer. Fact echoes, IDs and historical plan quotes
# are data, not newly proposed player actions.
def _coaching_lines(node, path='$'):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for key, val in node.items():
            if key not in ('facts_used','fact_refs','reference_refs','knowledge_refs','change_refs','value'):
                yield from _coaching_lines(val, f'{path}.{key}')
    elif isinstance(node, list):
        for i,val in enumerate(node):
            yield from _coaching_lines(val, f'{path}[{i}]')


def grounding_errors(answer, frame):
    if frame.get('task', {}).get('personal_grounding') != VERSION:
        return []
    packet = decision_grounding(frame, for_validation=True)
    errors = []
    versioned=frame['task'].get('resource_landmark_version')==RESOURCE_LANDMARK_VERSION
    check_teaching = frame['task'].get('teaching_evidence_version') == EVIDENCE_VERSION
    if check_teaching:
        errors.extend(switch_errors(answer, frame))
        from .assist_branch import assist_branch_errors
        from .jungle_departure import camp_plan_scope_errors
        errors.extend(assist_branch_errors(answer, frame, packet['perspective']))
        errors.extend(camp_plan_scope_errors(answer, packet))
    if versioned:
        from .base_approach import camp_clock_errors, old_command_claim_errors, opening_route_errors
        from .jungle_departure import waiting_only_errors
        errors.extend(waiting_only_errors(answer,packet))
    if packet['control']['check_before_moving']:
        step = answer.get('immediate_action','')
        if not re.search(r'灰屏|阵亡|复活|能否操作|还能操作|仍能操作|可操作|能行动|能移动|能动|存活',step):
            errors.append(dict(path='$.immediate_action',message=packet['control']['instruction']))
    own_only = bool(packet['lanes']) and all(l['count_scope']=='own_team_observed_live_only' for l in packet['lanes'])
    role = packet['perspective'].get('assigned_role')
    area = packet.get('sample_region',{})
    hidden = packet.get('team_window', {}).get('enemies_without_current_sight', [])
    for i,opt in enumerate(answer.get('options',[])):
        if not isinstance(opt,dict):
            continue
        cast = set(re.findall(r'(?:用|施放|施放一次|接|交出|开启)\s*([QWER])(?![A-Za-z/])', opt.get('action','')))
        for condition in opt.get('preconditions',[]):
            either = re.search(r'([QWER])\s*[/或]\s*([QWER])\s*至少(?:有)?一个(?:可用|就绪)',condition)
            if either and len(cast)==1 and cast.intersection(either.groups()):
                errors.append(dict(path=f'$.options[{i}].preconditions',
                    message='这条走法实际需要指定技能。另一个技能单独就绪不足以执行，分别说明所需技能和缺少它时的动作。'))
    for path, text in _coaching_lines(answer):
        if check_teaching:
            errors.extend(lane_total_errors(path,text,frame,packet['lanes']))
            errors.extend(event_claim_errors(path, text, frame, packet['relative_positions']))
            errors.extend(area_visibility_errors(path, text))
        errors.extend(relation_errors(path,text,frame,packet['relative_positions']))
        if versioned:
            errors.extend(old_command_claim_errors(path,text,packet))
            errors.extend(camp_clock_errors(path,text,packet['camps']))
            errors.extend(opening_route_errors(path,text,frame['decision'],packet['perspective']))
            if packet.get('known_empty_camps'):
                from .jungle_departure import empty_camp_claim_errors
                errors.extend(empty_camp_claim_errors(path,text,packet))
        if role == 'UTILITY' and re.search(r'(?:你(?:作为|是)|本人(?:是|担任))中[单路]',text):
            errors.append(dict(path=path,message='复盘主体已核实为下路辅助。支援中路不改变本人的分工。'))
        if role == 'UTILITY' and frame['decision']['at_seconds']==0 and re.search(r'(?:常规|默认|起手|先站到).{0,14}中路.{0,14}补(?:尾)?刀',text):
            errors.append(dict(path=path,message='开局按辅助与下路搭档的分工讲；若要特殊换线，须说明本队换线依据。'))
        clauses = re.split('[。；;！？]',text)
        if own_only and any(
                re.search(r'(?:兵线?|大波兵)(?:会|将|一定|肯定)?(?:自然|自动|必然)进塔|(?:收|吃).{0,10}(?:中线|上路线|下路线|兵线).{0,6}至少能保住经验|把这波.{0,8}兵[（(][^）)]{1,28}[）)]收掉',s)
                and not re.search(r'看到敌兵|确认敌兵|若有敌兵|可补的敌兵|敌兵到场',s) for s in clauses):
            errors.append(dict(path=path,message='这帧只有己方兵；敌兵位置、交战点、到塔及可获经验需要各自的依据。'))
        if hidden and any(re.search(r'(?:上|中|下)路(?:已经|现在|肯定|确定)?(?:没有人|无人)(?:管|防|守|来)',s)
                          and not re.search(r'若|如果|确认.{0,9}(?:没有人|无人)',s) for s in clauses):
            errors.append(dict(path=path,message='仍有对手未被本队看见。不能由其余人的位置确定整条路无人防守。'))
        if (area.get('horizontal')==area.get('vertical')=='中'
                and re.search(r'当前位置[（(]?(?:在|是)?(?:己方|红方|蓝方|自家)?基地',text)):
            errors.append(dict(path=path,message='本人的已知采样在地图中央三分区，没有位于基地或营地旁的依据。'))
        if (frame['decision']['at_seconds']==0 and re.search(r'(?:没有|没见到|没看到)(?:活)?野怪.{0,17}换(?:一|另|边)',text)
                and not re.search(r'等到.{0,7}(?:刷新|出生)|确认.{0,8}(?:反野|刷新后|已出生)',text)):
            errors.append(dict(path=path,message='开局先确认野怪出生时间。未出生也能看见空营地，不能单凭空营地换边。'))
        if (path=='$.immediate_action' and not any(c['state']=='engaged' and c['sampled_at']==frame['decision']['at_seconds'] for c in packet['camps'])
                and re.search(r'^(?:你先|先|继续)?(?:把)?这组野(?:怪)?(?:收|刷|打)完',text)):
            errors.append(dict(path=path,message='没有当秒正在交手的野怪样本，先在画面确认目标及可攻击距离。'))
        for pattern, message in (
            (r'(?:你(?:和|或|/)队友|你|本人|自己)(?:已|也)?灰屏[，,时后]*(?:就|仍|继续|先|维持)*(?:回撤|后撤|前压|位移|跟进|开团|走位)',
             '本人灰屏时只能观察、报点等，移动或施法必须等能操作。'),
            (r'(?<!不)(?<!别)(?<!无法)(?:收掉|吃下|补掉|补刀)(?:中路|上路|下路|眼前|这波|现成的|一波|这组|的|\s){0,8}(?:己方|我方|自家)(?:中路|上路|下路|的)?(?:兵线|小兵|兵)',
             '己方兵不提供补刀收入。指出真正能补的敌兵或将收益写成待确认的条件。'),
            (r'(?:营地|野区)(?:已经|是|全|已)?空(?:了)?[，,]?\s*(?:就?说明|肯定是|就是|证明)(?:已经|已|被)?(?:反|敌方|对面)',
             '营地空不能确定清理方。要断言被反，须有当时关于敌方清理者的独立证据。'),
            (r'(?:重新出现|重新露头|重新露面).{0,12}(?:发|补|打)(?:个|一|一个)?[“「]?敌人不见',
             '重新露面可提醒其位置或发危险信号，敌人不见信号对应离开视野。'),
            (r'(?:金币|钱|余额|钱有没有花掉).{0,10}(?:得|要|必须)回城才(?:能)?(?:看|知|确定)',
             '玩家在地图上也能看本人金币和背包。缺采样时让玩家核对 HUD。'),
        ):
            if re.search(pattern,text):
                errors.append(dict(path=path, message=message))
    return errors


def _sentences(node):
    for _, line in _coaching_lines(node):
        yield from re.split('[。！？；;\\n]', line)


def inventory_contradictions(bundle, answer):
    """Check explicit readings of the player's sampled inventory against versioned names."""
    frame = bundle['frame']
    if frame['task'].get('personal_grounding') != VERSION:
        return []
    meta = frame['references'].get(frame['task'].get('combat_reference'), {})
    labels = meta.get('observed_item_names', {})
    names = bundle['audit'].get('item_name_index', [])
    sample = inventory_sample(frame)
    if not sample or not labels or not names:
        return []
    if digest(names) != meta.get('item_name_index_sha256'):
        raise ValueError('item_name_index_binding_mismatch')
    fid, row = sample
    items = row['value']['inventory']
    if any(str(it['item_id']) not in labels for it in items):
        return []
    owned = {labels[str(it['item_id'])] for it in items}
    lexicon = {s:s for s in names}
    for short, full in [('多兰盾','多兰之盾'), ('多兰剑','多兰之刃'), ('多兰戒','多兰之戒')]:
        if full in lexicon:
            lexicon[short] = full
    errors = []
    for sentence in _sentences(answer):
        if not re.search(r'你(?:上次|当前|目前|身上|已有|的装备)|本人(?:状态|装备|背包)|\d+\s*秒.{0,12}级|级、.{1,10}加饰品', sentence):
            continue
        for name, canonical in lexicon.items():
            if name not in sentence or canonical in owned:
                continue
            for match in re.finditer(re.escape(name), sentence):
                left = sentence[max(0,match.start()-32):match.start()]
                right = sentence[match.end():match.end()+16]
                if (not re.search(r'(?:装备(?:栏)?(?:里|中|是|有|为)?|身上(?:有|是)?|级[、，, ]*)$',left)
                        and not re.match(r'(?:加|和|与|\+)饰品',right)):
                    continue
                if re.search(r'若|如果|假设|是否|想买|准备|计划|对面|对方|敌方|队友|考虑|没有|不是|缺少|而非',left):
                    continue
                if any(name != other and name in other and other in sentence for other in owned):
                    continue
                issue = (f'本人 {row["observed_at_seconds"]:g} 秒的背包采样对应'
                         + '、'.join(sorted(owned)) + f'。原句“{sentence.strip()}”把 {name} 当作已观测持有物；'
                         + f'请依据本局版本 {meta["static_release"]} 和冻结事实 {fid} 修正。')
                if issue not in errors:
                    errors.append(issue)
    return errors
