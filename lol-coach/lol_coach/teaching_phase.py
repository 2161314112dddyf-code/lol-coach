"""Temporal meaning of decision fields passed from the agent to its local reviewer."""
import re


def action_language_issue(text):
    """A plan must retain its consequence and cannot establish whether a cast happened."""
    if not isinstance(text,str):
        return None
    for sentence in re.split(r'[。；;！？\n]',text):
        if re.search(r'(?:^|[，,])\s*(?:(?:当前|本次|本人|你的)\s*)?技能(?:并)?(?:没有|未)(?:触发|施放|释放|使用)(?=[，,]|$)',sentence):
            return '留技能是建议。要断言没有实际施放，须交代可核对的技能、时段和记录。'
        if (re.search(r'(?:若|如果|一旦|要是|下一眼)[^。；;！？]{2,120}[，,]',sentence)
                and re.search(r'[，,]\s*(?:该|这一|这个)条件(?:尚|仍)?(?:未被证实|未获证实|无法确认|尚待确认)[，,、\s]*(?:仍|还)?(?:需|待)(?:要)?(?:画面|现场)?确认\s*$',sentence)):
            return '请保留玩家看到这个信号后该做什么。单说要确认，无法接着执行。'
    return None


def action_language_findings(lines):
    result={}
    for entry in lines.values():
        field=entry['field']
        if (field=='$.immediate_action' or field.endswith(('.action','.role','.required_action','.switch_if'))
                or '.switch_conditions[' in field):
            issue=action_language_issue(entry['text'])
            if issue:
                result[field]=issue
    return result


_SWITCH_OPTION=re.compile(r'(?:若|如果|一旦|要是)\s*(.{2,95}?)[，,]\s*(?:就|则|再)?'
                          r'(?:改走|改选|切换到|换到|切到|换成)\s*([a-z]+(?:_[a-z]+)+)\s*[。；;！？]?$')


def observable_option_switch(witness, quote):
    """Prove a named alternative and its observable triggers, without claiming they occurred."""
    from .relative_positions import champion_aliases
    match=_SWITCH_OPTION.fullmatch(quote.strip())
    if not match or match[2] not in witness.get('switch_options',()):
        return False
    for alternative in re.split(r'或者|或',match[1]):
        cue=re.fullmatch(r'(.+?)\s*(?:先|开始|重新)?(后撤|后退|露头|现身)',alternative.strip())
        if not cue:
            return False
        for token in re.split(r'[、和与及]',cue[1]):
            name=token.strip().casefold()
            actors=[(k,h) for k,h in witness['heroes'].items() if any(name==a.casefold() for a in champion_aliases(h['name']))]
            if len(actors)!=1:
                return False
            key,hero=actors[0]
            if cue[2] in ('露头','现身'):
                if hero['side']!='enemy' or witness.get('observer_states',{}).get(key,{}).get('visible') is not False:
                    return False
            elif hero['side']!='ally':
                return False
    return True


def lost_option_switch(original,revised):
    """Locate an authored trigger that an editor replaced with a verdict about the pause."""
    if not isinstance(original,str) or not isinstance(revised,str) or original==revised:
        return False
    for clause in re.split(r'[。；;！？]',original):
        switch=_SWITCH_OPTION.fullmatch(clause.strip())
        if not switch:
            continue
        if (not any((m:=_SWITCH_OPTION.fullmatch(s.strip())) and m[2]==switch[2] for s in re.split(r'[。；;！？]',revised))
                and re.search(r'(?:不|未|没有)触发|条件.{0,3}未被证实|无(?:任何)?(?:英雄|人).{0,45}(?:轨迹|迹象)',revised)):
            return True
    return False


def player_switch_action(text,options):
    """Read out the teacher's actual alternative when the player is told to switch to it."""
    if not isinstance(text,str):
        return text
    actions={row.get('id'):row.get('action') for row in options}
    def expand(match):
        action=actions.get(match[1])
        if not isinstance(action,str) or action==text:
            return match[0]
        first=re.split(r'[。；;！？]',action.strip(),maxsplit=1)[0].strip()
        if not first or re.search(r'[a-z]+_[a-z]+',first):
            return match[0]
        return '换个走法，'+first
    return re.sub(r'(?:改走|改选|切换到|换到|切到)\s*([a-z]+(?:_[a-z]+)+)(?![a-z_])',expand,text)


