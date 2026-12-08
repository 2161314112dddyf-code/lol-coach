"""Freeze the witness for a coaching claim at the player's decision time."""
import re

from itertools import combinations

from .relative_positions import bearing, champion_aliases, localize_champions

_HISTORY = re.compile(r'^(?:上一?(?:次|停|轮|回合|帧|计划)|上个(?:回合|停点)|旧计划|前一(?:停|帧))'
                      r'(?:的)?(?:封存|第一步|已判|判断|计划|首选|建议|要求|让|叫|要|是|先|默认|定|想|应|选)')
_PLACEHOLDER = re.compile(r'(?<![A-Za-z0-9_])F\d{2,3}(?![A-Za-z0-9_])')
_VIS_UNKNOWN = re.compile(r'(?:本帧)?(?:对其)?可见性(?:查询|记录|状态)?(?:为|是|仍)?(?:未观测/未解析|未解析|未知|无记录)')
_IN_PLACE = r'(?:停在原位|静止|不动|留在采样点|停在采样点)'


def freeze(frame, scene, *, movement_geometry=True, skill_scope=True):
    at = frame['decision']['at_seconds']
    heroes = {}
    for row in frame.get('lineup', []):
        name = row['champion']
        heroes[row['entity_id']] = dict(name=name, chinese=localize_champions(name),
                                        side=row['relation'], visibility=None, last_position=None)
    for fid, row in frame['facts'].items():
        actor = row.get('entity_id','').removeprefix('entity:')
        hero = heroes.get(actor)
        t = row.get('observed_at_seconds')
        if not hero or not isinstance(t, (float,int)) or not 0 <= t <= at or row.get('available_at_seconds',t)>at:
            continue
        typ, value = row['field'], row['value']
        if typ=='visibility' and type(value) is bool:
            previous = hero['visibility']
            if previous is None or t > previous['at']:
                hero['visibility'] = dict(at=t, visible=value, fact=fid)
        pos = None
        if typ=='allied_path_start_sample' and hero['side']=='ally':
            if value.get('observer_team_id',frame['decision']['observer_team_id'])==frame['decision']['observer_team_id']:
                pos = value.get('xz')
        if typ=='observer_visibility' and value.get('team_id')==frame['decision']['observer_team_id']:
            sample = value.get('last_observed_position') or {}
            pos, t = sample.get('xz'), sample.get('sampled_at')
        if (isinstance(pos,list) and len(pos)==2 and all(type(x) in (int,float) for x in pos) and
                isinstance(t,(int,float)) and 0<=t<=at and
                (not hero['last_position'] or t>hero['last_position']['at'])):
            hero['last_position'] = dict(at=t, age=round(at-t,2), xz=pos, fact=fid)
    geo = scene.get('relative_positions') or {}
    by_name = {r['champion']:r for r in geo.get('own_to_hero',[])}
    owner=heroes.get(frame['decision']['player_entity_id'],{}).get('last_position')
    for h in heroes.values():
        h['relative'] = by_name.get(h['name'])
        pos=h['last_position']
        h['dated_bearing']=(dict(direction=bearing(owner['xz'],pos['xz'])['direction'],
                                 own_at=owner['at'],peer_at=pos['at']) if owner and pos else None)
    cmd = geo.get('command')
    route = None
    if cmd:
        data = frame['facts'][cmd['fact_id']]['value']
        start = cmd['start']
        pts = data.get('commanded_path_xz', [])
        first = next((p for p in pts if p!=start), None)
        if first and isinstance(first,list) and len(first)==2 and all(type(v) in (int,float) for v in first):
            route = dict(first=bearing(start,first)['direction'],goal=cmd['direction'],
                         age=round(at-cmd['at'],2),fact=cmd['fact_id'])
            if movement_geometry:
                route['own_start_to_goal']=bearing(start,pts[-1])['gap']
    previous = (frame.get('task',{}).get('previous_plan') or {}).get('decision_card') or {}
    player=next((r for r in frame.get('lineup',[]) if r['entity_id']==frame['decision']['player_entity_id']),{})
    from .skill_availability import skill_knowledge
    return dict(**({'skill_scope':skill_knowledge(frame)} if movement_geometry and skill_scope else {}),
                **({'scope_revision':2} if movement_geometry else {}), heroes=heroes, route=route, readiness=player.get('current_skill_readiness'), observed_motion=(geo.get('movement_evidence') or {}).get('last_observed_segment'),
                previous_action=previous.get('immediate_action'), at=at)


def _mentions(hero, text):
    return (any(n.lower() in text.lower() for n in champion_aliases(hero['name'])) or
            hero['name']=='MasterYi' and bool(re.search(r'(?:^|[、，：侧])易(?=[、，。:：等])',text)))


def trigger_field(field):
    return bool(re.search(r'(?:\.response_cue|\.switch_if|\.return_by|\.fallback|\.if_denied|\.if_open|\.check_when|\.opponent_reply|'
                          r'\.(?:switch_conditions|abort_signals|preconditions|enemy_responses)\[\d+\])$',field))


def current_state_cannot_refute_trigger(field, text, finding):
    """A single past measurement cannot negate a possible next observation.

    This applies only to an observable future cue and an objection about its having
    already occurred. Mechanics, attribution, current-state premises and numbers
    keep their independent checks.
    """
    if not finding:
        return False
    quote=finding.get('quote',text)
    if quote not in text:
        return False
    if (not trigger_field(field) or
            re.search(r'\d|射程|斩杀|伤害|必中|一定|必定|已经|已确认|目前|此刻|本帧|不可能|仍在|正处于',quote) or
            not re.search(r'下一眼|接下来|若|如果|看到|等到|看不到|一旦|(?:同时)?向前压时|可能(?:压向|继续|前压|护线|转向)',quote)):
        return False
    reason=finding['reason']
    return (bool(re.search(r'未(?:能)?(?:提供|记录|观察|发生|涉及|显示|说明|表明|证明|证实)|'
                           r'无(?:法证明|法确认|任何|记录)|缺乏|尚未|并无|未被证实|没有.{0,8}(?:记录|证据)|'
                           r'目前可见|当前可见|仍然可见|当前.{0,6}可见',reason)) and
            not re.search(r'不属于|队伍错误|阵营(?:错误|相反)|超过.{0,6}射程|方向(?:写反|相反)|单位错误|误写|误称|身份错误|已死亡',reason))



