"""Relative bearings use Map11 x east / z north, independent of the observer's spawn."""
import math
import re

from .reasoning_frame import number
from .teaching_evidence import EVIDENCE_VERSION

_NAMES = {
    'Ahri':('阿狸','九尾妖狐'), 'Amumu':('阿木木','木木','殇之木乃伊'), 'Darius':('诺手','德莱厄斯','达瑞厄斯','达瑞斯','诺克萨斯之手'),
    'Ezreal':('伊泽瑞尔','伊泽','EZ','探险家'), 'Jayce':('杰斯','未来守护者'), 'Jhin':('烬','戏命师'),
    'Karma':('卡尔玛','扇子妈','天启者'), 'Nautilus':('诺提勒斯','泰坦','深海泰坦'),
    'Aatrox':('剑魔','暗裔剑魔','亚托克斯','阿托克斯'),
    'Caitlyn':('女警','凯特琳','皮城女警'), 'KogMaw':('大嘴','克格莫','深渊巨口'),
    'Katarina':('卡特琳娜','卡特','不祥之刃'), 'TahmKench':('塔姆','塔姆肯奇','河流之王'),
    'MasterYi':('剑圣','易大师','无极剑圣'), 'Yone':('永恩','封魔剑魂'),
    'Pantheon':('潘森','不屈之枪'), 'TwistedFate':('卡牌大师','卡牌','崔斯特'),
}
_DIRECTION = r'(?:东北|东南|西北|西南|东|西|南|北)'


def localize_champions(text):
    names = {hero:aliases[0] for hero,aliases in _NAMES.items()}
    names.update(Caitlyn='女警',KogMaw='大嘴',TahmKench='塔姆',Aatrox='剑魔',Yone='永恩',
                 MasterYi='剑圣',Katarina='卡特琳娜')
    return re.sub(r'[A-Za-z]+',lambda m:names.get(m[0],m[0]),text)


def bearing(origin, target):
    dx,dz=target[0]-origin[0],target[1]-origin[1]
    if dx==0 and dz==0:
        return dict(dx=0,dz=0,gap=0,direction='重合')
    sectors=('东','东北','北','西北','西','西南','南','东南')
    idx=math.floor((math.atan2(dz,dx)+math.pi/8)/(math.pi/4))%8
    return dict(dx=round(dx,1),dz=round(dz,1),gap=round(math.hypot(dx,dz),1),direction=sectors[idx])


def _point(pos):
    return isinstance(pos,(list,tuple)) and len(pos)==2 and all(number(x) for x in pos)


def command_path_spacing(facts, command, vector):
    """Conditional spacing along every commanded segment, for one stationary sampled hero."""
    if not command or not vector.get('command_gap_if_target_stays') or len(vector.get('fact_ids', [])) != 2:
        return None
    move = facts.get(command['fact_id'], {}).get('value', {})
    peer = facts.get(vector['fact_ids'][1], {})
    value = peer.get('value', {})
    target = value.get('xz') if peer.get('field') == 'allied_path_start_sample' else (
        (value.get('last_observed_position') or {}).get('xz') if peer.get('field') == 'observer_visibility' else None)
    path = move.get('commanded_path_xz')
    start = move.get('start_xz')
    if not (_point(target) and _point(start) and isinstance(path,list) and path and all(map(_point,path))
            and start == command['start'] and path[-1] == command['goal']):
        return None
    nearest = math.dist(start,target)
    closes = opens = False
    for end in path:
        dx, dz = end[0]-start[0], end[1]-start[1]
        squared = dx*dx + dz*dz
        if squared:
            projection = ((target[0]-start[0])*dx + (target[1]-start[1])*dz) / squared
            fraction = max(0, min(1, projection))
            nearest = min(nearest, math.dist(target,(start[0]+fraction*dx,start[1]+fraction*dz)))
            closes |= projection > 0
            opens |= projection < 1
        start = end
    return dict(minimum_distance=round(nearest,1), contains_approach=closes, contains_separation=opens)


