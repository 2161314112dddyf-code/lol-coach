"""One cited coaching sentence on the wire. Frame lookup and edits stay on the host."""
from copy import deepcopy
from dataclasses import dataclass
import re

from .jungle_departure import known_empty_camps
from .reasoning_frame import canonical, number
from .relative_positions import _NAMES, _opposite, localize_champions, relation_errors, scene_positions
from .decision_grounding import scoped_rows


CORRECT = '逐句复盘校正。改正原句与所给事实冲突的部分，保留原有的行动前提。说清原动作会造成什么，给玩家一个现在可以执行的动作。若旧指令会使人离目标更远，要接近就先确认目标位置再改点。给到起点、沿路最近、终点三个间距时，先写哪个英雄须停在原采样点，再按此顺序说三个距离。直接给可替换的中文，最多两句，不写编辑说明。'
TEACH = '逐句课堂追问。回答这个游戏问题。根据所列证据讲清玩家能做什么和下一眼看什么，用条件表达尚未发生的动作。'
TEXT_SCHEMA = dict(type='object', properties={'sentence':dict(type='string',minLength=1,maxLength=230)},
                   required=['sentence'], additionalProperties=False)
_END = re.compile(r'[。！？!?；;]|(?<!\d)\.(?!\d)|(?<=\d)\.(?!\d)')
_PRIVATE = re.compile(r'(?:[\r\n\t{}\[\]<>/\\:@#|]|\.rofl|\.mp4|0x[\da-f]+|\b(?:[facthr]\d+|\w+_[\w-]+|[\da-f]{12,}|\d{7,}|sk-[\w-]+)\b)', re.I)
_CAMPS = {'blue':('蓝区|蓝营|蓝[ ]*buff','蓝营地'), 'red':('红区|红营|红[ ]*buff','红营地'),
          'gromp':('蛤蟆|魔沼蛙|蛙营','魔沼蛙')}
_CAMP_FACT = r'己方(?:蓝营地|红营地|魔沼蛙)已经清空，按本版本刷新下限至少还要 \d+(?:\.\d+)? 秒'
_DIR = r'(?:东北|东南|西南|西北|东|西|南|北|重合)'
_HERO = r'(?:[\u3400-\u9fff]{1,10}|[A-Za-z]{1,20})'
_FACTS = re.compile('(?:'+_CAMP_FACT+'|暂停时最近一秒内，本人与'+_HERO+'的采样直线距离约为 [0-9]+ 码'
                    +r'|本人的(?:金币|生命值)在暂停前 [0-9]+(?:\.[0-9]+)? 秒的采样为 [0-9]+(?:\.[0-9]+)?'
                    +'|'+_HERO+r'的己方位置采样在暂停前 [0-9]+(?:\.[0-9]+)? 秒'
                    +'|本次可用观测没有记录'+_HERO+'跟进或集火的动作'
                    +'|当前本人记录未提供 [QWER] 的施放或就绪观测'
                    +'|该版本潘森 W 的资料标注施法距离为 600 码'
                    +'|本人最后一条移动指令从起点到终点的方位为'+_DIR
                    +'|本人最后一条移动指令的起点与终点重合，没有可延续的方向'
                    +'|原移动指令终点比起点离己方门牙塔中心远约 [0-9]+ 码'
                    +r'|暂停前 [0-9]+(?:\.[0-9]+)? 秒的公开播报为'+_HERO+'击杀'+_HERO
                    +'|这条公开击杀播报没有记录击杀地点'
                    +r'|暂停时距己方(?:蓝营地|红营地|魔沼蛙)的清除采样已经过去约 [0-9]+ 秒'
                    +'|'+_HERO+'在本人采样点的'+_DIR+'方'
                    +'|若'+_HERO+'停在采样点，沿原指令的起点间距约 [0-9]+ 码，沿路最近约 [0-9]+ 码，终点间距约 [0-9]+ 码'
                    +'|若'+_HERO+'停在采样点，原指令终点与其间距将(?:拉远|缩短)约 [0-9]+ 码)')
_QUESTIONS = {'camp':'这一组野现在值得去刷吗？','range':'我现在能用 W 跳到这个目标吗？','path':'沿原指令走，我离这个人的距离怎么变？',
              'position':'这个人离我多远，在我的哪个方向？','command':'继续沿原移动指令走，会去哪里？',
              'health':'我当时有多少血？','gold':'我当时有多少金币？','death':'这次播报是谁击杀了谁？',
              'age':'这条清野记录是多久之前的？'}