def observable_team_trigger(witness, field, finding, control):
    """Check an observable joint-action trigger separately from the present facts around it."""
    if not witness.get('future_action_scope') or (control or {}).get('check_before_moving'):
        return False
    if not (trigger_field(field) or field in ('$.immediate_action','$.recommendation.why') or
            field.endswith(('.action','.role','.required_action')) or re.search(r'\.gains\[\d+\]$',field)):
        return False
    quote=finding.get('quote','').strip(' 。；;！？')
    # A verifiable fact anywhere in this clause (numbers, cooldown, team ownership,
    # actual cast, secured outcome) must keep its own proof.
    if re.search(r'\d|已|此刻|目前|当前|肯定|一定|保证|必杀|必定|无论|无法|不可能|'
                 r'射程|冷却|就绪|伤害|死亡|复活|击杀|无视|敌方的|己方的|我方的|'
                 r'因为|说明|证明|意味着|所以|[。；;！？]',quote):
        return False
    parts=re.fullmatch(r'(?:只在|仅在|只有(?:在)?|仅当|只当|等(?:到)?(?:看到|确认)?|'
                       r'(?:如果|若|当)(?:看到|确认)?)(.{2,110}?)(?:时|之后|以后|后|的时候)?[，, ]*'
                       r'(?:才|再)(?:考虑|决定是否|选择是否|尝试)(.{1,28})',quote)
    if not parts or not re.search(r'前压|补刀|靠近|靠过来|后撤|跟上|接近|露头|现身|'
                                  r'同一(?:个)?目标|同侧|往前走|往后走|开始(?:移动|普攻)|发出信号',parts[1]):
        return False
    if not re.fullmatch(r'(?:主动|一起|跟上|过去)?(?:施压|给压力|出手|换血|前压|跟进|靠过去|向前|支援|开打|接应|消耗|动手|压上)',parts[2]):
        return False
    reason=finding['reason']
    return (bool(re.search(r'位置|采样|可见|移动|间距|队友',finding['source_key'])) and
            bool(re.search(r'未(?:提供|涉及|说明|记录|观察|能证明)|缺少|缺乏|没有.{0,10}(?:证据|观测|记录)|无法.{0,12}(?:确认|辨明|判定|证明)',reason)) and
            not re.search(r'不属于|阵营.{0,5}错|误认|误报|相反|已死亡|无法行动|不可能|不可达|互斥|事实冲突|超出.{0,6}射程',reason))



def witnessed_player_instruction(witness, entry, finding, control):
    """Prove a narrow next-action clause using the subject, verb and its own measurement."""
    if not witness.get('future_action_scope'):
        return None
    field=entry['field']
    owner=witness.get('skill_scope',{}).get('owner')
    if not (field=='$.immediate_action' or re.fullmatch(r'\$\.options\[\d+\]\.action',field) or
            field.startswith('$.role_assignments[') and field.endswith('.role') and owner and
            entry.get('support',{}).get('actor')==owner):
        return None
    quote=finding['quote'].strip(' 。；;！？')
    hold=re.fullmatch(r'(?:你|本人)?\s*([QWER])\s*(?:先|暂时|这拍先)?(?:不交|别交|留着|不放)'
                      r'(?:[，,]\s*等(?:亲眼)?(?:看到|确认|看清)(.+?)再(?:考虑)?(?:用|交|出手))?',quote)
    if hold:
        condition=hold[2]
        if condition is None:
            return '本人的下一步可以不按这个技能键，技能是否可用以及上一拍是否按过均无需假定。'
        if (not re.search(r'\d|已经|仍然|百分之|必|伤害|冷却|射程|晕住|秒杀',condition)
                and re.search(r'前压|靠近|后撤|走进|露头',condition)
                and re.search('未|缺少|缺乏|没有|无法|建议|观察性要求',finding['reason'])
                and not re.search('阵营.{0,4}错|不可能|已死亡|无法行动|超过.{0,4}射程',finding['reason'])):
            return '原话让玩家先留技能、亲眼看到机会再决定。这个时点的旧位置没有证明机会已经发生。'
    conserved=re.fullmatch(r'([QWER](?:\s*[/、]\s*[QWER])*)\s*(?:先|暂时)(?:留着|不交)'
                           r'(?:[，,]\s*(?:先)?不追(远处的)?\s*([A-Za-z\u3400-\u9fff]+))?',quote)
    if conserved:
        if not conserved[3]:
            return '暂时保留技能是玩家的选择，无须假定这些技能都已就绪。'
        targets=[h for h in witness['heroes'].values() if _mentions(h,conserved[3])]
        if len(targets)==1 and targets[0]['side']=='enemy':
            cast_range=witness.get('spell_ranges',{}).get('W',{}).get('reach')
            gap=(targets[0].get('relative') or {}).get('gap')
            if not conserved[2] or (cast_range and gap and gap>2*cast_range):
                return '先留技能和暂时不追都是本人能选的动作。提到远处时，目标的同窗间距还超过两倍本人 W 的版本射程。'
    if (control or {}).get('check_before_moving'):
        return None
    if not re.match(r'(?:先)?(?:把(?:移动|下一段落点)改向|改点朝|重新点向|把移动改到)',quote):
        return None
    if not re.search(r'最近采样|最近位置|位置采样',quote) or re.search(r'\d|已经|已到|绕过|穿过|保证|必|河道|墙|草|塔|秒',quote):
        return None
    if not re.search(r'身后|同侧|同一侧|身边|靠近',quote):
        return None
    targets=[h for h in witness['heroes'].values() if _mentions(h,quote)]
    if len(targets)!=1 or targets[0]['side']!='ally' or not targets[0].get('relative'):
        return None
    directions=re.findall(_DIRECTION,quote)
    if not directions or any(direction!=targets[0]['relative']['direction'] for direction in directions):
        return None
    if not re.search(r'位置|方位|采样|间距|指令|方向',finding['source_key']):
        return None
    return '指令明确要求改点到该队友最近采样的一侧。队友与本人的同窗相对方位支持原句，走到哪里还要看下一拍。'