def scene_positions(frame, rows, *, include_team):
    d=frame['decision']
    at,owner=d['at_seconds'],d['player_entity_id']
    heroes={h['entity_id']:h for h in frame['lineup']}
    positions, deaths, enemy_sight={}, {}, {}
    cmd=None
    observe_motion = frame.get('task', {}).get('teaching_evidence_version') == EVIDENCE_VERSION
    player_samples = {}
    for fid,row in rows:
        val=row['value']
        key=row['entity_id'].removeprefix('entity:')
        when=row['observed_at_seconds']
        field=row['field']
        if observe_motion and key == owner and row.get('unit') == 'map11_world_xz':
            point = val.get('start_xz') if field == 'personal_movement_sample' else (
                val.get('xz') if field == 'allied_path_start_sample' else None)
            if _point(point) and 0 <= when <= row.get('available_at_seconds',when) <= at:
                same_time = player_samples.setdefault(when, {})
                sample = tuple(point)
                same_time[sample] = min(fid, same_time.get(sample, fid))
        if field=='public_kill_feed':
            victim=val.get('victim_entity_id')
            if victim in heroes and (victim not in deaths or deaths[victim]['at']<when):
                killer=heroes.get(val.get('killer_entity_id'),{})
                deaths[victim]=dict(victim=heroes[victim]['champion'],killer=killer.get('champion'),at=when,fact_id=fid)
        if field=='personal_movement_sample' and key==owner and (cmd is None or when>cmd['at']):
            path=val.get('commanded_path_xz')
            src=val.get('start_xz')
            if path and _point(src) and _point(path[-1]) and row.get('unit')=='map11_world_xz':
                cmd=dict(at=when,fact_id=fid,start=src,goal=path[-1],**bearing(src,path[-1]))
        if key not in heroes:
            continue
        if field=='allied_path_start_sample' and heroes[key]['relation']=='ally' and row.get('unit')=='map11_world_xz':
            point=val.get('xz')
        elif field=='observer_visibility' and val.get('team_id')==d['observer_team_id'] and heroes[key]['relation']=='enemy':
            # Choose the newest queried visibility record before examining its position.
            if key in enemy_sight and enemy_sight[key][0]>=when:
                continue
            enemy_sight[key]=(when,val,fid)
            continue
        else:
            continue
        if _point(point) and (key not in positions or when>positions[key][0]):
            positions[key]=(when,point,fid)
    for key,(_,val,fid) in enemy_sight.items():
        point=val.get('last_observed_position') or {}
        when=point.get('sampled_at')
        if val.get('visible') is True and number(when) and 0<=when<=at and _point(point.get('xz')):
            positions[key]=(when,point['xz'],fid)
    own=positions.get(owner)
    result=dict(command=cmd, public_deaths=list(sorted(deaths.values(),key=lambda x:(x['at'],x['fact_id']))),
        own_to_hero=[],basis='以本人采样为起点；东为+x、北为+z，仅比较一秒内位置。未知方位时称“朝可见的某人”，不能自行补方位、草丛、路程或已到达。公开阵亡后先确认复活才能继续把死者作为目标。')
    if observe_motion:
        # Two observed starts measure displacement over an interval. The goal of a
        # command is a different observation and says nothing about arrival.
        times = sorted(player_samples)[-2:]
        segment = None
        if len(times) == 2 and all(len(player_samples[t]) == 1 for t in times):
            start, end = [next(iter(player_samples[t])) for t in times]
            segment = dict(sampled_at=times, fact_ids=[player_samples[t][p] for t,p in zip(times,(start,end))],
                           **bearing(start,end))
        result['movement_evidence'] = dict(last_observed_segment=segment,
            command_age_seconds=at-cmd['at'] if cmd else None,
            scope='两次本人起点给出该区间的实际净位移。最新指令给出曾点的方向。要换方向、回线或折返，请指定新的可见落点；当前是否仍在走要看画面。')
    if include_team and frame.get('task', {}).get('teaching_evidence_version') == EVIDENCE_VERSION:
        allies = sorted(key for key, hero in heroes.items() if key != owner and hero['relation'] == 'ally')
        stale = [heroes[key]['champion'] for key in allies if key not in positions or at-positions[key][0] > 1]
        result['ally_comparison'] = dict(
            status='no_fresh_player_sample' if not own or at-own[0] > 1 else 'partial' if stale else 'complete',
            player_sample=dict(at=own[0], age_seconds=round(at-own[0],2), fact_id=own[2]) if own else None,
            missing_fresh_ally_samples=stale, nearest_sampled=[],
            scope='只比较同窗内的直线间距。最近不证明队友活着、可到场或愿意接应。')
    if not include_team or own is None or at-own[0]>1:
        return result
    for key,(when,pos,fid) in sorted(positions.items()):
        if key!=owner and at-when<=1:
            vector=dict(champion=heroes[key]['champion'],relation=heroes[key]['relation'],
                        sampled_at=[own[0],when], fact_ids=[own[2],fid], **bearing(own[1],pos))
            if cmd and at-cmd['at']<=1 and list(cmd['start'])==list(own[1]):
                endpoint_gap=math.dist(cmd['goal'],pos)
                delta=endpoint_gap-math.dist(cmd['start'],pos)
                vector['command_gap_if_target_stays']=dict(endpoint_gap=round(endpoint_gap,1),delta=round(delta,1),
                    change='拉远' if delta>0.05 else '接近' if delta<-.05 else '不变')
            result['own_to_hero'].append(vector)
    if 'ally_comparison' in result:
        from .lane_follow import lane_follow_geometry
        lane_window = lane_follow_geometry(frame, positions)
        if lane_window:
            result['bottom_lane_follow'] = lane_window
        peers = [v for v in result['own_to_hero'] if v['relation'] == 'ally']
        if peers:
            closest = min(v['gap'] for v in peers)
            result['ally_comparison']['nearest_sampled'] = [v['champion'] for v in peers if v['gap'] == closest]
    return result


