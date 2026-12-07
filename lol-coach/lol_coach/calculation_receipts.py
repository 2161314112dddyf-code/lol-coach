"""Bind damage numbers to actual tool calls; prose entailment needs separate review."""
from copy import deepcopy
import re
from .reasoning_frame import digest, number


def damage_receipts(bundle, result):
    queries, receipts = {}, []
    for event in result['trace']:
        if event['event']=='model_response':
            for query in event['response'].get('tool_requests',[]):
                queries[query['id']] = query
        if event['event']!='tool_results':
            continue
        for output in event['results']:
            if output.get('name')!='calculate_ability_damage':
                continue
            query=queries.get(output['id'])
            value=output['content']
            if (not query or query['name']!=output['name']
                    or value['frame_id']!=bundle['frame']['frame_id']
                    or value['target_id']!=query['arguments']['target_id']
                    or value['assumptions']!=query['arguments']['assumptions']
                    or value['hits']!=query['arguments']['hits']):
                raise ValueError('damage receipt does not match the frozen query')
            runes=value.get('rune_damage') or {}
            health=query['arguments']['assumptions'].get('shield_scenario',{}).get('health_before')
            loss=runes.get('conditional_hp_loss_interval')
            remaining=None
            if number(health) and isinstance(loss,list) and len(loss)==2 and all(number(x) for x in loss):
                remaining=[max(0,health-loss[1]),max(0,health-loss[0])]
            receipts.append(dict(query=deepcopy(query),result_sha256=digest(value),
                frame_id=value['frame_id'],target=value.get('target'),
                conditional_damage_interval=runes.get('after_resistance_total_interval'),
                conditional_health_loss_interval=loss,conditional_health_remaining_interval=remaining,
                cast_sequence=value.get('cast_sequence'),conditions=value.get('conditions',[]),
                meaning='所选命中与假设下的计算；不证明实际命中、技能可用或击杀。'))
    return receipts


_FORECAST = re.compile(
    r'(?:能打出|可打出|预计(?:能)?(?:造成|打出)|能造成|可造成|会造成)\s*(?:约|大约)?'
    r'(\d+(?:\.\d+)?)\s*(?:[～~—–至到-]\s*(\d+(?:\.\d+)?))?\s*点?(?:总)?伤害')


def damage_claim_errors(bundle, trace, answer):
    """Check explicit numerical forecasts of spell damage against the same scenario."""
    from .decision_grounding import _coaching_lines
    from .teaching_evidence import hero_pattern

    receipts = None
    errors = []
    for path, line in _coaching_lines(answer):
        for clause in re.split('[。；;！？]', line):
            for claim in _FORECAST.finditer(clause):
                player = next(h['champion'] for h in bundle['frame']['lineup']
                              if h['entity_id'] == bundle['frame']['decision']['player_entity_id'])
                if not re.search(r'(?:本人|你|自己|' + hero_pattern(player) +
                                 r')\s*(?:的|用|这一套|这套|这一发|这一轮|这次|这发)?\s*(?:[QWER]|连招|技能)', clause, re.I):
                    continue
                if receipts is None:
                    receipts = damage_receipts(bundle, {'trace': trace})
                targets = [h['champion'] for h in bundle['frame']['lineup']
                           if h['relation'] == 'enemy' and re.search(hero_pattern(h['champion']), clause, re.I)]
                slots = list(''.join(re.findall(r'(?<![A-Za-z])[QWER]+(?![A-Za-z])', clause)))
                matches = [r for r in receipts if targets == [r['target']] and
                           [hit['slot'] for hit in r['query']['arguments']['hits']] == slots]
                values = [claim[1], claim[2] or claim[1]]
                bounds = matches[0]['conditional_damage_interval'] if len(matches) == 1 else None
                if (bounds and len(bounds) == 2 and all(
                        abs(float(v) - b) <= 0.5 * 10**-len(v.partition('.')[2]) + 1e-8
                        for v, b in zip(values, bounds))
                        and re.search(r'若|如果|假设|该算例|此算例|这组假设', clause)):
                    continue
                errors.append(dict(path=path, message='明确报预计伤害时，用本帧 calculate_ability_damage 的目标、命中次序和含已建模符文的区间，注明是假设算例。也可只讲出手条件，让工具表呈现数值。'))
    return errors


def render_damage_receipts(receipts):
    if not receipts:
        return ''
    lines=['','## 本次工具的条件算例','',
           '以下数值由查询回执生成；血盾、抗性和命中假设仅对该算例成立，不是实际扣血。','',
           '| 对象与命中 | 含已建模符文的伤害区间 | 条件下剩余生命 |',
           '| --- | --- | --- |']
    def fmt(values):
        if values is None: return '未知'
        return '～'.join(f'{v:.2f}' for v in values)
    for receipt in receipts:
        hits=' + '.join(h['slot']+'.'+h['component'] for h in receipt['query']['arguments']['hits'])
        lines.append(f"| {receipt['target']} · {hits} | {fmt(receipt['conditional_damage_interval'])} | "
                     f"{fmt(receipt['conditional_health_remaining_interval'])} |")
    return '\n'.join(lines)+'\n'