def history_clause(text, *, initial_plan=False, cited_history=False, colloquial=False):
    if cited_history:
        citation=re.search(r'上停建议是「[^「」]+」[。；;！？]?',text)
        if citation:
            return citation[0]
    if initial_plan:
        plan=re.match(r'(?:原(?:先)?计划|旧计划)(?:先|沿|向|往|朝|去|靠|接|护|留|等|停|撤|回|是|要|想|准备|打算)[^，,。；;！？]{1,70}',text.strip())
        if plan:
            return plan[0]
    exact=re.search('上一停封存的第一步是“([^”]+)”',text)
    if exact:
        return exact[0]
    for sentence in re.split(r'[。；;！？]',text):
        boundary=r'[，,](?=(?:但|而|不过)?(?:本帧|此时|现在|这次|这一停))'
        if colloquial==3:
            boundary=r'[，,](?=(?:但|而|不过)?(?:本帧|此时|现在|这次|这一停|之后本人|随后本人))'
        for clause in re.split(boundary,sentence):
            clause=clause.strip('，, ')
            if (_HISTORY.match(clause) or colloquial and re.match(r'(?:上一回|上回)(?:合)?(?:的)?(?:计划|建议|首选|要求|判断|叫你|让你)',clause)
                    or colloquial in (2,3) and re.match(r'上一?(?:停|轮|回合|次|回)(?:曾|没有|并未|未)?(?:把|将|认为|判断|看到|看见|观测到)',clause)):
                return clause
    return None


_DIRECTION = r'东北|东南|西北|西南|东|西|北|南'
_OWN_GOAL = re.compile(r'(?:总)?终点(?:在|位于)(?:本人|你)(?:的)?('+_DIRECTION+r')(?:方向|侧|方)?'
                       r'[、，,\s]*(?:约|再|约再|直线|间距|距离|还有|\s)*(\d+(?:\.\d+)?)\s*码')


def action_alignment_fix(witness,answer):
    """Compare the player's first instruction, the chosen action and the actual command endpoints."""
    route=witness.get('route') or {}
    if 'own_start_to_goal' not in route:
        return {}
    text=answer.get('immediate_action','')
    selected=(answer.get('recommendation') or {}).get('preferred_option_id')
    option=next((o.get('action','') for o in answer.get('options',[]) if o.get('id')==selected),'')
    redirect=r'(?:改(?:为|向|朝|点)|重新(?:点向|朝|往)|把移动改向)[^。；;]{0,36}?('+_DIRECTION+')'
    choice=re.search(redirect,option)
    keeps=re.search(r'(?:移动方向|走向)(?:仍|为|是|仍为|仍是)*向?('+_DIRECTION+r')(?:方向)?[，,、]\s*(?:未调整|不改向|保持不变)',text)
    if (choice and keeps and choice[1]!=keeps[1] and keeps[1]==route['goal']
            and not re.search(redirect,text)
            and not re.search(r'(?:现在|下一步|接下来|先|再)[^。；;]{0,22}'+choice[1],text[keeps.end():])
            and not re.search(r'上一停|刚才|暂停前.{0,12}$',text[max(0,keeps.start()-10):keeps.start()])):
        return {'$.immediate_action':dict(value=option,reason='第一步要求保持旧方向，与本卡已选的改向行动矛盾。使用主讲已写下的首选行动。')}
    wrong=[m for m in _OWN_GOAL.finditer(text) if m[1]==route['goal'] and abs(float(m[2])-route['own_start_to_goal'])>1]
    if wrong:
        for m in reversed(wrong):
            text=text[:m.start(2)]+f"{route['own_start_to_goal']:g}"+text[m.end(2):]
        return {'$.immediate_action':dict(value=text,reason='本人移动指令的起终点距离须用这两个位置复算。与其他英雄的预计间距是另一项测量。')}
    return {}


def feasible_redirect(witness, text, finding, control):
    """An earlier order cannot refute an explicitly redirected click toward an observed target."""
    if not finding or not witness.get('route') or (control or {}).get('check_before_moving'):
        return False
    quote=finding['quote']
    if not re.search(r'改(?:成|点|向|为|朝)|重新(?:点|朝)|换方向|停步.{0,12}(?:朝|往)',quote):
        return False
    measured='own_start_to_goal' in witness['route']
    source_types=r'移动|指令|位移|方向|实际观察'+(r'|相对位置|位置采样|间距' if measured else '')
    if not re.search(source_types,str(finding['source_key'])):
        return False
    reason=finding['reason']
    objections=r'指令|净位移|当前移动|正在移动|原方向'+(r'|未.{0,7}执行|建议|未.{0,6}到达|不越过' if measured else '')
    if not re.search(objections,reason):
        return False
    target=next((h for h in witness['heroes'].values() if h['relative'] and _mentions(h,quote)),None)
    if not target:
        return False
    proposed=re.split(r'改(?:成|点|向|为|朝)|重新(?:点|朝)|换方向|停步',quote,maxsplit=1)[-1]
    directions=re.findall('东北|东南|西北|西南|东|西|北|南',proposed)
    numeric_scope=quote
    route=witness['route']
    if 'own_start_to_goal' in route:
        numeric_scope=_OWN_GOAL.sub(lambda m:'' if m[1]==route['goal'] and
                                    abs(float(m[2])-route['own_start_to_goal'])<=1 else m[0],quote)
    return bool(directions and all(d==target['relative']['direction'] for d in directions) and
                not re.search(r'\d|已到|已经到|必能|穿过|越墙',numeric_scope))