class UnusableReply(ValueError):
    pass


def plain_sentence(value):
    if not isinstance(value,str) or not 0 < len(value.strip()) <= 190 or _PRIVATE.search(value):
        return False
    ends = list(_END.finditer(value.strip()))
    return bool(re.search(r'[\u3400-\u9fff]', value)) and (not ends or len(ends)==1 and ends[0].end()==len(value.strip()))


def clauses(text):
    """Return exact spans, keeping punctuation in the original card for a one-span edit."""
    start = 0
    for end in _END.finditer(text):
        if text[start:end.start()].strip():
            yield start, end.start(), text[start:end.start()]
        start = end.end()
    if text[start:].strip():
        yield start,len(text),text[start:]


def usable_reply(value):
    if not isinstance(value,str) or not 0<len(value.strip())<=230 or _PRIVATE.search(value):
        return False
    parts=[s for _,_,s in clauses(value)]
    return 1<=len(parts)<=2 and all(plain_sentence(s) for s in parts)


@dataclass(frozen=True)
class Focus:
    topic: str
    facts: tuple
    refs: tuple

    def packet(self, sentence, *, question=False):
        data = dict(sentence=sentence.strip(), facts=list(self.facts))
        if question:
            data['question'] = _QUESTIONS[self.topic]
        if not allowed_packet(data, TEACH if question else CORRECT):
            raise ValueError('这句话无法限定到所选游戏事实。')
        return data

    def local_explanation(self, sentence=None):
        if self.topic=='ally_action':
            hero=self.facts[0].partition('的己方位置采样')[0]
            cue='是否转火同一目标' if re.search('集火|同一目标',sentence or '') else '是否转向你这一侧跟进'
            return f'先看{hero}{cue}，看到这个回应再配合。'
        if self.topic=='readiness':
            from .skill_availability import qualify_own_spell, unsupported_own_spell
            slot=self.facts[0].split()[1]
            match=unsupported_own_spell(dict(unknown=[slot]),sentence or '')
            if match:
                return qualify_own_spell(sentence,match).rstrip('。')+'。'
            return f'先看技能栏，确认{slot}已学且可用再考虑出手。'
        follow={'camp':'若只为刷这一组，就改查另一组能打的野怪',
                'path':'先看对方是否还在原位，再决定走完还是改点',
                'command':'能操作时先确认目的地，要换方向就重新点地',
                'position':'想找人接应，先看他这一拍有没有往你这里走',
                'death':'下一手按画面上还能行动的人来算',
                'age':'要判断现在能不能刷，先看更新的营地记录',
                'range':'先留住 W，等目标进入可施放距离再看能否出手',
                'gold':'买东西前再看当前读数','health':'准备交手前再看当前血条'}
        return '，'.join(self.facts)+'。'+follow[self.topic]+'。'


def allowed_packet(data, purpose):
    keys = {'sentence','facts'} if purpose==CORRECT else {'sentence','facts','question'}
    if not isinstance(data,dict) or set(data)!=keys or not plain_sentence(data['sentence']):
        return False
    if purpose==TEACH and data['question'] not in _QUESTIONS.values():
        return False
    facts=data['facts']
    if not (isinstance(facts,list) and 1<=len(facts)<=2 and
            all(isinstance(f,str) and _FACTS.fullmatch(f) for f in facts)):
        return False
    first=facts[0]
    if '的己方位置采样在暂停前' in first and len(facts)==2:
        name=first.partition('的己方位置采样')[0]
        return purpose==CORRECT and facts[1]==f'本次可用观测没有记录{name}跟进或集火的动作'
    if first.startswith('当前本人记录未提供') and len(facts)==1:
        return purpose==CORRECT
    if first.startswith('己方') and len(facts)==1:
        topic='camp'
    elif first.startswith('暂停时距己方') and all(f.startswith('暂停时距己方') for f in facts):
        topic='age'
    elif '的公开播报为' in first and (len(facts)==1 or facts[1]=='这条公开击杀播报没有记录击杀地点'):
        topic='death'
    elif first.startswith(('本人的金币','本人的生命值')) and len(facts)==1:
        topic='gold' if first.startswith('本人的金币') else 'health'
    elif first.startswith('若') and '沿路最近' in first and len(facts)==1:
        topic='path'
    elif first.startswith(('若','本人最后一条','原移动指令终点')) and len(facts)==1:
        topic='command'
    elif '在本人采样点的' in first and len(facts)==1:
        topic='position'
    elif first.startswith('暂停时') and len(facts)==2 and facts[1].startswith('该版本潘森 W'):
        topic='range'
    elif first.startswith('暂停时') and len(facts)==2 and facts[1].partition('在本人')[0]==first.partition('本人与')[2].partition('的采样')[0]:
        topic='position'
    else:
        return False
    return purpose==CORRECT or data['question']==_QUESTIONS[topic]