def teaching_phase(field):
    if field.startswith('$.continuation.'):
        return 'continuation'
    if field.endswith(('.expected_state','.baseline_if_unchanged')) or re.search(r'\.(?:gains|costs|enemy_responses)\[\d+\]$',field):
        return 'projection'
    if (field.endswith(('.check_when','.switch_if','.response_cue','.return_by','.if_open','.if_denied')) or
            re.search(r'\.(?:assumptions|preconditions|switch_conditions|abort_signals)\[\d+\]$',field)):
        return 'trigger'
    if field=='$.immediate_action' or field.endswith(('.role','.action','.required_action')):
        return 'instruction'
    return None


DESCRIPTIONS = {
    'projection': '这是执行所述走法之后的预期、代价或维持原状的推演。问这项变化在给定前提下是否说得通。暂停时不必已经出现它。对手未来的动作仍需条件，收益不应写成保证。单查一句时沿用所属字段的时态。',
    'trigger': '这是玩家下一眼要核实的条件。检查玩家能否观察到它、是否违反已知规则，不要求当前就已经发生。句中另外断言的现状仍须证据。',
    'instruction': '这是现在给玩家的下一步建议或给角色的任务。分开检查当前事实、待看的机会和将要做的动作。建议留技能并不声称已经释放、尚未释放或已经学会。',
    'continuation': '回顾上停时对照当时已封存的建议。与本帧行动分开。不能把过去的建议理解为本人后来已照做。'
}


def review_context(field, *, team_plan=False, option_outcomes=False):
    phase=teaching_phase(field)
    if option_outcomes and re.fullmatch(r'\$\.options\[\d+\]\.end_state',field):
        phase='projection'
    if team_plan and field in ('$.team_coordination.fallback','$.team_coordination.intended_action'):
        phase='trigger' if field.endswith('.fallback') else 'instruction'
    return dict(phase=phase,meaning=DESCRIPTIONS[phase]) if phase else None


def authored_plans(frame,answer):
    previous=(frame.get('task',{}).get('previous_plan') or {}).get('decision_card') or {}
    choice=(answer.get('recommendation') or {}).get('preferred_option_id')
    option=next((o for o in answer.get('options',[]) if o.get('id')==choice),{})
    return {'上停建议':previous.get('immediate_action') or '','本停建议':answer.get('immediate_action') or '',
            '本停首选':option.get('action') or ''}


def previous_assessment(frame):
    """Read the previous coach's reason and the team's as-of observations from the sealed predecessor."""
    from .relative_positions import localize_champions
    previous=frame.get('task',{}).get('previous_plan') or {}
    clock=previous.get('previous_at_seconds')
    frame_id=previous.get('previous_frame_id')
    if not frame_id or type(clock) not in (int,float) or not 0<=clock<frame['decision']['at_seconds']:
        return {}
    card=previous.get('decision_card') or {}
    result={'上停比赛时刻':clock}
    for label,value in (('上停封存第一步',card.get('immediate_action')),
                        ('上停主讲选择的理由',(card.get('recommendation') or {}).get('why'))):
        if value:
            result[label]=value
    roster={h['entity_id']:h['champion'] for h in frame.get('lineup',[])}
    for actor,row in previous_team_visibility(frame).items():
        name=roster[actor]
        result['上停本队视野中的'+name]=f"{clock:.2f}秒暂停时，{localize_champions(name)}（{name}）对本队{'可见' if row['visible'] else '不可见'}。对应观察时刻为{row['seen']:.2f}秒。"
    return result


