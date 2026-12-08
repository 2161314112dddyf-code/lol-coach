"""Small, time-scoped observations for reviewing mixed coaching sentences."""
import re

from .decision_grounding import observed_allied_minion_total, scoped_rows
from .relative_positions import champion_aliases


LANES = {'上路': 'top', '中路': 'mid', '下路': 'bot'}


def allied_counts_at_pause(frame):
    decision = frame['decision']
    at, team = decision['at_seconds'], decision['observer_team_id']
    by_lane = {}
    for _, row in scoped_rows(frame):
        value = row['value']
        lane = value.get('lane')
        if (row['field'] != 'lane_current_units_and_groups' or row['observed_at_seconds'] != at
                or lane not in LANES.values() or row['entity_id'] != 'lane:' + lane
                or value.get('observer_team_id') != team or value.get('count_scope') != 'own_team_observed_live_only'):
            continue
        count = observed_allied_minion_total(value, team)
        if count is not None:
            by_lane.setdefault(lane, set()).add(count)
    return {lane: next(iter(values)) for lane, values in by_lane.items() if len(values) == 1}


def named_heroes(witness, text):
    return [hero for hero in witness['heroes'].values()
            if any(alias.casefold() in text.casefold() for alias in champion_aliases(hero['name']))]


def current_subjects(witness, text, prior_clause):
    """Bind an explicit two-person pronoun to one adjacent named pair."""
    if not prior_clause or text.count(prior_clause) != 1:
        return ''
    tail = text.split(prior_clause, 1)[1].lstrip('。，,；; ')
    if not re.match(r'(?:但是|不过|而|但)?(?:本帧|这次|现在|此时)?这两(?:个英雄|名英雄|人|位)', tail):
        return ''
    pair = named_heroes(witness, prior_clause)
    return '、'.join(h['name'] for h in pair) if len(pair) == 2 else ''


def relevant_counts(witness, text):
    rows = {}
    if not re.search('小兵|兵线|近战兵|远程兵|炮车', text):
        return rows
    for name, lane in LANES.items():
        if name in text and lane in witness.get('allied_counts', {}):
            rows[name + '本队当帧登记的存活小兵总数'] = (
                f"{witness['at']:.2f}秒，{name}登记的己方各兵种合计{witness['allied_counts'][lane]}个。"
                '统计范围是整条路上观测到的己方活兵。')
    return rows


def previous_visibility_for_change(witness, text):
    if not re.search(r'回到可见|重(?:新|回).{0,3}(?:可见|视野)|再次.{0,4}可见|(?:转为|变为|不再)可见|消失|由不可见',text):
        return {}
    archived=witness.get('previous_assessment') or {}
    labels=['上停本队视野中的'+hero['name'] for hero in named_heroes(witness,text)]
    return {label:archived[label] for label in labels if label in archived}


def measured_group_contact(witness, quote):
    """Report each ally's measured distance to one visible opponent; a fight is a separate event."""
    from .observable_claims import available_sentences
    cluster=re.fullmatch(r'(?:同期|此时|这时)?(.+?)(?:回到可见范围|重新可见)[，,](.+?)[与和、](.+?)都在(?:他|她|其)近旁[。]?',quote)
    if not cluster:
        return quote
    keys=[]
    for subject in cluster.groups():
        matches=[key for key,h in witness['heroes'].items()
                 if any(subject.strip().casefold()==n.casefold() for n in champion_aliases(h['name']))]
        if len(matches)!=1:
            return quote
        keys.append(matches[0])
    actor,*others=keys
    if len(set(keys))!=3 or not (witness.get('observer_states',{}).get(actor) or {}).get('visible'):
        return quote
    words=available_sentences(witness,keys)
    sight=words.get(('vision_change',actor),words.get(('vision',actor)))
    gaps=[words.get(('separation',*sorted((actor,peer)))) for peer in others]
    return ''.join([sight,*gaps]) if sight and all(gaps) else quote


_PRIOR_REASON = re.compile(r'上停主讲当时写的是「([^「」。；;！？\n]+)」[。；;！？]?')


def quoted_prior_reason(witness, text):
    match = _PRIOR_REASON.search(text)
    original = (witness.get('previous_assessment') or {}).get('上停主讲选择的理由', '')
    return match[0] if match and match[1] in re.split(r'[，,：:。；;！？\n]', original) else None