def _opposite(label,vector):
    return (('西' in label and vector['dx']>=0) or ('东' in label and vector['dx']<=0)
            or ('北' in label and vector['dz']<=0) or ('南' in label and vector['dz']>=0))


def _current_motion_error(text, frame, relations):
    """An order and measured displacement can jointly contradict an assumed heading."""
    motion = relations.get('movement_evidence') or {}
    segment = motion.get('last_observed_segment')
    cmd = relations['command']
    at = frame['decision']['at_seconds']
    if not (segment and cmd and 0 <= at-segment['sampled_at'][-1] <= 1 and
            0 <= at-cmd['at'] <= 1 and segment['gap'] and cmd['gap']):
        return None
    stop = (r'(?:^|[，,：:])\s*(?:你|本人)?(?:应该|应|先|立即|立刻|马上)?(?:停止|中止|结束|停下)'
            r'(?:继续)?(?:向|朝|往)(' + _DIRECTION + r')(?:侧|边|方)?(?:的|继续)?(?:深入|推进|前进|前压|移动|走)')
    ongoing = r'(?:你|本人)(?:正(?:在)?|仍在|还在)(?:向|往|朝)(' + _DIRECTION + r')(?:侧|边|方)?(?:深入|推进|前进|前压|移动|走)'
    for sentence in re.split(r'[。；;！？]', text):
        claim = re.search(stop, sentence) or re.search(ongoing, sentence)
        if not claim or re.search(r'若|如果|假设|假如|一旦|倘若|是否|不能确定|先确认|当时|上一回合|刚才|'
                                  r'看到.{0,10}(?:你|本人)',
                                  sentence[:claim.start()+1]):
            continue
        direction = claim[1]
        if _opposite(direction, cmd) and _opposite(direction, segment):
            return (f'最近两次本人起点的净位移向{segment["direction"]}，最新指令向{cmd["direction"]}。'
                    f'没有当下向{direction}推进的依据。若要换路，说明新落点；若玩家画面显示已转向，则按画面处理。')
    return None


MISSING_ALLY_RANK = '缺少可比较的本人和队友同窗位置，无法给最近接应者排名。'


def qualify_missing_ally_rank(text, frame, relations):
    """Replace only the unsupported ranking and keep the surrounding coaching."""
    def correct_sentence(match):
        sentence = match[0]
        if MISSING_ALLY_RANK not in _ally_claim_errors(sentence, frame, relations):
            return sentence
        return re.sub(r'[^，,]+', lambda part: (
            '双方没有同时的位置采样，先看哪位队友在你这侧、能不能一起动'
            if MISSING_ALLY_RANK in _ally_claim_errors(part[0],frame,relations) else part[0]),sentence)
    return re.sub(r'[^。；;!?！？]+',correct_sentence,text)


