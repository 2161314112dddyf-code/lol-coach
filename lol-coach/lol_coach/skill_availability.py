"""Distinguish the player's planned spell use from a witnessed cast or readiness sample."""
import re

from .relative_positions import champion_aliases


def skill_knowledge(frame, owner=None):
    decision = frame['decision']
    owner = owner or decision['player_entity_id']
    hero = next((r for r in frame.get('lineup', []) if r['entity_id'] == owner), {})
    readiness = hero.get('current_skill_readiness')
    slots = set('QWER')
    if isinstance(readiness, dict):
        slots.difference_update(k for k, v in readiness.items() if v is not None)
    elif readiness is not None:
        slots.clear()
    identity = []
    for fid, row in frame.get('facts', {}).items():
        if str(row.get('entity_id', '')).removeprefix('entity:') != owner:
            continue
        at = row.get('observed_at_seconds')
        available = row.get('available_at_seconds', at)
        if not isinstance(at, (int, float)) or not isinstance(available, (int, float)) or not 0 <= at <= available <= decision['at_seconds']:
            continue
        if row['field'] == 'identity' and isinstance(row['value'], dict) and row['value'].get('champion') == hero.get('champion'):
            identity.append(fid)
        if re.search(r'(?:cast|cooldown|spell_ready|skill_ready)', row['field'], re.I):
            value = row.get('value')
            slot = value.get('slot') if isinstance(value, dict) else None
            if slot in ('Q','W','E','R'):
                slots.discard(slot)
            else:
                slots.clear()
    others = [name for h in frame.get('lineup', []) if h['entity_id'] != owner
              for name in champion_aliases(h['champion'])]
    return dict(owner=owner, unknown=sorted(slots), other_names=sorted(set(others)), identity=sorted(identity))



def skill_unknowns(frame):
    """Identify which slots have no dynamic evidence for each champion at this cutoff."""
    return {h['entity_id']:skill_knowledge(frame,h['entity_id'])['unknown'] for h in frame.get('lineup',[])}


def waits_for_own_ready_icon(witness,entry,quote):
    """Withholding an engage until the player sees their HUD is possible regardless of cooldown."""
    if witness.get('option_outcomes',0)<2:
        return False
    field=entry['field']
    owner=(witness.get('sample_pairs') or {}).get('owner')
    if field!='$.immediate_action' and (not owner or (entry.get('support') or {}).get('actor')!=owner or
            not (field.endswith(('.action','.role','.required_action')))):
        return False
    text=re.sub(r'\s+','',quote).strip('。；;！？')
    return bool(re.fullmatch(r'(?:自己(?:的)?|你(?:的)?)?(?:[QWER](?:的)?(?:图标)?(?:还|仍)?(?:未|没|没有)确认'
                             r'(?:亮着|亮起|可用|就绪)|(?:还|仍)?(?:未|没|没有)确认[QWER](?:的图标)?'
                             r'(?:亮着|亮起|可用|就绪))(?:之)?(?:前|以前)[，,]?'
                             r'(?:(?:就|先|只)?(?:保留威胁|把技能留住|留作后手)[，,])?'
                             r'(?:先)?(?:不|别|不要)(?:先手|开团|交技能|交[QWER]|动手)',text))


def unknown_skill_subject(witness, field, quote):
    from .relative_positions import champion_aliases
    # Accept a statement about the limits of observation only, not a negative cast
    # claim, a positive readiness claim or a compound tactical conclusion.
    text=quote.strip(' 。；;！？')
    match=re.fullmatch(r'(.*?)(?:技能|([QWER]))(?:的)?\s*(?:是否|能否|当前|目前|的)?\s*'
                       r'(?:就绪|转好|可用|冷却结束)(?:状态|情况)?(?:尚|仍|还|依然|暂时)?'
                       r'(?:未知|不明|不清楚|无法确认|尚待确认|有待确认)',text)
    if not match:
        return None
    who=match[1].strip(' 的')
    heroes=witness.get('heroes',{})
    def names_in(fragment):
        return [actor for actor,h in heroes.items() if any(name.casefold() in fragment.casefold()
                for name in champion_aliases(h['name']))]
    if who in ('本人','你','我','自己'):
        actors=[witness.get('skill_scope',{}).get('owner')]
    elif who in ('其','它','他','她','对手','目标','对方'):
        # A pronoun in an isolated sentence refers back into its original field.
        preceding=field.partition(quote)[0] if quote in field else ''
        actors=names_in(preceding)
    elif who:
        actors=[actor for actor,h in heroes.items() if who.casefold() in
                {n.casefold() for n in champion_aliases(h['name'])}]
    else:
        actors=names_in(field)
    if len(actors)!=1 or actors[0] not in witness.get('unknown_skill_slots',{}):
        return None
    missing=set(witness['unknown_skill_slots'][actors[0]])
    required={match[2]} if match[2] else set('QWER')
    return heroes[actors[0]]['chinese'] if required<=missing else None


# Match the subject at a clause boundary. "等 W 就绪", "先别交 W" and an opponent's
# W have different meanings and cannot be converted into claims about the player.
_ASSERT = re.compile(r'(?:^|(?<=[，,；;。！？]))(?P<prefix>\s*(?:(?:但是|但|而且|而|且)\s*)?)'
                     r'(?P<owner>(?:你(?:手里|手上)?的?|我(?:手里|手上)?的?|本人(?:的)?|自己(?:的)?)?)\s*'
                     r'(?P<slot>[QWER])\s*(?:(?:还|仍然|尚|一直|仍)\s*)?'
                     r'(?:没(?:有)?(?:交(?:过|掉)?|施放|释放|用过)|未(?:交(?:过|掉)?|施放|释放|使用)|'
                     r'(?:已经|已)(?:就绪|转好|冷却完毕)|(?:还在|在)(?:手上|手里|手中))'
                     r'(?=\s*(?:[，,；;。！？]|$))')


def unsupported_own_spell(knowledge, text):
    for match in _ASSERT.finditer(text):
        slot = match['slot']
        if slot not in knowledge.get('unknown', []):
            continue
        before = re.split(r'[。！？；;]', text[:match.start()])[-1]
        if not match['owner'] and (re.search('敌人|对手|对面|敌方|队友|对方', before) or
                any(name.casefold() in before.casefold() for name in knowledge.get('other_names', []))):
            continue
        if re.search(r'(?:如果|假如|若|除非|等到|待|先确认|确认是否|看清|无法确认|不确定)[^。；，,]*[，,]?\s*$', before):
            continue
        return match
    return None


def qualify_own_spell(text, match):
    """Keep the authored opponent, opportunity and payoff; change only its unobserved premise."""
    rhs = text[match.end():]
    condition = f"如果技能栏显示{match['slot']}已学且可用"
    if not rhs.strip(' ，,。！？；;'):
        condition += '，这一拍先把它留作后手'
    return text[:match.start()] + match['prefix'] + condition + rhs
