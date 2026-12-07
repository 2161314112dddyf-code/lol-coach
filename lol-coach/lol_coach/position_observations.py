"""Bind a measured interval or separation to the heroes and times that supplied it."""
import math
import re

from .relative_positions import bearing, champion_aliases


def sample_pairs(frame, witness):
    player=frame['decision']['player_entity_id']
    team=frame['decision']['observer_team_id']
    actors=witness['heroes']
    def compare(samples, cutoff):
        if player not in samples:
            return {}
        when,own=samples[player]
        pairs={}
        for actor,(other_at,pos) in samples.items():
            if actor==player or abs(other_at-when)>1:
                continue
            vector=bearing(own,pos)
            pairs[actor]=dict(own_at=when,peer_at=other_at,gap=vector['gap'],direction=vector['direction'],
                              fresh=max(cutoff-when,cutoff-other_at)<=1)
        return pairs
    current={actor:(pos['at'],pos['xz']) for actor,h in actors.items() if (pos:=h['last_position'])
             and (h['side']=='ally' or (h['visibility'] or {}).get('visible') is True)}
    prior=frame.get('task',{}).get('previous_plan') or {}
    previous={}
    cutoff=prior.get('previous_at_seconds')
    if isinstance(cutoff,(float,int)) and 0<=cutoff<frame['decision']['at_seconds'] and prior.get('previous_frame_id'):
        for fact in (prior.get('historical_facts') or {}).values():
            actor=fact.get('entity_id','').removeprefix('entity:')
            when=fact.get('observed_at_seconds')
            value=fact.get('value')
            if (actor not in actors or actors[actor]['side']!='ally' or fact.get('field')!='allied_path_start_sample'
                    or fact.get('previous_frame_id')!=prior['previous_frame_id'] or fact.get('unit')!='map11_world_xz'
                    or not isinstance(when,(float,int)) or not 0<=cutoff-when<=1 or
                    not isinstance(value,dict) or value.get('observer_team_id')!=team):
                continue
            point=value.get('xz')
            if (isinstance(point,list) and len(point)==2 and all(type(x) in (int,float) and math.isfinite(x) for x in point)
                    and (actor not in previous or when>previous[actor][0])):
                previous[actor]=(when,point)
    return dict(owner=player,current=compare(current,frame['decision']['at_seconds']),
                prior=compare(previous,cutoff) if previous else {})


def dated_pair(name, row):
    return (f"用你在{row['own_at']:.2f}秒和{name}在{row['peer_at']:.2f}秒的位置对照，"
            f"两个样点相距{row['gap']:g}码，方向是从你指向{name}的{row['direction']}方")


def dated_comparison(witness, line):
    """Replace a mixed-time factual comparison; keep the preceding plan and the next coaching action."""
    pairs=witness.get('sample_pairs') or {}
    for actor,present in pairs.get('current',{}).items():
        if present['fresh']:
            continue
        h=witness['heroes'][actor]
        names='(?:'+'|'.join(re.escape(n) for n in sorted(champion_aliases(h['name']),key=len,reverse=True))+')'
        old=(r'(?P<past>(?:上一(?:张卡|帧|停|轮)|前一(?:帧|停))[^。！？；，]{0,18}(?:'+names+
             r')[^。！？；，]{0,36})[，,]')
        now=(r'(?:但|而)?(?:本帧|现在|这次|此时|当前)(?:她|他|'+names+r')[^，,。！？；]{0,28}'
             r'[，,](?:本人|你)(?:到|与|和)(?:她|他|'+names+r')(?:之间)?(?:距离|间距|相距)?'
             r'(?:仍|约|大约|超过|只有|已有|为|是|还有|\s)*\d+(?:\.\d+)?\s*码')
        match=re.search(old+now,line,re.I)
        if not match:
            continue
        earlier=pairs.get('prior',{}).get(actor)
        number=re.search(r'(?:约|大约)?\s*(\d+(?:\.\d+)?)\s*码',match['past'])
        if number and (not earlier or abs(float(number[1])-earlier['gap'])>max(1,earlier['gap']*0.005)):
            continue
        end=match.end()
        # The same comparison cannot establish a chase succeeded or a rendezvous failed.
        consequence=re.match(r'[，,](?:这段|这条|原来|原先)[^。！？；]{0,58}(?:接不到|追不上|能接到)[^。！？；]{0,45}',line[end:])
        if consequence:
            end+=consequence.end()
        text=match['past']+'。'+dated_pair(h['chinese'],present)+f"。先看{h['chinese']}现在的位置，再决定这条路线还能不能接应。"
        return line[:match.start()]+text+line[end:].lstrip('。')
    return line