def _ally_claim_errors(text, frame, relations):
    """Resolve explicit distance rankings and unnamed directional anchors against this receipt."""
    comparison = relations.get('ally_comparison')
    if not comparison:
        return []
    peers = [v for v in relations['own_to_hero'] if v['relation'] == 'ally']
    named_allies = [h['champion'] for h in frame['lineup'] if h['relation'] == 'ally'
                    and h['entity_id'] != frame['decision']['player_entity_id']]
    issues = []
    def conditional_prefix(prefix):
        # A later question about willingness does not qualify an earlier distance claim.
        prefix = re.split(r'否则|但(?:是)?', prefix)[-1]
        return re.search(r'若|如果|一旦|等到|等看到|假(?:设|如)|是否|能否|未必|不能确定|无法确认|不确定|'
                         r'不一定|不代表|先确认|先看清|不要|别|之前|当时|上次|尚未证实', prefix)
    for clause in re.split('[。；;!?！？]', text):
        anchor = re.search(r'(?:朝|往|向)(' + _DIRECTION + r')(?:侧|面|边|方)(?:的)?队友(?:身边)?靠', clause)
        if (anchor and not conditional_prefix(clause[:anchor.start()]) and not clause[:anchor.start()].endswith('不')
                and not any(not _opposite(anchor[1], v) for v in peers)):
            issues.append('同窗位置没有支持这个方向的队友。若要接应，请指出采到的对象及相对方位，或让玩家先在画面确认。')
        for name in named_allies:
            who = _spatial_name(name)
            rank = re.search(who + r'\s*(?:方向|离你|距本人|距你|离本人|是距你)最近(?=[（(，,。；;、\s]|$)'
                             + r'|(?:离你最近的|距本人最近的|最近的|最近(?:能靠的)?)(?:己方|队友)(?:英雄)?(?:是|为)\s*'
                             + who, clause, re.I)
            if not rank or conditional_prefix(clause[:rank.start()]):
                continue
            if name not in comparison['nearest_sampled']:
                nearest = '、'.join(comparison['nearest_sampled'])
                issues.append(f'同窗可比队友中最近的是 {nearest}，需核对本人到两人的采样间距。'
                              if nearest else MISSING_ALLY_RANK)
            elif comparison['status'] != 'complete' and not re.search(r'样本中|采样中|可比.{0,6}中|已采到的|采到的队友里', clause):
                issues.append('本帧只覆盖部分队友。可说明在有同窗样本的队友中谁最近，其余人的距离待确认。')
    return issues


def champion_aliases(name):
    return tuple(dict.fromkeys((name, localize_champions(name), *_NAMES.get(name, ()))))


def _spatial_name(name):
    aliases = champion_aliases(name)
    return '(?:' + '|'.join(re.escape(x) for x in aliases) + ')'


def _endpoint_used_as_change(sentence, relations):
    """Match an explicit change amount which instead reproduces the endpoint separation."""
    if not relations.get('command') or not re.search(r'(?:指令|命令|路径|路线)(?:的)?终点|沿(?:着)?(?:原|旧)(?:指令|命令|路线)',sentence):
        return
    vectors = [v for v in relations['own_to_hero'] if v.get('command_gap_if_target_stays')]
    if not vectors:
        return
    names = '|'.join(_spatial_name(v['champion']) for v in vectors)
    approx = r'\s*(?:大概|大约|约|了)?\s*'
    amount = r'(\d+(?:\.\d+)?)\s*码'
    item = f'({names}){approx}{amount}'
    enumerated = rf'{item}(?:\s*[、和与]\s*{item})*'
    changes = []
    for phrase in re.finditer(r'(?:更(?:加)?)?(靠近|接近|远离)(?:了)?\s*('+enumerated+r')',sentence,re.I):
        before = sentence[:phrase.start()].rstrip()
        if (re.search(r'再(?:向前|走|移动)|另下(?:一个)?指令',before[-16:])
                or re.search(rf'(?:{names})(?:也|会|将|又|再|正|主动)*$',before,re.I)):
            continue
        changes.extend((name,float(value)) for name,value in re.findall(item,phrase[2],re.I))
    reduction = rf'(?:与|和|距)\s*({names})\s*(?:之间)?的?(?:间距|距离)(?:会|将)?(?:缩短|减少|增加|拉大)(?:了)?{approx}{amount}'
    changes.extend((name,float(value)) for name,value in re.findall(reduction,sentence,re.I))
    for name,value in changes:
        vector = next(v for v in vectors if re.fullmatch(_spatial_name(v['champion']),name,re.I))
        forecast=vector['command_gap_if_target_stays']
        remaining,delta=forecast['endpoint_gap'],forecast['delta']
        if abs(value-remaining)<=1.5 and abs(value-abs(delta))>max(5,abs(delta)*.03):
            yield (f"若本人走完指令且{localize_champions(vector['champion'])}停在自己的采样点，两人起初间距"
                   f"{vector['gap']:g}码，终点间距{remaining:g}码，实际间距"
                   f"{'缩短' if delta<0 else '增加'}{abs(delta):g}码。")