def _named(champion,text):
    return any(name.casefold() in text.casefold() for name in (champion,localize_champions(champion),*_NAMES.get(champion,())))


def _target(scene, text):
    targets = [v for v in scene['own_to_hero'] if _named(v['champion'],text)]
    return targets[0] if len(targets)==1 else None


def focus(frame, text, *, mistake=False, own_spell=True):
    """Generate a few facts for the exact named subject; no free text from the frame is forwarded."""
    if not plain_sentence(text):
        return None
    if mistake and own_spell and frame.get('lineup'):
        from .skill_availability import skill_knowledge, unsupported_own_spell
        skills=skill_knowledge(frame)
        unknown=unsupported_own_spell(skills,text)
        if unknown and skills['identity']:
            return Focus('readiness',(f"当前本人记录未提供 {unknown['slot']} 的施放或就绪观测",),tuple(skills['identity']))
    if not mistake and re.search(r'我|自己|本人',text) and re.search(r'金币|有多少钱|生命值|多少血|血量',text):
        gold=bool(re.search(r'金币|有多少钱',text))
        field,word,topic=('current_gold','金币','gold') if gold else ('health','生命值','health')
        d=frame['decision']
        samples=[]
        for fid,row in frame['facts'].items():
            seen=row.get('observed_at_seconds')
            if (row.get('field')==field and row.get('entity_id')==d['player_entity_id'] and number(row.get('value'))
                    and row.get('temporal_scope')=='observed_sample' and number(seen)
                    and number(available:=row.get('available_at_seconds',seen))
                    and 0<=seen<=available<=d['at_seconds'] and row['value']>=0):
                samples.append((seen,fid,row['value']))
        if samples:
            seen,fid,value=max(samples)
            age=round(d['at_seconds']-seen,2)
            return Focus(topic,(f'本人的{word}在暂停前 {age:g} 秒的采样为 {value:g}',),(fid,))
    if re.search(r'敌方|敌人那边|对方|对面|反野', text) is None and re.search(r'刷|攻击|打野|刷新|有野|活野|有怪|蓝区现况',text):
        team=frame['decision']['observer_team_id']
        if team in (100,200):
            choices=[]
            for camp in known_empty_camps(frame):
                label=_CAMPS.get(camp['camp'])
                if label and camp['locator'].startswith({100:'Order',200:'Chaos'}[team]) and re.search(label[0],text,re.I):
                    if mistake:
                        from .jungle_departure import empty_camp_claim_errors
                        ground=dict(perspective=dict(team=team),known_empty_camps=[camp])
                        if not empty_camp_claim_errors('$',text,ground):
                            continue
                    choices.append(Focus('camp',(f'己方{label[1]}已经清空，按本版本刷新下限至少还要 {camp["remaining_at_least"]:g} 秒',),(camp['fact_id'],)))
            if len(choices)==1:
                return choices[0]
    scene=scene_positions(frame,scoped_rows(frame),include_team=True)
    at=frame['decision']['at_seconds']
    if mistake:
        from .relative_positions import contradicted_widening
        if conflict := contradicted_widening(text,frame,scene):
            vec,nearest=conflict
            target=localize_champions(vec['champion'])
            end=vec['command_gap_if_target_stays']['endpoint_gap']
            return Focus('path',(f"若{target}停在采样点，沿原指令的起点间距约 {round(vec['gap'])} 码，沿路最近约 {round(nearest)} 码，终点间距约 {round(end)} 码",),
                         (*vec['fact_ids'],scene['command']['fact_id']))
    if mistake and '秒前' in text and re.search(r'营地|蓝.{0,3}蛤蟆',text):
        from .decision_grounding import decision_grounding
        from .base_approach import camp_clock_errors
        camps=decision_grounding(frame)['camps']
        if camp_clock_errors('$',text,camps):
            rows=[c for c in camps if c.get('state')=='cleared' and c['camp'] in _CAMPS and number(c.get('age_seconds'))]
            if 1<=len(rows)<=2:
                return Focus('age',tuple(f'暂停时距己方{_CAMPS[c["camp"]][1]}的清除采样已经过去约 {round(c["age_seconds"])} 秒' for c in rows),
                             tuple(c['fact_id'] for c in rows)) if all(
                    str(frame['facts'][c['fact_id']]['value'].get('locator','')).startswith({100:'Order',200:'Chaos'}.get(frame['decision']['observer_team_id'],'?'))
                    for c in rows) else None
    if mistake and re.search(r'击杀|阵亡|被杀|复活|给控|靠近|前压|贴近',text):
        deaths=[d for d in scene['public_deaths'] if 0<=at-d['at']<=12 and d.get('killer') and d.get('victim')]
        relevant=[d for d in deaths if _named(d['victim'],text)]
        if len(deaths)==1 and '击杀你' in text:
            own=next((h['champion'] for h in frame['lineup'] if h['entity_id']==frame['decision']['player_entity_id']),None)
            relevant=deaths if deaths[0]['victim']!=own else []
        if len(relevant)==1:
            d=relevant[0]
            place=bool(re.search(r'(?:上路|中路|下路|上半区|下半区|东段|西段).{0,16}(?:击杀|阵亡|播报)',text))
            nearby_target=bool(re.search(r'给控|向.{0,11}靠|靠近|前压|贴近',text) and not re.search(r'复活|若|如果|复生',text))
            if place or nearby_target or '击杀你' in text:
                fact=f'暂停前 {round(at-d["at"],1):g} 秒的公开播报为{localize_champions(d["killer"])}击杀{localize_champions(d["victim"])}'
                return Focus('death',(fact,'这条公开击杀播报没有记录击杀地点') if place else (fact,), (d['fact_id'],))
    v=_target(scene,text)
    if v:
        champ=localize_champions(v['champion'])
        gap=f'暂停时最近一秒内，本人与{champ}的采样直线距离约为 {round(v["gap"])} 码'
        if re.search(r'\bW\b|[Ww]到|[Ww]跳|跳到|跳大嘴',text,re.I):
            from .lane_opportunity import _MECHANICS
            from .movement_1622 import VERSION
            own=next((h['champion'] for h in frame['lineup'] if h['entity_id']==frame['decision']['player_entity_id']),None)
            if own=='Pantheon' and frame['decision']['build']==VERSION and '600' in _MECHANICS['Pantheon'][1]:
                if not mistake or (v['gap']>750 and re.search(r'现在能|现在就|直接[Ww跳]|已经.{0,5}范围',text)
                                   and not re.search(r'若|如果|等|不能|别|未|确认',text)):
                    return Focus('range',(gap,'该版本潘森 W 的资料标注施法距离为 600 码'),tuple(v['fact_ids']))
        if not mistake and re.search(r'多远|距离|方向|方位|哪边|靠近|走近',text):
            return Focus('position',(gap,f'{champ}在本人采样点的{v["direction"]}方'),tuple(v['fact_ids']))
        if mistake and v['direction']!='重合' and any('同窗采样方向' in row['message'] for row in relation_errors('$',text,frame,scene)):
            return Focus('position',(f'{champ}在本人采样点的{v["direction"]}方',),tuple(v['fact_ids']))
        delta=v.get('command_gap_if_target_stays',{}).get('delta')
        if mistake and delta is not None and delta > 50:
            from .base_approach import claims_old_step_approaches
            from .relative_positions import _spatial_name
            if claims_old_step_approaches(text, _spatial_name(v['champion'])):
                return Focus('command',(f'若{champ}停在采样点，原指令终点与其间距将拉远约 {round(delta)} 码',),
                             (*v['fact_ids'],scene['command']['fact_id']))
        if delta is not None and abs(delta)>1 and re.search(r'(?:原|当前|沿|行|最近).{0,5}(?:指令|命令)',text):
            if not mistake or (delta>0 and re.search(r'靠近|方向靠',text) or delta<0 and '拉远' in text):
                change='拉远' if delta>0 else '缩短'
                return Focus('command',(f'若{champ}停在采样点，原指令终点与其间距将{change}约 {round(abs(delta))} 码',),
                             (*v['fact_ids'],scene['command']['fact_id']))
    cmd=scene['command']
    if cmd and re.search(r'指令|命令',text):
        if mistake and re.search(r'(?:己方|我方|自家).{0,2}(?:内侧|基地|泉水)',text):
            from .base_approach import command_to_base
            base=command_to_base(frame['decision'],cmd)
            if base and base['endpoint_distance_change']>50 and re.search(r'沿|按|旧指令',text):
                return Focus('command',(f'原移动指令终点比起点离己方门牙塔中心远约 {round(base["endpoint_distance_change"])} 码',),(cmd['fact_id'],))
        direction=re.search(r'(?:指令|命令).{0,12}?(?:向|往|朝|靠)('+_DIR+')',text)
        if not mistake or direction and (cmd['gap']==0 or _opposite(direction[1],cmd)):
            fact=(f'本人最后一条移动指令从起点到终点的方位为{cmd["direction"]}' if cmd['gap'] else
                  '本人最后一条移动指令的起点与终点重合，没有可延续的方向')
            return Focus('command',(fact,),(cmd['fact_id'],))
    return None