def observer_states(frame):
    """A team visibility query is an as-of answer; its last transition may be much older."""
    decision=frame['decision']
    at=decision['at_seconds']
    states={}
    for fid,fact in frame['facts'].items():
        if fact.get('field')!='observer_visibility' or fact.get('temporal_scope')!='queried_at_decision_time':
            continue
        value=fact.get('value')
        time=fact.get('observed_at_seconds')
        if (not isinstance(value,dict) or value.get('team_id')!=decision['observer_team_id'] or
                type(value.get('visible')) is not bool or not isinstance(time,(int,float)) or
                not 0<=time<=fact.get('available_at_seconds',time)<=at):
            continue
        actor=fact.get('entity_id','').removeprefix('entity:')
        candidate=dict(visible=value['visible'],at=at,fact=fid,observed=time)
        if actor not in states or time>states[actor]['observed']:
            states[actor]=candidate
        elif time==states[actor]['observed'] and value['visible']!=states[actor]['visible']:
            states[actor]['visible']=None
    return {key:row for key,row in states.items() if type(row['visible']) is bool}


def future_stop_cue(witness,field,finding,actor=None):
    """Seeing an opponent later can invalidate an advance even when that opponent is hidden now."""
    if not witness.get('observer_states') or not (field.endswith(('.action','.role')) or field=='$.immediate_action'):
        return False
    quote=finding['quote'].strip().rstrip('。；;！？')
    cue=re.fullmatch(r'(?:一旦|如果|若|等到)(.{2,68}?)[，,](?:你|本人)?(?:就|先|就先)(?:停步|停手|停下|撤回|回撤|停止前压)(?:，?不再(?:往前|跟进|前压|追击))?',quote)
    if (not cue or not re.search('露头|出现在|压过来|向你走|朝(?:你|本人)压|退进看不见|转向',cue[1]) or
            re.search(r'已经|目前|现在|保证|必定|因为|\d|击杀|死亡|技能|射程|伤害|[^a-zA-Z][QWER](?![a-zA-Z])',cue[1])):
        return False
    opponents=[(k,h) for k,h in witness['heroes'].items() if h['side']=='enemy'
               and any(n.casefold() in cue[1].casefold() for n in champion_aliases(h['name']))]
    if not opponents and re.match('^[他她]',cue[1]) and (witness['heroes'].get(actor) or {}).get('side')=='enemy':
        opponents=[(actor,witness['heroes'][actor])]
    if not opponents or any(peer not in witness['observer_states'] for peer,h in opponents):
        return False
    return (bool(re.search('可见|位置采样',finding['source_key'])) and
            bool(re.search('可见|未观测|未观察|没有.{0,8}记录|未.{0,6}出现',finding['reason'])) and
            not re.search('已死亡|已阵亡|阵营相反|英雄错误|伤害|射程',finding['reason']))