def contradicted_widening(text, frame, scene):
    """Identify an explicit continuous-widening claim with one stationary hero and a closer point."""
    if not (re.search(r'指令|命令|路点',text) and re.search(r'(?:一路|全程|一直|持续|继续)(?:都|会|在)?(?:拉大|拉远|拉开|增大|变远)',text)):
        return None
    if re.search(r'无法|不能|不代表|不一定|未必|走完后|到终点后',text):
        return None
    named = [v for v in scene['own_to_hero'] if re.search(_spatial_name(v['champion']),text,re.I)]
    if len(named) != 1:
        return None
    v = named[0]
    if not re.search(_spatial_name(v['champion'])+r'(?:若|如果|仍然|仍|还)?(?:停在|留在|保持原位|不动)',text,re.I):
        return None
    spacing = command_path_spacing(frame.get('facts',{}),scene.get('command'),v)
    if spacing and spacing['minimum_distance'] < v['gap']-1:
        return v, spacing['minimum_distance']
    return None


def _between_claim_errors(text, vectors):
    """A claim of staying between two people presupposes a compatible starting position."""
    issues = []
    for clause in re.split('[，,。；;!?！？]', text):
        if '之间' not in clause or re.search(r'并非|并未|不是|不在|无法(?:确认|判断)|不能确定', clause):
            continue
        for person in vectors:
            match = re.search(_spatial_name(person['champion']) +
                              r'\s*(?:仍然?|依然|一直|目前|现在)(?:单独)?(?:留在|站在|挡在|处在|位于|在)'
                              r'(?:你|本人)(?:与|和)\s*', clause, re.I)
            if not match:
                continue
            for other in vectors:
                if (other is person or not re.match(_spatial_name(other['champion']) + r'\s*之间',
                                                    clause[match.end():], re.I)):
                    continue
                if person['dx'] * other['dx'] + person['dz'] * other['dz'] < 0:
                    issues.append(f'同窗采样中 {person["champion"]} 在本人{person["direction"]}面，'
                                  f'{other["champion"]} 在{other["direction"]}面，前者在连线起点后方。'
                                  '若要拦截，需看到其之后移动到路线上。')
    return issues