def supported_rendezvous(witness,field,finding,control):
    """A fresh teammate position supports choosing that destination; it does not prove arrival."""
    if ('own_start_to_goal' not in (witness.get('route') or {}) or not finding or
            (control or {}).get('check_before_moving') or
            not (field=='$.immediate_action' or field.endswith(('.role','.action','.required_action')))):
        return False
    quote=finding['quote']
    if (not re.search(r'把(?:下一段|接下来|自己|新的|当前)?(?:的)?(?:落点|移动|路线|指令)(?:改到|改向|调到|点到)',quote)
            or not re.search(r'并排|同一侧|同侧|身后',quote)
            or re.search(r'已经|未执行|已到|保证|确保到达|一定|必能|越墙|闪现|伤害|射程|秒|技能|就绪',quote)):
        return False
    targets=[h for h in witness['heroes'].values() if h.get('relative') and _mentions(h,quote)]
    if len(targets)!=1 or targets[0]['side']!='ally':
        return False
    relative=targets[0]['relative']
    directions=re.findall(_DIRECTION,quote)
    if any(d!=relative['direction'] for d in directions):
        return False
    numbers=[float(n) for n in re.findall(r'\d+(?:\.\d+)?',quote)]
    if any(abs(n-relative['gap'])>1 for n in numbers):
        return False
    reason=finding['reason']
    return (bool(re.search('并排|同一侧|同侧|执行|到达|会合',reason)) and
            bool(re.search('位置|采样|几何|间距|相对|走到|执行|到达',str(finding['source_key'])+reason)) and
            not re.search('阵营.{0,3}错|不可操作|已死亡|额外伤害|超过.{0,5}射程|身位.{0,8}(?:没有依据|没有换算)',reason))


def constant_spell_ranges(bundle):
    """Read only champion-owned, same-build ranges which do not depend on an unknown rank."""
    from math import isfinite
    frame=bundle['frame']
    ref=bundle.get('reference_library',{}).get(frame.get('task',{}).get('ability_damage_reference'),{})
    build=frame['decision'].get('build')
    player=next((h['champion'] for h in frame.get('lineup',[]) if h['entity_id']==frame['decision']['player_entity_id']),None)
    if not build or ref.get('build')!=build or not player:
        return {}
    ranges={}
    for slot,row in ref.get('champions',{}).get(player,{}).items():
        values=row.get('range_by_rank') or []
        source=row.get('source') or {}
        if (slot in ('Q','W','E','R') and row.get('build')==build and row.get('champion')==player
                and row.get('slot')==slot and len(values)==row.get('max_rank') and values
                and all(type(x) in (int,float) and isfinite(x) and x==values[0] and x>0 for x in values)
                and re.fullmatch(r'[0-9a-f]{64}',str(source.get('spell_sha256','')))):
            ranges[slot]=dict(reach=values[0],build=build,champion=player,source_sha256=source['spell_sha256'])
    return ranges


def waiting_for_cast_range(witness,field,part):
    """A conditional instruction to hold a spell until a named opponent enters its verified range."""
    if not (field=='$.immediate_action' or field.endswith(('.role','.action','.required_action','.switch_if'))):
        return False
    quote=part['quote']
    slot=re.search(r'([QWER])\s*(?:先)?(?:不交|留着|保留)',quote)
    if (not slot or not re.search('等|待|只有|如果|一旦',quote)
            or not re.search(r'(?:走进|进入|踏入|靠进|进到)[^。；;]{0,26}(?:范围|射程)',quote)
            or not re.search(r'(?:再|才)(?:考虑|决定|选择|交|出手)',quote)
            or re.search(r'现在就|当前已|目前|已经|必杀|必中|肯定|保证|就能击杀|没有闪现|冷却.{0,3}秒',quote)):
        return False
    bounds=witness.get('spell_ranges',{}).get(slot[1])
    if not bounds or not any(h['side']=='enemy' and _mentions(h,quote) for h in witness['heroes'].values()):
        return False
    if any(float(n)!=bounds['reach'] for n in re.findall(r'\d+(?:\.\d+)?',quote)):
        return False
    return not re.search(r'阵营.{0,3}错|技能属于其他|真实射程.{0,4}不同|施法类型不符',part['reason'])