def rejected_ally_action(frame, text):
    """A location or a ping cannot prove that a particular ally has committed to helping."""
    if not plain_sentence(text) or re.search(r'若|如果|等到|等她|等他|是否|要是|一旦|可能|假设|才|确认|看见|看到|如果', text):
        return None
    roles=[h for h in frame.get('lineup', []) if h['relation']=='ally' and
           h['entity_id']!=frame['decision']['player_entity_id'] and _named(h['champion'],text)]
    if len(roles)!=1:
        return None
    ally=roles[0]
    aliases=sorted({ally['champion'],localize_champions(ally['champion']),*_NAMES.get(ally['champion'],())},key=len,reverse=True)
    subject=r'(?:'+'|'.join(re.escape(a) for a in aliases)+')'
    if not re.search(subject+r'\s*(?:已经|正在|已|正)\s*(?:跟上|跟进|赶来支援|过来接应|配合你|跟着你|与你集火|和你集火|打同一目标)',text,re.I):
        return None
    rows=dict(scoped_rows(frame))
    from .decision_contract import observed_ally_actions
    if observed_ally_actions(rows, ally['entity_id']):
        return None
    positions=[(r['observed_at_seconds'],fid) for fid,r in rows.items() if r.get('entity_id')==ally['entity_id']
               and r['field']=='allied_path_start_sample' and isinstance(r['value'].get('xz'), list)]
    if not positions:
        return None
    stamp, fid=max(positions)
    name=localize_champions(ally['champion'])
    age=frame['decision']['at_seconds']-stamp
    return Focus('ally_action',(f'{name}的己方位置采样在暂停前 {age:.2f} 秒',
                                f'本次可用观测没有记录{name}跟进或集火的动作'),(fid,))