def cite_prior_assessment(witness, text, prior_clause):
    if (not prior_clause or not re.match(r'上一?(?:停|轮|次)(?:曾|没有|并未|未)?(?:把|将|认为|判断)', prior_clause)
            or not witness.get('previous_assessment')):
        return text
    contenders = named_heroes(witness, prior_clause)
    if not contenders:
        return text
    original = witness['previous_assessment'].get('上停主讲选择的理由', '')
    for part in re.split(r'[，,：:。；;！？\n]', original):
        if (0 < len(part) <= 110 and '「' not in part and '」' not in part
                and all(h in named_heroes(witness, part) for h in contenders)):
            return text.replace(prior_clause, '上停主讲当时写的是「' + part + '」', 1)
    return text


def name_current_visibility(witness, full_text, prior_clause, excerpt):
    subjects=current_subjects(witness,full_text,prior_clause)
    if not subjects:
        return excerpt
    names=set(subjects.split('、'))
    current=[(hero['chinese'],witness.get('observer_states',{}).get(key))
             for key,hero in witness['heroes'].items() if hero['name'] in names]
    if len(current)!=2 or any(not state or type(state.get('visible')) is not bool for _,state in current):
        return excerpt
    if all(not state['visible'] for _,state in current):
        replacement='本帧本队看不到'+ '和'.join(name for name,_ in current)
    else:
        replacement='本帧本队视野中，'+'、'.join(name+('可见' if state['visible'] else '不可见') for name,state in current)
    return re.sub(r'本帧这两人都没有可见记录',replacement,excerpt,count=1)


def observable_lane_check(witness, text):
    """Make the conditional observation stand alone when earlier wave collection was unproved."""
    def clarify(match):
        subjects=named_heroes(witness,match[2])
        if len(subjects)!=1 or subjects[0]['side']!='ally':
            return match[0]
        return match[1]+match[2]+'在'+match[3]
    return re.sub(r'((?:若|如果|一旦)下一眼(?:亲眼)?(?:看到|看见))([^，。；;！？]{1,20}?)仍在(接线|补刀|收线)',clarify,text)


def clarify_goal_direction(route, text):
    """An angled route has a first segment and a different overall destination."""
    if not route or route['first'] == route['goal'] or route['goal'] == '重合':
        return text
    direction = re.escape(route['goal'])
    return re.sub(r'沿当前' + direction + r'方向(?=继续朝|走到)', '朝原指令终点的' + route['goal'] + '方向', text)


_STALE_STOP=re.compile(r'([^，,。；;！？\n]{1,24}?)(?:仍然|仍|一直)停在\s*(\d+(?:\.\d+)?)\s*秒的旧(?:位置)?采样[，,]\s*没有新动作')


def stale_position_wording(witness, text):
    """The age of a location establishes when it was sampled, not what the unit then did."""
    def render(match):
        subject=match[1].strip()
        heroes=[h for h in named_heroes(witness,subject)
                if any(subject.casefold()==alias.casefold() for alias in champion_aliases(h['name']))]
        if len(heroes)!=1:
            return match[0]
        position=heroes[0].get('last_position')
        tolerance=.5*10**(-len(match[2].partition('.')[2]))
        if not position or position['age']<=1 or abs(position['at']-float(match[2]))>tolerance:
            return match[0]
        from .observable_claims import available_sentences
        actor=next(key for key,hero in witness['heroes'].items() if hero is heroes[0])
        sentence=available_sentences(witness,[actor]).get(('position',actor))
        return sentence.rstrip('。') if sentence else match[0]
    return _STALE_STOP.sub(render,text)


def make_trigger_explicit(witness, field, text):
    if re.fullmatch(r'\$\.options\[\d+\]\.preconditions\[\d+\]',field):
        engage=re.fullmatch(r'([^，。；]{1,14}?)已(?:朝|向)([^，。；]{1,22}?)(突进|出手|冲来)[，,]或本人关键技能没就绪[，,](只能先[^。；！？]{1,25})[。]?',text)
        if engage:
            actors=named_heroes(witness,engage[1])
            if len(actors)==1 and actors[0]['side']=='enemy':
                return f'如果你下一眼看到{engage[1]}朝{engage[2]}{engage[3]}，或亲自看到自己的关键技能栏还没亮，{engage[4]}。'
    if not re.fullmatch(r'\$\.recommendation\.switch_conditions\[\d+\]',field):
        return text
    pattern=r'^([^，,。；;！？]{1,18}?)(被先手|被迫(?:后退|后撤)|后退|后撤|露头|压上)(?:或(?:被迫)?(?:后退|后撤|露头|压上))?([，,])'
    match=re.match(pattern,text)
    if not match or not any(match[1].strip().casefold()==alias.casefold()
                            for hero in witness['heroes'].values() for alias in champion_aliases(hero['name'])):
        return text
    if not re.match(r'(?:就|则|再)?(?:改|停|撤|等|留|回|向|往)',text[match.end():]):
        return text
    return '如果你下一眼看到'+text