def observations(witness, text, actor=None):
    """Only cited people and the current order appear in a single-field adjudication."""
    rows = {}
    if re.search('技能|就绪|冷却|可用',text):
        for entity,slots in witness.get('unknown_skill_slots',{}).items():
            h=witness['heroes'][entity]
            if slots and (entity==actor or _mentions(h,text)):
                rows[h['chinese']+'的技能就绪观测']='在截至暂停的本人阵营记录中，以下槽位没有动态就绪证据：'+'、'.join(slots)+'。'
    for slot,spell in witness.get('spell_ranges',{}).items():
        if re.search(r'(?<![A-Za-z])'+slot+r'(?![A-Za-z])',text):
            rows[f"本人{slot}的版本射程"]=(f"{spell['build']} 客户端记录，各技能等级均为{spell['reach']:g}码。"
                                      '施法还要看本人是否已学、技能是否就绪及目标当时是否可选。')
    for key,h in witness['heroes'].items():
        if key!=actor and not _mentions(h,text):
            continue
        label = f"{h['chinese']}({h['name']})"
        if 'allied_wave_positions' in witness:
            aliases='、'.join(sorted(champion_aliases(h['name'])))
            rows[label+'英雄身份']=f'{aliases}都是这个英雄的名称。'
        side = '己方' if h['side']=='ally' else '敌方'
        rows[label+'阵营'] = side
        if h['name']=='MasterYi' and _mentions(h,text):
            rows[label+'名称'] = '无极剑圣，英雄名易，英文名 Master Yi。'
        vis = h['visibility']
        current_state=witness.get('observer_states',{}).get(key)
        named_visibility=witness.get('option_outcomes',0)>=6
        if vis:
            state='可见' if vis['visible'] else '不可见'
            if not named_visibility:
                rows[label+'可见状态']=f"{state}，记录时刻 {vis['at']:.2f} 秒。"
            elif not current_state or re.search('上次|上停|最后|先前|此前|变化|转为|消失|露头',text):
                field='过去的单次视野记录' if current_state else '可见状态'
                rows[label+field]=f"{vis['at']:.2f}秒的本队视野记录中，{side}{label}{state}。"
        pos = h['last_position']
        if pos:
            rows[label+'位置采样'] = f"{pos['at']:.2f} 秒的采样，距暂停 {pos['age']:.2f} 秒。"
        if current_state:
            state='可见' if current_state['visible'] else '不可见'
            rows[label+'暂停时本队视野查询']=(
                f"{current_state['at']:.2f}秒暂停时，本队查询的对象是{side}{label}，{state}。玩家当时的镜头位置另需观察。"
                if named_visibility else f"在{current_state['at']:.2f}秒暂停时，本队查询为{state}。视野状态与最近一次采样的时刻是两个信息。")
        if 'observer_states' in witness and pos:
            rows[label+'位置样点和主人']=(f"{pos['at']:.2f}秒，{h['chinese']}的位置是({pos['xz'][0]:g}, {pos['xz'][1]:g})，"
                                      f"距暂停{pos['age']:.2f}秒。这里只记录{h['chinese']}的位置。")
        pairs=witness.get('sample_pairs',{})
        for key_name,label_time in (('current','本停'),('prior','上停')):
            record=pairs.get(key_name,{}).get(key)
            if (record and (key_name=='current' or 'observer_states' not in witness or
                            re.search('上[一停次轮]|前一|上个|原计划|旧计划',text))):
                from .position_observations import dated_pair
                rows[label+label_time+'两点比较']=dated_pair(h['chinese'],record)+'。两次取样只证明这些位置。'
        rel = h['relative']
        if rel:
            rows[label+'相对位置'] = f"同时窗采样时在本人{rel['direction']}，间距 {rel['gap']} 码。"
            projected = rel.get('command_gap_if_target_stays')
            if projected:
                rows[label+'条件推算'] = (f"只在本人走完原移动指令且{h['chinese']}留在采样点时，"
                                     f"终点间距 {projected['endpoint_gap']} 码，变化 {projected['delta']:+g} 码。")
        elif pos and not (witness.get('option_outcomes') and (key==pairs.get('owner') or
                pairs.get('current',{}).get(key,{}).get('fresh'))):
            rows[label+'相对位置'] = '缺少一秒内本人和该英雄同时采样的位置，当前相对方位、远近排序需画面确认。'
    if 'allied_wave_positions' in witness and re.search('兵|线',text):
        lanes={'上路':'top','中路':'mid','下路':'bot'}
        for name,lane in lanes.items():
            point=witness['allied_wave_positions'].get(lane)
            if point and (name in text or not any(n in text for n in lanes)):
                rows[name+'己方小兵']=f"距本人最近的本队小兵样点在{point['unit_at']:.2f}秒，位置{tuple(point['xz'])}，与{point['player_at']:.2f}秒本人的样点相距{point['gap']:g}码。这是可以走近或停下观察的目标。"
    mentioned=[h for key,h in witness['heroes'].items() if _mentions(h,text)
               or ('observer_states' in witness and key==actor)]
    for a,b in combinations(mentioned,2):
        pa,pb=a['last_position'],b['last_position']
        if not pa or not pb or pa['age']>1 or pb['age']>1:
            continue
        if any(h['side']=='enemy' and not (h['visibility'] and h['visibility']['visible']) for h in (a,b)):
            continue
        gap=bearing(pa['xz'],pb['xz'])['gap']
        rows[a['chinese']+'与'+b['chinese']+'间距']=(
            f"两人位置采样分别在{pa['at']:.2f}秒与{pb['at']:.2f}秒，相距{gap}码。是否在交战或愿意接应须另证。")
    if witness.get('sampled_orders') and re.search('命令|指令|改向|改为向|改点|点向',text):
        for which,order in witness['sampled_orders'].items():
            rows[which+'最近的本人实际移动命令']=(f"{order['at']:.2f}秒本人发出的移动命令，首段朝{order['first']}，"
                                         f"终点在起点的{order['goal']}方。只能据此比较指令，实际位移另取位置样点。")
            if order['first']=='重合':
                rows[which+'最近的本人实际移动命令']=f"{order['at']:.2f}秒本人的指令路径各点重合，没有行进方向。是否停步或按过停止键仍需其他观察。"
    if witness['route'] and (re.search('指令|方向|走|改向|撤退|折返|移动',text) or
                             'sampled_orders' in witness and '命令' in text):
        r=witness['route']
        rows['原指令'] = (f"暂停前 {r['age']:.2f} 秒的移动指令，首段向{r['first']}，"
                      f"总终点向{r['goal']}。新的点击可改变路线。")
        if 'own_start_to_goal' in r:
            rows['本人原指令的起终点间距']=(f"起点和终点都是本人的位置。两点相距{r['own_start_to_goal']:g}码，"
                                      '与走完后离队友或对手多远分别计算。')
    seg=witness['observed_motion']
    if seg and re.search('净位移|在走|移动|到达|走到|动过|原地',text):
        rows['实际观察'] = f"两次起点采样间的净位移 {seg['gap']} 码，方向{seg['direction']}；期间路线和当前是否响应需另证。"
    if '实际观察' in rows and witness.get('sample_pairs'):
        owner=witness['heroes'][witness['sample_pairs']['owner']]
        rows['实际观察']=owner['chinese']+'本人在两个时刻的起点对照。'+rows['实际观察']+'这项位移只属于'+owner['chinese']+'。'
    return rows


def missing_lane_roles(frame, witness, existing):
    quartet=frame['task'].get('bottom_lane_actors') or {}
    seen={row['actor_id'] for row in existing}
    prompts = dict(carry='准备离线前，看他能否在当前兵线一侧独自接线或后撤；他被压回去就重算离线代价。',
                   support='先看辅助有没有跟到能接应的位置，再决定要不要和对方换血。',
                   enemy_carry='回线时先看他下一次上前补刀的位置；己方两人能威胁同一目标，才有施压窗口。',
                   enemy_support='想靠近对方射手时，先找这名辅助能否从侧面反打。没看清他的站位和关键技能，就给自己留出退路。')
    extra=[]
    for role,actor in quartet.items():
        h=witness['heroes'].get(actor)
        if actor in seen or not h or role not in prompts:
            continue
        ids=[fid for fid,r in frame['facts'].items() if r['entity_id']==actor and r['field']=='identity'][:1]
        vis=h['visibility']
        pos=h['last_position']
        detail=''
        if vis:
            ids.append(vis['fact'])
            detail='本队最近的可见记录为'+('可见' if vis['visible'] else '不可见')+'。'
        if pos:
            ids.append(pos['fact'])
            detail+=f"最近的位置采样距暂停 {pos['age']:.1f} 秒。"
        if not ids:
            continue
        name=h['chinese']
        extra.append(dict(actor_id=actor,role=name+'：'+prompts[role],
                          fact_refs=list(dict.fromkeys(ids)),
                          assumptions=[detail+'要在画面出现这些变化才调整当前行动。']))
    return extra