def request_sentence(client, selected, sentence, *, question=False, usage=None):
    system = TEACH if question else CORRECT
    messages=[dict(role='system',content=system),
              dict(role='user',content=canonical(selected.packet(sentence,question=question)))]
    options={'usage':usage} if usage is not None else {}
    reply=client.complete(messages,deepcopy(TEXT_SCHEMA),**options)
    if not isinstance(reply,dict) or set(reply)!={'sentence'} or not usable_reply(reply['sentence']):
        raise UnusableReply('模型回包没有可用于这一处的简短教学文字。')
    out=re.sub(r'^(?:更正|修正|改为)\s*[：:]\s*','',reply['sentence'].strip())
    if not question and out.rstrip('。！？')==sentence.strip().rstrip('。！？'):
        raise UnusableReply('原问题仍在，保留草稿。')
    return out


def conflict_remains(frame, reply):
    return any(focus(frame,s,mistake=True) is not None for _,_,s in clauses(reply))


def acceptable_edit(frame,selected,sentence,reply):
    if not usable_reply(reply) or conflict_remains(frame,reply):
        return False
    numeric=r'\d+(?:\.\d+)?'
    given=set(re.findall(numeric,sentence+' '+ ' '.join(selected.facts)))
    if not set(re.findall(numeric,reply))<=given:
        return False
    first=selected.facts[0]
    if selected.topic=='ally_action':
        target=first.partition('的己方位置采样')[0]
        if (target not in localize_champions(reply) or not re.search('先看|等|如果|若|确认|是否',reply)
                or any(rejected_ally_action(frame,s) for _,_,s in clauses(reply))):
            return False
    if selected.topic=='readiness':
        slot=first.split()[1]
        if (slot not in reply or not re.search('确认|如果|若|先看',reply) or
                not re.search('就绪|可用|冷却结束|冷却完',reply)):
            return False
        for row in frame.get('lineup',[]):
            if _named(row['champion'],sentence) and not _named(row['champion'],reply):
                return False
    if selected.topic=='camp' and not re.search(r'已清|清空|没刷|未刷|不刷新|刷新.{0,6}(?:还|等)|还.{0,8}秒',reply):
        return False
    if selected.topic=='death' and not re.search(r'击杀|阵亡|复活|死亡',reply):
        return False
    if selected.topic=='command':
        if '门牙塔中心远' in first and not re.search(r'(?:旧|原|终点).{0,24}远|新(?:的)?(?:移动)?指令|重新(?:点|下)',reply):
            return False
        if '起点与终点重合' in first and not re.search(r'重合|没有.{0,6}方向|重新(?:点|下)|新.{0,2}(?:移动)?指令',reply):
            return False
        if first.startswith('若'):
            expected = (r'拉远|拉开|更远|远约|变远|间距增' if '拉远' in first
                        else r'缩短|缩小|更近|近约|变近|间距减')
            if not re.search(expected, reply):
                return False
        if '方位为' in first and first.partition('方位为')[2] not in reply:
            return False
    if selected.topic=='position' and '在本人采样点的' in first:
        direction=first.partition('在本人采样点的')[2].removesuffix('方')
        if direction not in reply:
            return False
    if selected.topic=='path':
        target = first[1:first.index('停在采样点')]
        before_distances = re.split(numeric,reply,maxsplit=1)[0]
        still = re.escape(target)+r'(?:若|如果|要是|假设|依然|仍然|仍|还|一直|保持|继续|也|就|站在){0,4}(?:不动|没动|停在|留在|在原地|在原位|位置不变|固定在|站在原地)'
        if (not re.search(still,before_distances) or re.search(r'是否|有没有',before_distances)
                or re.findall(numeric,reply)!=re.findall(numeric,first)
                or not re.search(r'沿路|途中|路上|最近|先靠近|先接近|先缩',reply) or '终点' not in reply):
            return False
    if selected.topic=='command' and re.search(r'(?:现在就|立刻|直接).{0,15}(?:朝|向).{0,32}(?:会合|汇合|一起行动)',reply):
        return False
    return True