def measured_role_spacing(witness, entry, finding):
    """Verify the subject, position and distance in a role's single measurement clause."""
    if 'observer_states' not in witness or not re.fullmatch(r'\$\.role_assignments\[\d+\]\.role',entry['field']):
        return False
    heroes=witness['heroes']
    subject=(entry.get('support') or {}).get('actor')
    if subject not in heroes:
        return False
    text=finding['quote'].strip().rstrip('；;。！？')
    match=re.fullmatch(r'(?:他|她|本人|你|[A-Za-z\u4e00-\u9fff]{1,16}?)?(?:最近|最后一次|最后|刚才)'
                       r'(?:采样)?(?:在|位于|位置在)\s*[（(]?\s*(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)\s*[）)]?'
                       r'(?:一带|附近)?\s*[，,]\s*(?:距|距离|与|离)(可见)?\s*([A-Za-z\u4e00-\u9fff]{1,17}?)'
                       r'\s*(?:相距)?(约|大约)?\s*(\d+(?:\.\d+)?)\s*码',text)
    if not match:
        return False
    named=[actor for actor,h in heroes.items() if any(n.casefold()==match[4].casefold()
                                               for n in champion_aliases(h['name']))]
    if len(named)!=1 or named[0]==subject:
        return False
    other=named[0]
    prefix=text[:re.search('最近|最后一次|最后|刚才',text).start()].strip()
    if prefix not in ('','他','她') and not any(prefix.casefold()==n.casefold() for n in champion_aliases(heroes[subject]['name'])):
        return False
    if any(h['side']=='enemy' and not (witness['observer_states'].get(actor) or {}).get('visible')
           for actor,h in ((subject,heroes[subject]),(other,heroes[other]))):
        return False
    a,b=heroes[subject].get('last_position'),heroes[other].get('last_position')
    if not a or not b or max(a['age'],b['age'])>1 or list(a['xz'])!=[float(match[1]),float(match[2])]:
        return False
    distance=math.dist(a['xz'],b['xz'])
    decimals=len(match[6].partition('.')[2])
    tolerance=0.5*10**(-decimals)
    return abs(float(match[6])-distance)<=tolerance+1e-6



def ground_direction_to_visible_target(witness, text):
    """Keep a proposed short check, but only name its compass direction when every named target supports it."""
    if 'observer_states' not in witness:
        return text
    compass='东北|东南|西北|西南|东|西|南|北'
    pattern=re.compile(r'(?P<prefix>因而改选|因此改为|那就|先|改为|现在)?(?P<heading>(?:向|往|朝)('+compass+r')(?:侧|方)?)'
                       r'(?P<walk>短移|短走|走一小段|挪一步|走一步)(?P<aim>观察|接应|支援|去看|去找|看看|找|看)'
                       r'\s*(?P<target>[A-Za-z\u3400-\u9fff ]{2,45})')
    def rewrite(m):
        pre=text[:m.start()]
        clause=re.split(r'[，,。；;！？]',pre)[-1]
        if re.search('上[一次停]|前一|原计划|旧计划|若|如果|一旦|假设|不能|不要|别',clause):
            return m[0]
        target=m['target'].strip()
        pieces=[s.strip() for s in re.split(r'(?:和|与|以及|、)',target)]
        actors=[]
        for piece in pieces:
            matches=[(k,h) for k,h in witness['heroes'].items()
                     if any(piece.casefold()==n.casefold() for n in champion_aliases(h['name']))]
            if len(matches)!=1:
                return m[0]
            actors.append(matches[0])
        samples=[witness.get('sample_pairs',{}).get('current',{}).get(k) for k,h in actors]
        headings={r['direction'] for r in samples if r and r['fresh']}
        if samples and all(r and r['fresh'] for r in samples) and len(headings)==1 and '重合' not in headings:
            direction=headings.pop()
            if direction==m[3]:
                return m[0]
            return m[0].replace(m['heading'],'向'+direction,1)
        prefix=m['prefix'] if m['prefix'] not in ('先',None) else ''
        return prefix+'先在画面里确认目标的位置，再'+m['walk']+m['aim']+m['target']
    return pattern.sub(rewrite,text)