def clean_player_field(witness,text):
    """Correct unambiguous roster typos and remove an editor's process note from teaching prose."""
    roster={h['name'].casefold():h['name'] for h in witness['heroes'].values()}
    mixed=r'(?<![A-Za-z])([A-Za-z]{2,})[\u3400-\u9fff]{1,2}([A-Za-z]{2,})(?![A-Za-z])'
    corrected=re.sub(mixed,lambda m:roster.get((m[1]+m[2]).casefold(),m[0]),text)
    if witness.get('authored_plans'):
        from .teaching_phase import remove_editor_comment
        corrected=remove_editor_comment(corrected)
    sentences=re.split(r'(?<=[。！？])',corrected)
    kept=[s for s in sentences if not re.fullmatch(
        r'\s*(?:此|本次|这次)(?:调整|修订|修正)(?:为|是|基于|旨在)[^。！？]*(?:保守修正|避免.{0,16}误判)[。！？]?\s*',s)]
    return ''.join(kept).strip() or corrected



def communication_evidence(frame, answer):
    from .decision_grounding import scoped_rows
    from .review_pings import PING_TYPES
    d=frame['decision']
    events=[]
    for fid,row in scoped_rows(frame):
        value=row['value']
        if (row.get('entity_id')==d['player_entity_id'] and row.get('field')=='map_ping_sent' and
                row.get('temporal_scope')=='communication_event' and value.get('known_as')=='own_sent' and
                value.get('observer_team_id')==d['observer_team_id'] and value.get('kind') in PING_TYPES):
            at=row['observed_at_seconds']
            events.append(dict(label=PING_TYPES[value['kind']],at=at,age=round(d['at_seconds']-at,2),fact=fid))
    return dict(own_pings=events,current_advice=answer.get('immediate_action'))


def matching_own_ping(witness, text):
    clock=re.search(r'(?:你|本人)\s*(?:在)?\s*(约)?\s*(\d+(?:\.\d+)?)\s*秒前(?:刚)?(?:已)?'
                    r'(?:发出过|发出了|发出|发过|发了)\s*[「“]?([^」”信号，。； ]{1,12})[」”]?信号',text)
    if not clock:
        return None
    return next((p for p in witness.get('communication_evidence',{}).get('own_pings',[])
                 if p['label']==clock[3] and abs(float(clock[2])-p['age'])<=0.06),None)


def communication_fix(witness,text):
    """A sent ping has observable provenance. A teammate's response is another observation."""
    matched=matching_own_ping(witness,text)
    if not matched:
        return text
    generic=r'但(?:接收[、，])?响应(?:与|和)[执到][行场]状态均未被记录，无法确认该计划是否已实际执行'
    text=re.sub(generic,'这条信号只记录你发出的提示，队友有没有跟要看下一拍',text)
    text=re.sub(r'但未提供当前计划变更的具体时间点或执行状态，无法确认该计划是否已实际执行',
                '这条信号只记录你发出的提示，队友有没有跟要看下一拍',text)
    return text


def verified_sent_record(witness,quote):
    if not witness.get('dated_communication'):
        return False
    return any(quote==f"{row['at']:.2f}秒，你发出「{row['label']}」信号。"
               for row in witness.get('communication_evidence',{}).get('own_pings',[]))


def qualify_sent_record(witness, text):
    """State what a matching sent packet shows without inferring the recipient's reaction."""
    rows=witness.get('communication_evidence',{}).get('own_pings',[])
    if not rows:
        return text
    pattern=re.compile(r'(?:(?:[CF]\d{2,3}|这条记录|本条信号)(?:只|仅)(?:能)?(?:说明|证明|记录))'
                       r'(?:本人|你)(?:曾|已)?发(?:出|过)(?:了|过)?[「“‘]([^」”’，。]{1,15})[」”’]'
                       r'[，,](?:但)?(?:没有|未见)(?:任何)?队友(?:回应|响应|跟进)(?:的)?(?:记录|证据)')
    def replace(match):
        sent=[row for row in rows if row['label']==match[1]]
        if not sent:
            return match[0]
        if witness.get('dated_communication'):
            latest=max(sent,key=lambda row:row['at'])
            return f"{latest['at']:.2f}秒，你发出「{latest['label']}」信号。看队友下一步有没有跟过来"
        return '这条记录来自你发出的「'+match[1]+'」。看队友下一步有没有跟过来'
    return pattern.sub(replace,text)