def resolve_edit(frame, selected, sentence, candidate):
    if candidate and acceptable_edit(frame,selected,sentence,candidate):
        return candidate,'model_scoped'
    return selected.local_explanation(sentence),'local_fact_explanation'


def edited_sentence(client,frame,selected,sentence,usage=None):
    try:
        candidate=request_sentence(client,selected,sentence,usage=usage)
    except UnusableReply:
        candidate=None
    return resolve_edit(frame,selected,sentence,candidate)


def correct_field(client, frame, answer, errors, usage, receipt=None, *, quoted_selection=True):
    """Patch one provably contradicted clause at a path identified locally. Never replan over HTTP."""
    from .prose_revision import _field_path, _sentences
    paths={str(e.get('path','')) if e.get('path')!='evidence' else e.get('message','').partition(' 原句')[0] for e in errors}
    for parts, original in _sentences(answer):
        if _field_path(parts) not in paths:
            continue
        own_spell = parts[0] in ('options','recommendation','immediate_action')
        if parts[0]=='role_assignments' and len(parts)>2:
            own_spell = answer['role_assignments'][parts[1]].get('actor_id')==frame['decision']['player_entity_id']
        if 'ally_requirements' in parts or 'enemy_responses' in parts:
            own_spell = False
        quotes=set()
        if quoted_selection:
            for err in errors:
                message=err.get('message','')
                if err.get('path')=='evidence' and message.startswith(_field_path(parts)+' 原句'):
                    ref=re.search(r'”。“(.+?)”与记录“',message)
                    if ref and original.count(ref[1])==1:
                        quotes.add(ref[1].strip().rstrip('。！？!?；;'))
        for begin,end,sentence in clauses(original):
            exact=sentence.strip() in quotes
            if quotes and not exact:
                continue
            selected=focus(frame,sentence,mistake=True,own_spell=own_spell)
            if not selected and exact:
                selected=rejected_ally_action(frame,sentence)
            if not selected:
                continue
            replacement,method=edited_sentence(client,frame,selected,sentence,usage)
            if receipt is not None:
                receipt.update(method=method,field=_field_path(parts),topic=selected.topic,fact_count=len(selected.facts))
            patched=deepcopy(answer)
            target=patched
            for key in parts[:-1]:
                target=target[key]
            replacement=replacement.rstrip('。！？!?') if end<len(original) else replacement
            target[parts[-1]]=original[:begin]+replacement+original[end:]
            return patched
    return None


