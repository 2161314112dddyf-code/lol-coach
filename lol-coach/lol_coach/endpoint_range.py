"""Qualify spell-range forecasts using the player's order and an opponent's sampled position."""
import re

from .reasoning_frame import digest, number
from .relative_positions import champion_aliases
from .review_observations import make_trigger_explicit


_ENDPOINT=re.compile(r'(?:本人|你)?走(?:到|完)(?:当前|原|最后一条)?指令(?:终点|落点)(?:就(?:会)?进入|已在|就在)'
                     r'(?P<target>[A-Za-z\u3400-\u9fff]{1,16}?)(?:的)?(?:大招|R)?(?:范围|射程)(?:内)?',re.I)
_STATIONARY=re.compile(r'(?:若|如果|假设|只有|只要)[^。；;]{0,30}(?:停在(?:原|采样|样)点|留在(?:原位|采样点|样点)|保持原位|不移动|不动)')


def range_witness(bundle,scene):
    frame=bundle['frame']
    patch='.'.join(str(frame['decision'].get('build','')).split('.')[:2])
    ref_id=frame['task'].get('external_data_reference')
    meta=frame.get('references',{}).get(ref_id) or {}
    data=bundle.get('reference_library',{}).get(ref_id) or {}
    catalog={}
    if (data and meta.get('kind')=='versioned_external_data' and meta.get('patch')==patch==data.get('patch')
            and data.get('snapshot_id')==meta.get('snapshot_id') and meta.get('content_sha256')==digest(data)):
        catalog=data.get('champions',{})
    at=frame['decision']['at_seconds']
    result={}
    for row in (scene.get('relative_positions') or {}).get('own_to_hero',[]):
        sample=row.get('sampled_at',[])
        gap=(row.get('command_gap_if_target_stays') or {}).get('endpoint_gap')
        if row.get('relation')!='enemy' or not number(gap) or len(sample)!=2 or not all(0<=at-t<=1 for t in sample):
            continue
        name=row['champion']
        ranks=(catalog.get(name,{}).get('abilities',{}).get('R') or {}).get('range_by_rank',[])
        reach=(ranks[0] if ranks and all(number(r) and r==ranks[0] and 0<r<10000 for r in ranks) else None)
        result[name]=dict(gap=gap,reach=reach)
    return result


def forecast_sentences(witness,name):
    hero=next((h for h in witness['heroes'].values() if h['name']==name and h['side']=='enemy'),None)
    if not hero:
        return []
    fact=witness.get('endpoint_ranges',{}).get(name,{})
    label=hero['chinese']
    if fact.get('gap') is None:
        return [f'靠过去之前，先确认{label}的位置和技能范围。']
    sentences=[(f"如果{label}留在采样点，你按原指令走到终点时，离{label}约{fact['gap']:g}码。"
                if witness.get('option_outcomes',19)>=19 else
                f"如果{label}留在采样点，你走完整条指令后和{label}的两个位置约相距{fact['gap']:g}码。")]
    if fact.get('reach') is not None:
        sentences.append(f"这个版本给{label}R标注的距离是{fact['reach']:g}码。")
    return sentences


def forecast_edits(witness, lines):
    changes={}
    for entry in lines.values():
        field,text=entry['field'],entry['text']
        if '.preconditions[' in field:
            clarified=make_trigger_explicit(witness,field,text)
            if clarified!=text:
                changes[field]=dict(value=clarified,reason='把备选方案所需的突进和技能状态明确写成下一眼要确认的条件。')
        def forecast(match):
            prefix=re.split(r'[。；;！？\n]',text[:match.start()])[-1]
            target=match['target']
            if target in ('他','她','其','对方'):
                if not re.search(r'大招|(?<![A-Za-z])R(?![A-Za-z])',prefix,re.I):
                    return match[0]
                actors=[h for h in witness['heroes'].values() if h['side']=='enemy' and
                        any(n.casefold() in prefix.casefold() for n in champion_aliases(h['name']))]
            else:
                if not re.search(r'大招|R(?:范围|射程)',match[0],re.I):
                    return match[0]
                actors=[h for h in witness['heroes'].values() if h['side']=='enemy' and
                        any(n.casefold()==target.casefold() for n in champion_aliases(h['name']))]
            if len(actors)!=1:
                return match[0]
            name=actors[0]['name']
            stationary=_STATIONARY.search(prefix)
            if stationary and (witness.get('option_outcomes',19)<19 or
                               any(n.casefold() in stationary[0].casefold() for n in champion_aliases(name))):
                return match[0]
            sentences=forecast_sentences(witness,name)
            reach=witness.get('endpoint_ranges',{}).get(name,{}).get('reach')
            if (witness.get('option_outcomes',19)>=19 and len(sentences)>1 and reach is not None and
                    re.search(r'(?:大招|R)\s*(?:是|约|标注)?\s*'+re.escape(f'{reach:g}')+r'\s*码',prefix,re.I)):
                sentences=sentences[:1]
            return ''.join(sentences).rstrip('。')
        corrected=_ENDPOINT.sub(forecast,text)
        if corrected!=text:
            changes[field]=dict(value=corrected,reason='终点间距以对手留在采样点为前提。版本技能距离和对方随后是否移动分别核对。')
    return changes


def checked_forecast_sentence(witness, quote):
    if '留在采样点' not in quote and '这个版本给' not in quote:
        return False
    return any(quote in forecast_sentences(witness,name) for name in witness.get('endpoint_ranges',{}))


def sealed_forecast_findings(bundle,lines):
    if not any(_ENDPOINT.search(r['text']) or '.preconditions[' in r['field'] and '关键技能没就绪' in r['text']
               for r in lines.values()):
        return {}
    from .claim_witness import freeze
    from .decision_grounding import decision_grounding
    scene=decision_grounding(bundle['frame'])
    witness=freeze(bundle['frame'],scene)
    witness['endpoint_ranges']=range_witness(bundle,scene)
    return {field:fix['reason'] for field,fix in forecast_edits(witness,lines).items()}
