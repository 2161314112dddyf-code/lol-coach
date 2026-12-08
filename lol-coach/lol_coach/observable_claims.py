"""Verbatim, player-readable observations rebuilt from a frozen team view."""
import re
from itertools import combinations

from .relative_positions import bearing, champion_aliases


def _subjects(witness,text,actor):
    names=[]
    for key,h in witness['heroes'].items():
        if key==actor or any(n.casefold() in text.casefold() for n in champion_aliases(h['name'])):
            names.append(key)
    return names


def available_sentences(witness,subjects):
    heroes=witness['heroes']
    phrases={}
    for actor in subjects:
        h=heroes[actor]
        query=witness.get('observer_states',{}).get(actor)
        pos=h.get('last_position')
        if query:
            name=h['chinese']
            wording='能看到' if query['visible'] else '看不到'
            phrases[('vision',actor)]=f"暂停时，你们{wording}{name}。"
            previous=witness.get('previous_team_visibility',{}).get(actor)
            if previous and previous['visible']!=query['visible']:
                old='能看到' if previous['visible'] else '看不到'
                phrases[('vision_change',actor)]=f"{previous['at']:.2f}秒暂停时你们{old}{name}，这次暂停时你们{wording}{name}。"
        if pos and (h['side']=='ally' or query):
            name=h['chinese']
            phrases[('position',actor)]=(f"{name}最近一次位置记录在{pos['at']:.2f}秒，"
                                         f"距暂停{pos['age']:.2f}秒。")
    for a,b in combinations(subjects,2):
        a,b=sorted((a,b))
        left,right=heroes[a],heroes[b]
        p,q=left['last_position'],right['last_position']
        if (not p or not q or max(p['age'],q['age'])>1 or any(h['side']=='enemy' and not
                (witness.get('observer_states',{}).get(actor) or {}).get('visible')
                for actor,h in ((a,left),(b,right)))):
            continue
        distance=bearing(p['xz'],q['xz'])['gap']
        phrases[('separation',a,b)]=(f"{left['chinese']}在{p['at']:.2f}秒、{right['chinese']}在{q['at']:.2f}秒"
                                    f"的两个位置相距{distance:g}码。")
    for actor in subjects:
        row=witness.get('sample_pairs',{}).get('current',{}).get(actor)
        if row:
            name=heroes[actor]['chinese']
            phrases[('own_gap',actor)]=(f"你在{row['own_at']:.2f}秒、{name}在{row['peer_at']:.2f}秒"
                                        f"的两个位置相距{row['gap']:g}码。")
    return phrases


def verified_observation(witness,entry,sentence):
    if not witness.get('bounded_observations'):
        return False
    actors=_subjects(witness,sentence,(entry.get('support') or {}).get('actor'))
    return bool(actors and sentence in available_sentences(witness,actors).values())


def replace_observation(witness,entry,quote):
    """Replace one unsupported measurement. The player's choice, trigger and surrounding teaching survive."""
    if (not witness.get('bounded_observations') or not quote or not isinstance(entry['text'],str)
            or entry['text'].count(quote)!=1 or not re.search(r'采样|位置|相距|间距|(?:距|离).{0,12}码|可见|可视',quote)
            or re.search(r'如果|一旦|假设|若|能否|是否|先看|需要|应当|建议|首选|备选|改为|否则|等到|才考虑|'
                         r'技能|装备|伤害|金币|斩杀|击杀|阵亡|冷却|已经交|已到场|营地|兵线|小兵|打龙|抢龙|'
                         r'上一|原计划|旧计划|上停|必定|一定|肯定|保证|绝对|不可能',quote)):
        return None
    path=entry['field']
    if not (path in ('$.recommendation.why','$.continuation.reason','$.team_coordination.known_information') or
            re.fullmatch(r'\$\.role_assignments\[\d+\]\.role',path)):
        return None
    # A recommendation must retain the author's reason, and a role must retain an actual assignment.
    if len(entry['text'].replace(quote,'',1).strip('。；， '))<8:
        return None
    actors=_subjects(witness,quote,(entry.get('support') or {}).get('actor'))
    if not 1<=len(actors)<=2:
        return None
    words=available_sentences(witness,actors)
    facts=[]
    if re.search('可见|看见|可视',quote):
        facts.extend(v for k,v in words.items() if k[0]=='vision')
    if re.search('距离|相距|间距|码|位置|采样',quote):
        peer=next((v for k,v in words.items() if k[0]=='separation'),None) if len(actors)==2 else None
        relative_to_player=witness.get('bounded_observations')==2 and re.search('本人|你|我|身边',quote)
        if relative_to_player:
            for actor in actors:
                value=words.get(('own_gap',actor)) or words.get(('position',actor))
                if value:
                    facts.append(value)
        elif peer:
            facts.append(peer)
        elif len(actors)==1 and ('own_gap',actors[0]) in words and re.search('本人|你|我|身边',quote):
            facts.append(words[('own_gap',actors[0])])
        else:
            facts.extend(v for k,v in words.items() if k[0]=='position')
    facts=list(dict.fromkeys(facts))
    if not 1<=len(facts)<=3:
        return None
    new=''.join(facts)
    return new if new!=quote else None

def sight_condition(witness, field, text):
    if (not witness.get('bounded_observations') or
            not re.fullmatch(r'\$\.options\[\d+\]\.preconditions\[\d+\]',field)):
        return None
    source=re.fullmatch(r'(.{1,15}?)(?:没有|没|未)出现在(?:你|本人)(?:与|和)(.{1,15}?)之间[。]?',text.strip())
    signed=re.fullmatch(r'只有亲眼看见(.{1,15}?)在别处、确认其位置在你与(.{1,15}?)之间的路线以外，才考虑这个走法。',text.strip())
    match=source or signed
    if not match:
        return None
    def identified(name):
        found=[(key,h) for key,h in witness['heroes'].items() if any(n.casefold()==name.casefold()
                                                  for n in champion_aliases(h['name']))]
        return found[0] if len(found)==1 else (None,{})
    blocker,opponent=identified(match[1])
    target,peer=identified(match[2])
    if (not blocker or not target or blocker==target or opponent['side']!='enemy' or
            blocker not in witness.get('observer_states',{}) or target==witness.get('sample_pairs',{}).get('owner')):
        return None
    return f"只有亲眼看见{opponent['chinese']}在别处、确认其位置在你与{peer['chinese']}之间的路线以外，才考虑这个走法。"