def classroom_turn(client_factory, frame, sealed, question):
    """Resolve references in the classroom locally. Cloud corrections require an exact, contradicted quote."""
    from .prose_revision import _sentences
    quoted = re.search(r'[“「](.*?)[”」]',question)
    asked = quoted[1].strip().rstrip('。；！？') if quoted else question.strip().rstrip('。；！？')
    correcting = bool(quoted or re.search(r'错|不对|纠正|重审|重写|重新审核|有问题|改一下|对不对|真的吗',question))
    def limited(line):
        return dict(reply=line,basis='limited',fact_refs=[])
    if correcting:
        for _,text in _sentences(sealed):
            for _,_,sentence in clauses(text):
                if sentence.strip()!=asked:
                    continue
                selected=focus(frame,sentence,mistake=True)
                if selected:
                    reply,method=(edited_sentence(client_factory(),frame,selected,sentence) if client_factory
                                  else (selected.local_explanation(),'local_fact_explanation'))
                    if method=='local_fact_explanation':
                        reply='按本机记录，'+reply
                    return dict(reply=reply,basis='evidence',fact_refs=list(dict.fromkeys(selected.refs)))
        return limited('请用引号选出你有疑问的那一句。如果这帧缺少核对它的记录，我会把这个问题留在这里。')
    selected=focus(frame,question)
    if selected:
        # The player's raw free text and previous conversation stay in the local transcript.
        reply=(request_sentence(client_factory(),selected,_QUESTIONS[selected.topic],question=True)
               if client_factory else selected.local_explanation())
        return dict(reply=reply,basis='evidence',fact_refs=list(dict.fromkeys(selected.refs)))
    rec=sealed.get('recommendation',{})
    options=sealed.get('options',[])
    picked=next((o for o in options if o.get('action') and o['action'] in question),None)
    if picked:
        benefits=picked.get('gains',[])[:1]
        costs=picked.get('costs',[])[:1]
        stops=picked.get('abort_signals',[])[:1]
        lines=[*(f'这步想争取的是，{s}' for s in benefits),*(f'你要付出的代价是，{s}' for s in costs),
               *(f'看到这个信号就收手，{s}' for s in stops)]
        if lines:
            return limited(' '.join(lines))
    if re.search(r'改选|换手|何时换|什么时候换|什么情况下换|条件变|下一眼|然后',question):
        conditions=[sealed['switch_if']] if sealed.get('switch_if') else rec.get('switch_conditions',[])
        return limited(' '.join(conditions) or '这一停没有记录可以确认的改选条件。')
    if re.search(r'第二种|另一种|代价',question):
        if len(options)<2:
            return limited('这一停没有单列第二种走法和它的代价。')
        opt=(options[1] if '第二种' in question else
             next((o for o in options if o.get('id')==rec.get('fallback_option_id')),options[1]))
        return limited(' '.join([opt.get('action',''),*opt.get('costs',[])[:1]]).strip())
    if re.search(r'为什么|为啥|理由',question):
        return limited(rec.get('why') or sealed.get('change') or '这一停没有记录足以解释这步走法的理由。')
    if re.search(r'第一步|下一步|先做什么|先做哪|怎么走|怎么选|怎么打|怎么做',question):
        return limited(sealed.get('immediate_action') or '这一停没有记录可以确认的第一步动作。')
    return limited('你想核对哪一步？可以点名问目标的距离、手上的 W、上一个移动指令，或者哪一组野能刷。')