def previous_team_visibility(frame):
    previous=frame.get('task',{}).get('previous_plan') or {}
    clock=previous.get('previous_at_seconds')
    frame_id=previous.get('previous_frame_id')
    if not frame_id or type(clock) not in (int,float) or not 0<=clock<frame['decision']['at_seconds']:
        return {}
    roster={h['entity_id']:h['champion'] for h in frame.get('lineup',[])}
    observations={}
    for row in previous.get('historical_facts',{}).values():
        actor=(row.get('entity_id') or '').removeprefix('entity:')
        value=row.get('value')
        t=row.get('observed_at_seconds')
        if (actor not in roster or row.get('field')!='observer_visibility' or row.get('previous_frame_id')!=frame_id
                or row.get('temporal_scope')!='historical_previous_frame' or not isinstance(value,dict)
                or value.get('team_id')!=frame['decision']['observer_team_id'] or type(value.get('visible')) is not bool
                or type(t) not in (int,float) or not 0<=t<=clock):
            continue
        available=row.get('available_at_seconds')
        if available is not None and (type(available) not in (int,float) or not t<=available<=clock):
            continue
        old=observations.get(actor)
        if old is None or t>old[0]:
            observations[actor]=(t,value['visible'])
        elif t==old[0] and old[1]!=value['visible']:
            observations[actor]=(t,None)
    return {actor:dict(at=clock,seen=t,visible=state) for actor,(t,state) in observations.items() if state is not None}


def plan_fragments(text):
    return [s.strip() for s in re.split(r'[。；;！？\n]',text) if s.strip()]


def cited_plan(plans, field, quote):
    if not plans or field!='$.continuation.reason':
        return False
    match=re.fullmatch(r'(上停建议|本停建议|本停首选)是「([^「」。；;！？\n]+)」[。；;！？]?',quote.strip())
    return bool(match and match[2] in plan_fragments(plans.get(match[1],'')))


def ground_plan_intent(witness,field,quote):
    """A paraphrase of what we recommended can be checked against the two actual decisions."""
    plans=witness.get('authored_plans')
    if (not plans or field!='$.continuation.reason' or not quote or
            not re.search(r'保留.{1,42}(?:意图|原则|思路|要求)|(?:因而|因此|所以)?改选|改为(?:继续|重新|暂时)?(?:走|向|往|朝|先|短|停|在|观察|等|撤|回|跟|按(?:当前|原)指令)|把(?:站位|落点|目标|走法|行动).{0,9}改为',quote) or
            re.search(r'已经|目前|现在仍|这时|本帧|显示|采样|相距|正在|已到|确定|肯定|一定|保证|\d|'
                      r'因为|已交|未交|就绪|冷却|血量|射程|实测|实际执行|亲眼看到|\.\w',quote)):
        return None
    if cited_plan(plans,field,quote):
        return None
    labels=['上停建议','本停建议'] if re.search('保留|上停|之前|沿用|原[“「]',quote) else ['本停建议']
    sentences=[]
    for label in labels:
        pieces=plan_fragments(plans.get(label,''))
        if not pieces:
            return None
        specific=[part for part in pieces if re.search('靠|同屏|接应|回线|支援|前压|撤|拉开|推进|挪|向|往|下一眼看',part)]
        part=next(iter(specific or pieces))
        if len(part)>160 or re.search('「|」',part):
            return None
        sentences.append(label+'是「'+part+'」。')
    return ''.join(sentences)

def asks_for_visible_check(field, quote, *, next_observation=False):
    """A request to inspect the player's screen makes no assertion about the answer."""
    if not field.startswith(('$.continuation.','$.recommendation.','$.options[','$.role_assignments[',
                             '$.open_questions[','$.team_coordination.','$.follow_through.','$.lane_plan.')):
        return False
    text=quote.strip().rstrip('。；;！？')
    if next_observation and re.fullmatch(
            r'(?:先|再)?(?:看|观察|留意|核对)(?:自己|你|队友|对手|敌人|对方|她|他)'
            r'(?:下一步|下一拍|接下来|随后)?(?:有没有|会不会|是否|能否)'
            r'(?:跟过来|跟上|响应|露头|出现|靠近|后撤|向前|压上|出手|停步|转向|支援)',text):
        return True
    topic=(r'(?:(?:下路|上路|中路|河道|野区)(?:的)?)?(?:威胁位置|对手位置|敌方位置|敌人动向|'
           r'队友位置|队友走位|双方位置|对手动向|当前方位|相对方位|远近排序|能否接应|兵线位置|兵线走向)')
    return bool(re.fullmatch(topic+r'(?:还)?(?:需|须|需要|要|得)(?:再|先)?(?:看画面|画面|屏幕|小地图)'
                                r'(?:确认|核对|观察)(?:后|再)?(?:判断|决定)?',text))