def transition_displacements(frame):
    from .review_wire import change_labels
    from .relative_positions import _point
    changes=frame['task'].get('round_transition',{}).get('changes',{})
    old=frame['task'].get('previous_plan') or {}
    historic=old.get('historical_facts',{})
    decision=frame['decision']
    result={}
    for key,label in change_labels(frame).items():
        change=changes[key]
        if (change.get('entity_id')!=decision['player_entity_id'] or change.get('field')!='allied_path_start_sample'
                or change.get('kind')!='observed_value_changed_not_action_proof'):
            continue
        a,b=historic.get(change.get('historical_fact_id'),{}),frame['facts'].get(change.get('current_fact_id'),{})
        if not (a.get('previous_frame_id') and a['previous_frame_id']==old.get('previous_frame_id') and
                all(row.get('entity_id')==decision['player_entity_id'] and row.get('unit')=='map11_world_xz' and
                    row.get('field')=='allied_path_start_sample' and isinstance(row.get('value'),dict) and
                    row['value'].get('observer_team_id')==decision['observer_team_id'] and _point(row['value'].get('xz'))
                    for row in (a,b))):
            continue
        t0,t1=a.get('observed_at_seconds'),b.get('observed_at_seconds')
        if not (type(t0) in (float,int) and type(t1) in (float,int) and
                0<=t0<=old['previous_at_seconds']<t1<=b.get('available_at_seconds',t1)<=decision['at_seconds']):
            continue
        v=bearing(a['value']['xz'],b['value']['xz'])
        result[label]=dict(start=t0,end=t1,direction=v['direction'],gap=v['gap'])
    return result


def dated_player_displacement(witness, text):
    def correct(m):
        row=witness.get('transition_displacements',{}).get(m[1])
        if not row:
            return m[0]
        return (f"你在{row['start']:.2f}秒和{row['end']:.2f}秒的两个起点相距{row['gap']:g}码，"
                f"从前一个样点看，后一个在{row['direction']}方")
    return re.sub(r'(C\d{2,3})(?:显示|记录|表明)(?:本人|你)起点(?:向|往|朝)?'
                  r'(?:东北|东南|西北|西南|东|西|南|北)(?:移|下|上|走|行)',correct,text)

def observed_stop_instruction(witness, field, quote, actor):
    """Check both sides of an explicit future sight → stop instruction, independently of a model's chosen source."""
    if not witness.get('teaching_integrity') or not (field.endswith(('.action','.role')) or field=='$.immediate_action'):
        return False
    hit=re.fullmatch(r'(?:一旦|如果|若)(.{2,80})[，,](?:你|本人)?(?:就先|就|先)(?:停步|收手|停下|回撤)'
                     r'(?:不再(?:往前|前压|追击))?[。；;！？]?',quote.strip())
    if not hit:
        return False
    heroes=witness['heroes']
    previous=actor
    for alternative in re.split(r'[，,]?或(?:者)?',hit[1]):
        alt=alternative.strip()
        subject=None
        for key,h in heroes.items():
            for alias in sorted(champion_aliases(h['name']),key=len,reverse=True):
                if alt.casefold().startswith(alias.casefold()):
                    subject,alt=key,alt[len(alias):].strip()
                    break
            if subject is not None:
                break
        if subject is None:
            subject=previous
            alt=re.sub(r'^[他她]','',alt)
        if (subject not in heroes or heroes[subject]['side']!='enemy' or
                subject not in witness.get('observer_states',{})):
            return False
        between=re.fullmatch(r'在(?:你|本人)(?:与|和)(.{1,15})之间(?:露头|出现|现身)',alt)
        if between:
            if not any(any(n.casefold()==between[1].casefold() for n in champion_aliases(h['name']))
                       for key,h in heroes.items() if key!=subject):
                return False
        elif not re.fullmatch(r'(?:朝|向)(?:你|本人)(?:压过来|压来|走来|靠近)|退进看不见的区域|重新露头|露头',alt):
            return False
        previous=subject
    return True
