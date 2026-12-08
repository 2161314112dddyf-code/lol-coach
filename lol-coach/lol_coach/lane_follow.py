"""Measure both sides of a possible bottom-lane follow-up in the same visible window."""
import re

from .bottom_lane_teaching import _duo
from .lane_opportunity import _sample_gap
from .lane_opportunities import FAR_RADIUS


def clarify_partner_target(frame,text):
    """Keep a contingent engage, naming the same opponent that both players would have to reach."""
    from .relative_positions import champion_aliases
    duo=_duo(frame)
    own=frame['decision']['player_entity_id']
    if not duo or own not in (duo['support'],duo['carry']):
        return text
    partner=duo['carry'] if own==duo['support'] else duo['support']
    lineup={row['entity_id']:row for row in frame['lineup']}
    if partner not in lineup:
        return text
    aliases=sorted(champion_aliases(lineup[partner]['champion']),key=len,reverse=True)
    pattern=re.compile('('+ '|'.join(re.escape(name) for name in aliases)+r')\s*(?:能|可以)(?:及时)?跟上(?=(?:时|后)?[，,])',re.I)
    def clarify(match):
        premise=re.split(r'[。；;！？\n]',text[:match.start()])[-1]
        if not re.search('只有|如果|一旦|若',premise):
            return match[0]
        targets=[]
        for hero in lineup.values():
            if hero['relation']!='enemy':
                continue
            names=[n for n in champion_aliases(hero['champion']) if n.casefold() in premise.casefold()]
            if names:
                targets.append(max(names,key=len))
        if len(targets)!=1:
            return match[0]
        return f'你也看见{match[1]}能对同一个目标{targets[0]}出手'
    return pattern.sub(clarify,text)


def lane_follow_geometry(frame, positions):
    roles = _duo(frame)
    actor = frame['decision']['player_entity_id']
    if not roles or actor not in (roles['support'],roles['carry']):
        return None
    at = frame['decision']['at_seconds']
    champions = {h['entity_id']:h['champion'] for h in frame['lineup']}
    partner_id = roles['carry'] if actor==roles['support'] else roles['support']
    def sample(key):
        item = positions.get(key)
        path = dict(sampled_at=item[0],age_seconds=at-item[0],xz=item[1],fact_id=item[2]) if item else None
        return dict(visible=item is not None,last_path_start=path)
    own, partner = sample(actor), sample(partner_id)
    partner_gap = _sample_gap(own,partner)
    if not partner_gap or partner_gap['sampled_gap_world_units']>FAR_RADIUS:
        return None
    targets = []
    for enemy in (roles['enemy_carry'],roles['enemy_support']):
        target = sample(enemy)
        own_gap, ally_gap = _sample_gap(own,target), _sample_gap(partner,target)
        if own_gap and ally_gap and min(x['sampled_gap_world_units'] for x in (own_gap,ally_gap))<=FAR_RADIUS:
            targets.append(dict(champion=champions[enemy],self_to_target=own_gap,partner_to_target=ally_gap))
    if not targets:
        return None
    return dict(partner=champions[partner_id],self_to_partner=partner_gap,targets=targets,
                scope='量的是本人和搭档分别到同一可见目标的直线距离。己方两人靠近不能确定搭档能接控制。先看搭档能否对同一人出手、是否响应，再决定进场。对手离你近只提示先防谁，未来谁先碰到你仍未知。')


def follow_claim_errors(text, frame, geometry, name_pattern):
    roles = _duo(frame)
    actor = frame['decision']['player_entity_id']
    if not roles or actor not in (roles['support'],roles['carry']):
        return []
    champions = {h['entity_id']:h['champion'] for h in frame['lineup']}
    partner_id = roles['carry'] if actor==roles['support'] else roles['support']
    partner_role = '射手|ADC|AD' if actor==roles['support'] else '辅助'
    partner = '(?:'+name_pattern(champions[partner_id])+'|'+partner_role+')'
    enemies = '(?:'+'|'.join(name_pattern(champions[roles[k]]) for k in ('enemy_carry','enemy_support'))+')'
    timing = r'(?:第一手|先手|控制|[wW]|晕|伤害|输出|普攻|平[Aa]|第一段|上)'
    follow = r'(?:立刻|直接|马上|立即|稳定|肯定|必然|一定|就|准)?(?:能|可以|会)(?:立刻|直接|马上|立即|稳定|及时|无缝)?'
    action = r'(?:跟(?:上|进)?|接(?:上|住)?|补)(?:你(?:的)?|这一|这|你的这手)?'
    if_scope = re.compile(r'(?:若|如果|等|看到|看见|确认|一旦|观察|要看|看看|先看|需要|是否|能否)'
                          r'[^，。；]{0,14}(?:搭档|队友|她|他|'+partner+r')'
                          r'[^，。；]{0,16}(?:射程|范围|对同一|能跟|能接|可以跟|能出手|走近|前压|已(?:出手|开火)|响应|抬手)',re.I)
    unknown = r'(?:不要认定|不可认定|无法确定|不能断定|不能证明|无法证明|不代表|不意味着|未必|不一定|不能说|很难说|不能确定|不确定|是否|能否|看能不能|先确认|要看|有可能|也许|可能|当心|小心|提防|如果看到|若看到)'
    hit = r'(?:能|会|就能|可以)?(?:碰到?|摸到?|打到|接触到?|贴到)(?:你|本人)'
    earlier = r'(?:最先|第一个|最早|先一步)'
    issues = []
    for sentence in re.split(r'[。；;！!？?\n]',text):
        for clause in re.split(r'[，,]',sentence):
            if re.search(unknown,clause):
                continue
            if re.search(r'(?:变成|兑现成|争取|找(?:到|个|一[个处])?|创造|拉出|形成)[^，。；]{0,20}'
                         r'(?:能跟上|能出手)的(?:夹角|角度|机会|窗口|位置)',clause):
                continue
            subject = '(?:'+partner+'|她|他)' if re.search(partner,sentence,re.I) else partner
            cert = re.search(subject+r'(?:现在|此刻|这时|这下|离你近|在你旁边)?'+follow+action+timing,clause,re.I)
            if (cert and re.search(r'绕回|拉回|退到|走到|靠到|找到|撤回|回到',clause[:cert.start()])
                    and re.match(r'的(?:一侧|那侧|位置|夹角|角度|路线)',clause[cert.end():])):
                cert = None
            reverse = re.search(follow+action+timing+r'(?:的人)?(?:的)?(?:就|只有)?(?:是|有)'+partner,clause,re.I)
            if (cert or reverse) and not if_scope.search(sentence):
                rows = (geometry or {}).get('targets',[])
                coordinates = '；'.join(f'搭档到 {r["champion"]} 的采样间距 {r["partner_to_target"]["sampled_gap_world_units"]:g} 码' for r in rows)
                issues.append((coordinates+'。' if coordinates else '缺少搭档对同一目标的已确认出手窗口。')+
                              '己方两人相距多远不能证明搭档能立即接这一手。写出看见搭档能对同一目标出手时再上，或先保留技能。')
                break
            if (re.search(earlier+hit+r'(?:的)?(?:会|就)?是'+enemies,clause,re.I)
                    or re.search(enemies+r'(?:会|将|肯定会|一定会)?'+earlier+hit,clause,re.I)):
                issues.append('当前采样只支持提醒先防哪名对手。谁会先接触，取决于双方接下来的走位、出手和阻挡。')
                break
    return issues