def remove_editor_comment(text):
    return re.sub(r'(?:[ \t]*[—－]{1,3})?(?:证据不足，无法支撑该判断[，。]|原句(?:结论性过强|表述不准确)[，。])'
                  r'[^。！？]*(?:[。！？]|$)','',text).strip() or text


def fallback_parts(text):
    parts=re.fullmatch(r'(.{2,140}?)[：:](.{2,90}?)[。；;！？]?',text.strip())
    return (parts[1],parts[2]) if parts else None


def observed_fallback(witness,field,text):
    """An if/then contingency based only on own controls and seeing identified champions."""
    if field!='$.team_coordination.fallback' or witness.get('teaching_integrity')!=2:
        return False
    parts=fallback_parts(text)
    if not parts:
        return False
    cue,action=parts
    if not re.fullmatch(r'(?:先|就)?(?:原地)?(?:停住|停步|等住|停下|收手|回撤)(?:保[QWER]|留[QWER])?'
                        r'(?:[，,](?:不按旧方向追|不继续前压|不再往前|不追))?',action,re.I):
        return False
    from .relative_positions import champion_aliases
    aliases={name.casefold() for hero in witness['heroes'].values() for name in champion_aliases(hero['name'])}
    see=r'(?:看不到|看不见|见不到)'
    for condition in re.split(r'[、，,]',cue):
        condition=re.sub(r'^(?:如果|一旦|若|或是|或者|或)','',condition.strip())
        if re.fullmatch(r'(?:本人|自己|你)(?:不能动|动不了|不能操作|无法移动)',condition):
            continue
        if re.match(see,condition):
            names=re.split(r'或者|或|和|与',re.sub('^'+see,'',condition))
            if names and all(name.strip().casefold() in aliases for name in names):
                continue
        sight=re.fullmatch(r'(.{1,30}?)(?:重新露头|露头|出现|靠近|后撤)',condition)
        if not sight or sight[1].strip().casefold() not in aliases:
            return False
    return True


def discarded_fallback(path,original,revised):
    if path!=['team_coordination','fallback'] or not isinstance(original,str) or not isinstance(revised,str):
        return False
    if not (fallback_parts(original) or re.search('如果|一旦|否则|看不到|等不到',original)):
        return False
    return bool(re.search(r'(?:该|这个|上述|触发)?条件(?:并不|不|未)成立|故.{0,40}不成立|无需.{0,12}(?:停|撤|退|等)'
                          r'|应按原方向继续推进',revised) and revised!=original)


def lane_matchup(frame,witness):
    roles=frame.get('task',{}).get('bottom_lane_actors') or {}
    names={}
    for role,side in (('carry','ally'),('support','ally'),('enemy_carry','enemy'),('enemy_support','enemy')):
        hero=witness['heroes'].get(roles.get(role)) or {}
        if hero.get('side')!=side or not hero.get('chinese'):
            return {}
        names[role]=hero['chinese']
    return names if len(set(roles.get(r) for r in names))==4 else {}


def ground_matchup_label(witness,path,text):
    """A matchup title is a composition. Keep the writer's actual plan verbatim after the title."""
    roles=witness.get('lane_matchup')
    if not roles or path not in ('$.objective','$.macro_round.map_goal','$.lane_plan.pressure'):
        return text
    lead=re.match(r'^(?:下路|双人路)(?:的)?(?:四人|4人|双方双人组)(?:对线|对位)(?:初期|前期|阶段)?[：:]\s*',text)
    if not lead:
        return text
    return (f"这局下路是{roles['support']}配{roles['carry']}，对面是{roles['enemy_carry']}和{roles['enemy_support']}。"
            +text[lead.end():])