def relation_errors(path, text, frame, relations):
    issues=[dict(path=path, message=message) for message in _ally_claim_errors(text, frame, relations)]
    for sentence in re.split(r'[。；;！？!?]',text):
        issues.extend(dict(path=path,message=message) for message in _endpoint_used_as_change(sentence,relations))
        if conflict := contradicted_widening(sentence,frame,relations):
            vector, nearest = conflict
            issues.append(dict(path=path,message=f"若{localize_champions(vector['champion'])}停在采样点，原指令起点相距约{vector['gap']:g}码，沿路最近约{nearest:g}码。请分别说明沿途与终点的间距。"))
    if frame.get('task',{}).get('teaching_evidence_version') == EVIDENCE_VERSION:
        from .lane_follow import follow_claim_errors
        issues.extend(dict(path=path,message=message) for message in
                      follow_claim_errors(text,frame,relations.get('bottom_lane_follow'),_spatial_name))
    if conflict := _current_motion_error(text, frame, relations):
        issues.append(dict(path=path, message=conflict))
    if relations.get('ally_comparison'):
        issues.extend(dict(path=path, message=message)
                      for message in _between_claim_errors(text, relations['own_to_hero']))
    hero=next(h['champion'] for h in frame['lineup'] if h['entity_id']==frame['decision']['player_entity_id'])
    if (relations['public_deaths'] and all(d['victim']!=hero for d in relations['public_deaths'])
            and re.search(r'刚击杀(?:了)?(?:你|本人)的',text)):
        actual='、'.join(f'{d["killer"]}击杀{d["victim"]}' for d in relations['public_deaths'])
        issues.append(dict(path=path,message=f'本帧可用的击杀播报为{actual}。把近期播报写作本人被击杀需要本人是受害者的记录。'))
    for clause in re.split('[。；;!?！？]',text):
        cmd=relations['command']
        if cmd:
            label=re.search(r'(?:指令|命令|路径|路线)(?:方向|终点|最近|仍|是|约|大致|指向|朝|向|为|在|已下达的|行){0,6}('+_DIRECTION+')'
                            r'|(?:已下达的|当前的|目前的)(?:向|往|朝)('+_DIRECTION+r')行?(?:命令|指令|路径)'
                            r'|('+_DIRECTION+r')行命令|(?:指令|命令)终点(?:更)?靠('+_DIRECTION+r')',clause)
            if label and _opposite(next(s for s in label.groups() if s),cmd):
                issues.append(dict(path=path,message=f'本人最后的命令位移是{cmd["direction"]}（世界坐标差 {cmd["dx"]}, {cmd["dz"]}）。不能把相反方向说成原指令方向。'))
        for vec in relations['own_to_hero']:
            who='(?:'+'|'.join(re.escape(x) for x in (vec['champion'],*_NAMES.get(vec['champion'],())))+')'
            # Absolute "下路东侧" and movements away from a hero aren't a claim
            # about the bearing FROM THE PLAYER, and must stay eligible.
            direct=re.search(r'(?:朝|往|向)('+_DIRECTION+r')(?:侧|方|边|方向)?(?:朝|往|向|靠向|靠近|靠拢|移动靠近)\s*'+who,clause,re.I)
            # A compass word modifying the player's route describes that route, not a
            # bearing from the player to the champion who might appear on it later.
            relative=re.search(who+r'[^。；，,]{0,14}(?:在本人|在你|位于你|位于本人)(?:的)?('+_DIRECTION+
                               r')(?![东西南北]|(?:向|行|侧)?的?(?:路线|路径|指令))',clause,re.I)
            distance=re.search(who+r'\s*(?:距本人|离你).{0,15}码[、，, ]*(?:在|位于)('+_DIRECTION+r')',clause,re.I)
            if relative and '出现在' in relative[0] and not re.search('现在正|已经|刚刚|目前|已出现在|此刻',clause[:relative.end()]):
                from .teaching_phase import teaching_phase
                if teaching_phase(path)=='trigger':
                    relative=None  # Where an enemy might appear later is an observable stop signal.
            match=direct or relative or distance
            if match and _opposite(match[1],vec):
                issues.append(dict(path=path,message=f'由本人到 {vec["champion"]} 的同窗采样方向是{vec["direction"]}，横纵差 {vec["dx"]}, {vec["dz"]}，与原句的{match[1]}相冲突。'))
            delta=vec.get('command_gap_if_target_stays',{})
            if delta.get('change')=='拉远' and re.search(r'继续(?:沿原命令)?(?:向|往|朝)?'+_DIRECTION+r'(?:走|行)?会.{0,9}送进\s*'+who+r'.{0,8}接触范围',clause,re.I):
                issues.append(dict(path=path,message=f'若 {vec["champion"]} 停在采样点，原指令终点会增加约 {delta["delta"]} 码间距。对手的位置变化另需证据。'))
        for death in relations['public_deaths']:
            who='(?:'+'|'.join(re.escape(x) for x in (death['victim'],*_NAMES.get(death['victim'],())))+')'
            # Recent public deaths qualify the next action, never permanently remove a player.
            if frame['decision']['at_seconds']-death['at']>5 or re.search(r'(?:复活|重新确认存活|再次存活|复生|尸体|阵亡点)',clause):
                continue
            if re.search(r'(?<!不)(?<!别)(?:抓|追击|追杀|集火|控制|进场打|贴近|靠近)\s*'+who+
                         r'|(?:朝|向)\s*'+who+r'\s*(?:的)?方向(?:前压|逼近|追|靠)|(?:跟|和)\s*'+who+r'\s*(?:一起|共同)(?:走|撤|追|前压|打)',clause,re.I):
                issues.append(dict(path=path,message=f'{death["at"]:g} 秒已收到 {death["killer"]} 击杀 {death["victim"]} 的公开事件。先确认复活和实际位置，再把死者当接应或追击目标。'))
    return issues