def mechanical_edits(witness, lines):
    """Return only reproducible corrections, each attached to an unchanged complete field."""
    result = {}
    for entry in lines.values():
        path, original = entry['field'], entry['text']
        value, reasons = original, []
        if witness.get('lane_matchup'):
            from .teaching_phase import ground_matchup_label
            value=ground_matchup_label(witness,path,value)
            if value!=original:
                reasons.append('核对本局下路四名英雄的分工，用对线名单交代计划，现场人数由单独的位置观测确认。')
        if witness.get('scope_revision')==2:
            value=clean_player_field(witness,value)
            if value!=original:
                reasons.append('根据本人对局名单核对英雄名称，课堂只保留给玩家的讲解。')
        if witness.get('option_outcomes',0)>=5:
            from .position_observations import correct_reported_order
            corrected=correct_reported_order(witness['sampled_orders'],value)
            if corrected!=value:
                value=corrected
                reasons.append('本人最后一条实际移动指令的方向可以从带时刻的路径重算。')
        if 'observer_states' in witness:
            from .position_observations import dated_player_displacement, ground_direction_to_visible_target
            located=ground_direction_to_visible_target(witness,dated_player_displacement(witness,value))
            if located!=value:
                value=located
                reasons.append('直奔某人的方向须与两人同窗采样相符。相隔两停的起点只说明这一段的净位移。')
            plain=qualify_sent_record(witness,value)
            if plain!=value:
                value=plain
                reasons.append('这条发送记录证明本人打过该信号。把队友有没有响应留给下一眼观察。')
        if witness.get('sample_pairs'):
            from .position_observations import dated_comparison
            dated=dated_comparison(witness,value)
            if dated!=value:
                value=dated
                reasons.append('把上停、本停的两人位置按各自采样时刻对照。当前间距与能否接应还要看画面。')
        if witness.get('bounded_observations'):
            from .observable_claims import sight_condition
            sight=sight_condition(witness,path,value)
            if sight and sight!=value:
                value=sight
                reasons.append('对手消失不等于路线已空。请玩家看到对手在别处，才确认这个行动前提。')
        actor = (entry.get('support') or {}).get('actor')
        if actor in witness['heroes'] and _VIS_UNKNOWN.search(value):
            h = witness['heroes'][actor]
            vis = h['visibility']
            if vis:
                value = _VIS_UNKNOWN.sub("本队的可见状态有记录，最近记录为"+('可见' if vis['visible'] else '不可见'), value)
                reasons.append(f"{h['chinese']}的可见性记录 {vis['fact']} 有明确布尔值。")
        if (re.search(r'\.switch_conditions\[\d+\]$|\.switch_if$|\.abort_signals\[\d+\]$',path) and
                re.search(r'(?:已交出?|没打出|交空|没命中|已经进场)[^。；;]*[，,]就',value) and
                not re.search(r'如果|假如|一旦|若|等到|看到|假设|确认',value.split('，')[0])):
            value='如果接下来'+value
            reasons.append('这是下一步的触发条件，明确说出要等它出现才能改选。')
        # The projection is made separately against every sampled position. Do not alter an
        # unconstrained tactical suggestion, or count a name from a different sentence.
        for sentence in re.split('(?<=[。！？])', value):
            if '终点' not in sentence or '码' not in sentence:
                continue
            projection = re.search(r'(?:若|假如|假设|如果)[^。；;]{0,40}终点(?:且|并且|而)([^，,；;。]{1,38}?)'+_IN_PLACE, sentence)
            if not projection:
                continue
            targets = [h for h in witness['heroes'].values() if h['relative'] and
                       h['relative'].get('command_gap_if_target_stays') and _mentions(h, sentence[projection.end():])]
            if len(targets)>1 and not all(_mentions(h, projection[1]) for h in targets):
                names='、'.join(h['chinese'] for h in targets)
                corrected=sentence[:projection.start(1)]+names+'各自留在采样点'+sentence[projection.end():]
                value=value.replace(sentence,corrected,1)
                reasons.append('每个终点间距分别假设该英雄留在自己的采样位置。')
        clause=history_clause(value) if path=='$.continuation.reason' else None
        prior=witness['previous_action']
        if clause and prior and '上一停封存的第一步' not in value:
            # Use the exact previous immediate action for a claimed previous first choice.
            # Preserve the new choice and its supports. Do not replace a trigger or outcome.
            if re.search(r'(?:计划|建议|首选)(?:默认|是|为|让|要求|优先|先)',clause) and len(clause)<140:
                claimed_retreat = re.search(r'(?:撤回|撤退|撤离|退守|方向撤|后撤)',clause)
                prior_retreat = re.search(r'(?:撤回|撤退|撤离|退守|后撤)',prior)
                if claimed_retreat and not prior_retreat and not prior.startswith(('若','如果','假如')):
                    rest=value.replace(clause,'上一停封存的第一步是“'+prior.rstrip('。')+'”',1)
                    value=rest
                    reasons.append('上一停第一步可逐字对照已封存的原建议；本停的判断保留。')
        route=witness['route']
        if witness.get('scope_revision')==2 and route and path=='$.continuation.reason' and prior:
            comparison=re.search(r'(?:方向)?与上(?:一|次)(?:停|帧)?计划(?:的)?(?:方向)?(?:相反|一致|相同)',value)
            targets=[h for h in witness['heroes'].values() if h['side']=='ally' and h.get('relative')
                     and _mentions(h,value) and _mentions(h,prior) and h['relative'].get('command_gap_if_target_stays')]
            if comparison and len(targets)==1 and re.search(r'回靠|靠向|(?:朝|向)[^。；，]{1,21}靠|并肩站位',prior):
                target=targets[0]
                rel=target['relative']
                assumed=rel['command_gap_if_target_stays']
                replacement=(f"若{target['chinese']}留在采样点，本人走完现有指令后，两人的间距会从"
                             f"{rel['gap']:g}码变为{assumed['endpoint_gap']:g}码")
                value=value[:comparison.start()]+replacement+value[comparison.end():]
                reasons.append('上一次观察时的绝对方向属于上一帧。当前指令是否有助于靠近该队友，用同一帧的两个间距比较。')
        if (route and route['first']!=route['goal'] and '首段' not in value and
                path=='$.follow_through.baseline_if_unchanged' and
                re.search(r'沿[^。；;]{0,22}(?:旧|长|指令)[^。；;]{0,9}向'+route['goal'],value)):
            value=value.rstrip('。')+f"。若继续原指令，首段向{route['first']}，总终点才在{route['goal']}。先看首段是否可走。"
            reasons.append('旧指令的第一个不同路径点和总终点给出了两个方向。')
        if path.startswith('$.role_assignments[') and path.endswith('.role') and actor in witness['heroes']:
            h=witness['heroes'][actor]
            recorded=h.get('dated_bearing')
            # A qualified historical bearing is legitimate even when both positions are stale.
            # Mark only an affirmative claim about a present direction, leaving the tactical advice intact.
            pattern=r'(?:本帧|当前|此刻|现在)(?:采样)?(?:在|位于)(?:本人|你)?(?:的)?(?:东北|东南|西北|西南|东|西|南|北)(?:侧|边|方)?(?:可见)?'
            match = re.search(pattern,value)
            if (match and not h['relative'] and recorded and
                    not re.search(r'若|如果|看到|一旦|假如|能否|是否',value[:match.start()])):
                dated=(f"按本人 {recorded['own_at']:.1f} 秒和{h['chinese']} {recorded['peer_at']:.1f} 秒的两个位置样点，"
                       f"当时对照在本人{recorded['direction']}侧；现在的方位要再看画面")
                value=value[:match.start()]+dated+value[match.end():]
                value=re.sub('，是最近的可见队友候选','，确认仍是近处可接应的队友才靠',value)
                reasons.append('两人的位置采样没有同时落在暂停前一秒；只能给出有时刻的样点方向。')
        # The previous plan is a quotation from a different time. Keep new-frame
        # qualifications out of it, even when this field also describes the present.
        prior=witness.get('previous_action')
        saved='“'+prior.rstrip('。')+'”' if prior else None
        if saved and saved in value:
            value=value.replace(saved,'⟦上停封存引用⟧')
        for h in witness['heroes'].values():
            dated=h.get('dated_bearing')
            if h['relative'] or not dated or not _mentions(h,value):
                continue
            aliases='(?:'+'|'.join(re.escape(n) for n in sorted(
                champion_aliases(h['name']),key=len,reverse=True))+')'
            rank=aliases+r'是(?:最近|较近)(?:的)?(?:可见)?队友(?:之一|候选)?'
            if re.search(rank,value):
                value=re.sub(rank,h['chinese']+'有本队位置采样，能否就近接应先看双方当前位置',value)
                reasons.append('可见记录不能给出本人与队友现在的远近排名。')
            where=re.compile(aliases+r'(?:本帧|目前|此时|现在)在(?:本人|你)?(?:的)?(?:东北|东南|西北|西南|东|西|南|北)(?:侧)?可见')
            if where.search(value):
                rhs=f"{h['chinese']}最近位置与本人的位置样点相比较在{dated['direction']}侧；先看对方现在是否还在这侧"
                value=where.sub(rhs,value)
                reasons.append('当前可见和最近一次位置是两条不同的记录。')
            joint=re.compile(r'(?:朝|向)('+aliases+r')(?:和|与)(?:本方|己方)?(基地|防御塔)一侧(?:的)?(?:撤退|后撤)(?:节奏|走法|方向)?')
            if joint.search(value):
                value=joint.sub(lambda m:'向'+m[2]+'撤退的时机；先看'+m[1]+'现在的位置，再决定能否顺路和她会合',value)
                reasons.append('队友距暂停的旧位置不足以把她与基地合成一个当前方向。')
        if '⟦上停封存引用⟧' in value or path in ('$.continuation.reason','$.recommendation.why'):
            # A visible champion can have an older position. A shared direction for
            # multiple opponents needs current coordinates for every one of them.
            group=re.compile(r'(东北|东南|西北|西南|东|西|南|北)侧([\w、]{1,26}?)(?:仍)?可见')
            def qualify_group(m):
                members=[h for h in witness['heroes'].values() if _mentions(h,m[2])]
                if not members or any(h['side']!='enemy' or not h.get('dated_bearing') for h in members):
                    return m[0]
                if all(h['relative'] for h in members):
                    return m[0]
                names='、'.join(h['chinese'] for h in members)
                bearings={h['dated_bearing']['direction'] for h in members}
                if len(bearings)==1:
                    return f"按最近位置样点对照，{names}在{next(iter(bearings))}侧，当前方位还要看画面"
                return '、'.join(h['chinese']+'的旧样点在'+h['dated_bearing']['direction']+'侧' for h in members)+'，当前方位还要看画面'
            grouped=group.sub(qualify_group,value)
            if grouped!=value:
                value=grouped
                reasons.append('多人可见不能代替他们与本人在同一时窗内的位置采样。')
        if 'communication_evidence' in witness and path.startswith('$.team_coordination.'):
            qualified=communication_fix(witness,value)
            if qualified!=value:
                value=qualified
                reasons.append('本人信号包的类型和时刻可以核实。把来源范围限定在这条发送记录，队友的响应另外观察。')
        skills=witness.get('skill_scope')
        if skills and (actor in (None,skills['owner'])) and (path in ('$.immediate_action','$.recommendation.why')
                or path.startswith('$.options[') or path.startswith('$.role_assignments[') and path.endswith('.role')):
            from .skill_availability import qualify_own_spell, unsupported_own_spell
            match=unsupported_own_spell(skills,value)
            if match:
                value=qualify_own_spell(value,match)
                reasons.append('暂停时没有本人该技能的施放与就绪观测。保留原来的机会和收益，先在技能栏确认可用。')
        if witness.get('readiness') is None and re.search(r'保持\s*([QWER])\s*不交',value) and re.search('还有一次|必能|保证能',value):
            slot=re.search(r'保持\s*([QWER])\s*不交',value)[1]
            if not re.search(r'若|如果|就绪|已好|冷却结束|先看技能栏',value):
                value=f"如果技能栏确认{slot}已学且就绪，"+value
                reasons.append('本停没有该技能的就绪记录，保留技能的收益需要就绪前提。')
        route=witness['route']
        if route and route['first']!=route['goal'] and '首段' not in value:
            if re.search(r'沿(?:着)?(?:原|旧)?指令方向(?:撤|走)(?:能|就会)(?:离开|避开|拉开)',value):
                movement=r'沿(?:着)?(?:原|旧)?指令方向(?:撤|走)(?:能|就会)(?:离开|避开|拉开)[^，。；;！？]*'
                value=re.sub(movement,f"原路线首段向{route['first']}，总终点向{route['goal']}。"
                             '先看到首段确实让你与敌人拉开，才把这一步当成撤退收益',value,count=1)
                reasons.append('移动指令的总终点不能证明首段已经远离敌人。')
        if saved and '⟦上停封存引用⟧' in value:
            value=value.replace('⟦上停封存引用⟧',saved)
        if 'observer_states' in witness and re.search(r'(?<![A-Za-z0-9_])C\d{2,3}(?![A-Za-z0-9_])',value):
            value=re.sub(r'(?<![A-Za-z0-9_])C\d{2,3}(?:[、与和]C\d{2,3})*(?![A-Za-z0-9_])','这次变化',value)
            reasons.append('变化编号留在引用栏，课堂用玩家能读懂的描述。')
        if _PLACEHOLDER.search(value):
            value=re.sub(r'(?:沿|顺着)F\d{2,3}(?=(?:东|西|南|北))','沿原指令向',value)
            value=re.sub(r'F\d{2,3}(?:与|和|、)F\d{2,3}','这两条采样',value)
            value=re.sub(r'F\d{2,3}(?:\s*/\s*F\d{2,3})+(?=显示|表明|说明)','两条记录',value)
            value=re.sub(r'F\d{2,3}(?:的|中的)(?=[A-Za-z\u3400-\u9fff])','采样中的',value)
            value=_PLACEHOLDER.sub('这条记录',value)
            reasons.append('把内部证据编号留在引用栏，原句使用玩家能读懂的采样描述。')
        if value!=original:
            result[path]=dict(value=value, reason=''.join(dict.fromkeys(reasons)))
    return result
