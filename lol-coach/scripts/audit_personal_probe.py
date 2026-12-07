"""Inspect every chapter of an offline personal stdio probe, without generating commentary."""
import argparse
import asyncio
from collections import Counter
import json
from math import dist
from pathlib import Path
import re

from lol_coach.file_model_bridge import atomic_json, file_sha256
from lol_coach.personal_episode import refresh_identity
from lol_coach.reasoning_frame import digest
from lol_coach.relative_positions import relation_errors
from lol_coach.resource_forecast import wave_timing_claim_errors
from lol_coach.round_chain import _check_bundle
from lol_coach.round_tools import round_call


EVIDENCE_TIMES = {'sampled_at','sampled_at_seconds','position_sample_at','observed_at_seconds','available_at_seconds','at',
                  'at_seconds','sent_at_seconds','window_start_seconds','through_seconds','first_melee_born_at'}
FACT_ID = re.compile(r'"(f_[0-9a-f]{20})"')


def read(path):
    return json.loads(path.read_bytes())


def timestamps(node):
    if isinstance(node,list):
        for item in node:
            yield from timestamps(item)
    elif isinstance(node,dict):
        for key,item in node.items():
            if key in EVIDENCE_TIMES:
                for value in item if isinstance(item,list) else [item]:
                    if type(value) in (float,int):
                        yield value
            yield from timestamps(item)


def verify(condition, issue):
    if not condition:
        raise ValueError(issue)


def check_pair(frame, measurement, source, target):
    positions = []
    heroes = {h['entity_id']:h['champion'] for h in frame['lineup']}
    for index,champion in enumerate((source,target)):
        fact = frame['facts'][measurement['fact_refs'][index]]
        verify(heroes[fact['entity_id'].removeprefix('entity:')]==champion,'wrong sampled pair endpoint')
        if fact['field']=='allied_path_start_sample':
            pos,at = fact['value']['xz'],fact['observed_at_seconds']
        else:
            verify(fact['field']=='observer_visibility' and fact['value']['visible'] is True,'enemy outside team vision')
            point = fact['value']['last_observed_position']
            pos,at = point['xz'],point['sampled_at']
        verify(at==measurement['sampled_at_seconds'][index] and 0<=frame['decision']['at_seconds']-at<=1,'stale pair endpoint')
        positions.append(pos)
    verify(round(dist(*positions),1)==measurement['sampled_gap_world_units'],'sampled pair distance mismatch')


def inspect(folder, step, selection, subject):
    path, evidence = folder/'bundle.json', folder/'evidence.json'
    bundle = read(path)
    frame = _check_bundle(bundle)
    receipts = read(evidence)
    d = frame['decision']
    owner,team,at = d['player_entity_id'],d['observer_team_id'],d['at_seconds']
    verify(file_sha256(path)==step['input_sha256'] and step['frame_id']==frame['frame_id']
           and frame['decision']['at_seconds']==step['at_seconds']==selection['at'], 'frozen frame mismatch')
    verify(bundle['audit']['source_replay_sha256']==subject['replay_sha256']==step['source_sha256']
           and bundle['audit']['verified_subject']==subject, 'subject provenance mismatch')
    brief = selection['review_mode']=='brief_update'
    expected = {'review_personal_action'} if brief else {'review_personal_action','enemy_sightings','review_round_plan','compare_round_options'}
    verify(expected==receipts.keys() and step['direct_equals_mcp'] and step['rejected_overrides']==2
           and step['status']=='evidence_only','incomplete stdio probe')
    receipts_info = {}
    for name,r in receipts.items():
        verify(r==round_call(bundle,name,{}), 'MCP/direct mismatch '+name)
        verify(r['frame_id']==frame['frame_id'] and r.get('actor_id',owner)==r.get('player_entity_id',owner)==owner
               and r.get('observer_team_id',team)==team and r.get('at_seconds',at)==at, 'scope mismatch '+name)
        facts = set(FACT_ID.findall(json.dumps(r,ensure_ascii=False)))
        verify(facts<=frame['facts'].keys(), 'receipt references an unknown fact')
        times = list(timestamps(r))
        verify(all(0<=t<=at for t in times),'future/invalid evidence timestamp')
        receipts_info[name] = dict(digest=digest(r),linked_facts=len(facts),observed_clock_fields_checked=len(times),
                                   maximum_observation_clock=max(times,default=None))
    pers = receipts['review_personal_action']['decision_grounding']['perspective']
    verify(pers['actor']==owner and pers['team']==subject['local_team_id']==team and pers['champion']==subject['local_champion']
           and any(h['assigned_role']==pers['assigned_role'] and h['champion']==pers['champion'] and h['team_id']==team
                   for h in subject['roster']), 'role or local player mismatch')
    verify(all(s['entity_id']==owner for s in receipts['review_personal_action'].get('samples',{}).values()),
           'movement samples belong to another actor')
    window = receipts['review_personal_action']['decision_grounding']['relative_positions'].get('bottom_lane_follow')
    pairs = 0
    if window:
        check_pair(frame,window['self_to_partner'],pers['champion'],window['partner'])
        pairs += 1
        for enemy in window['targets']:
            check_pair(frame,enemy['self_to_target'],pers['champion'],enemy['champion'])
            check_pair(frame,enemy['partner_to_target'],window['partner'],enemy['champion'])
            pairs += 2
    seen = receipts.get('enemy_sightings',{}).get('opponents',[])
    hidden_history = [s for s in seen if s['visible'] is False and s.get('last_observed_path_start')]
    verify(all(s['last_observed_path_start']['sampled_at']<at for s in hidden_history), 'hidden opponent presented as current')
    verify(all(s['entity_id'] in {x['entity_id'] for x in frame['lineup'] if x['relation']=='enemy'} for s in seen),
           'sightings assigned to wrong team')
    compare = receipts.get('compare_round_options')
    return dict(step=folder.name,at=at,mode=selection['review_mode'],trigger=selection['selection_reason'],
                frame_id=frame['frame_id'],bundle_file=path.name,evidence_file=evidence.name,evidence_sha256=file_sha256(evidence),
                input_facts=len(frame['facts']),raw_max_observed=max(x['observed_at_seconds'] for x in frame['facts'].values()),
                tool_receipts=receipts_info,scope_overrides_rejected=step['rejected_overrides'],protocol=step['mcp_protocol'],
                same_target_distances_checked_from_source_points=pairs,
                role=pers['assigned_role'],frame_unknowns=frame['unknowns'],comparison_unknowns=compare['unknowns'] if compare else None,
                actual_arrival=compare['actual_arrival'] if compare else None,hidden_with_history=len(hidden_history),
                unknown_visibility=sum(x['visible'] is None for x in seen))


async def controls(folder):
    from scripts.round_review_mcp import query,round_client
    path=folder/'bundle.json'
    bundle=read(path)
    frame=bundle['frame']
    async with round_client(path,file_sha256(path)) as (client,protocol):
        tools={}
        for name,args in [('compare_wave_plans',{'lane':'bot','assumptions':{}}),
                          ('estimate_camp_exit',{'camp':'gromp','assumptions':{}}),
                          ('get_ability_parameters',{'champion':'Pantheon','slot':'R'})]:
            receipt = await query(client,name,args)
            verify(receipt==round_call(bundle,name,args) and receipt['frame_id']==frame['frame_id'],'control receipt mismatch')
            tools[name]=receipt
    w=tools['compare_wave_plans']
    trace=[dict(event='tool_results',results=[dict(name='compare_wave_plans',content=w)])]
    lines=[('这波下路兵会在6秒后进塔。',True),('如果速推这波兵6秒后一定进塔。',True),('12秒后兵线就交汇。',True),
           ('如果6秒后看到兵线进塔，再回城。',False),('只补尾刀，随后再看是否能送线进塔。',False)]
    verdicts=[]
    for line,expected in lines:
        diagnostics=wave_timing_claim_errors(bundle,trace,{'objective':line})
        verify(bool(diagnostics)==expected,'wave control mismatch '+line)
        verdicts.append(dict(text=line,rejected=bool(diagnostics),diagnostics=diagnostics))
    camp=tools['estimate_camp_exit']
    verify(camp['remaining_seconds_if_dps_held'] is None and camp['hp_fraction_on_finish_if_uninterrupted'] is None,
           'unsupported camp prediction returned')
    # Rehash the altered frame. The time check must reject it independently of its fingerprint.
    frame['facts'][next(iter(frame['facts']))]['available_at_seconds']=frame['decision']['at_seconds']+1
    altered=refresh_identity(bundle)
    try:
        _check_bundle(altered)
    except ValueError as exc:
        verify(str(exc)=='future_or_invalid_fact_time','future control rejected for the wrong reason')
    else:
        raise ValueError('future fact available after the pause accepted')
    return dict(step=folder.name,protocol=protocol,receipt_digests={k:digest(v) for k,v in tools.items()},
                crash_at=w['crash_at'],next_clash_at=w['next_clash_at'],wave_sentence_checks=verdicts,
                camp_finish_hp=None,camp_remaining_seconds=None,ability_static_range=tools['get_ability_parameters']['reviewed_range'],
                ability_rank=tools['get_ability_parameters']['personal_rank_parameters'],one_second_future_availability_rejected=True)


def opposite_control(session, rows):
    for row in rows:
        folder=session/row['step']
        scene=read(folder/'evidence.json')['review_personal_action']['decision_grounding']['relative_positions']
        frame=read(folder/'bundle.json')['frame']
        for direction in ('北','南','东','西'):
            assertion=f'停止向{direction}深入。'
            found=relation_errors('$.objective',assertion,frame,scene)
            if found:
                protective=f'别向{direction}深入，能操作就重新点地。'
                verify(not relation_errors('$.objective',protective,frame,scene),'new movement action rejected')
                return dict(step=row['step'],at=row['at'],evidence=scene['movement_evidence'],command=scene['command'],
                            contradicted_assertion=assertion,diagnostics=found,allowed_instruction=protective)
    raise ValueError('no independently observed motion suitable for the control')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    parser.add_argument('sequence',type=Path)
    parser.add_argument('--previous-course',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    manifest=read(args.session/'manifest.json')
    sequence=read(args.sequence)
    subject=manifest['verified_subject']
    verify(manifest['backend']=='probe' and manifest['perspective']=='personal' and sequence['source_sha256']==subject['replay_sha256'],
           'wrong probe or subject')
    verify(len(manifest['steps'])==manifest['planned_stops']==len(sequence['selections']),'missing planned stops')
    rows=[inspect(args.session/f'{i:02}',step,s,subject) for i,(step,s) in enumerate(zip(manifest['steps'],sequence['selections']),1)]
    prior={x['at_seconds'] for x in read(args.previous_course/'manifest.json')['steps']}
    distinct={r['at'] for r in rows}-prior
    counts=Counter(name for r in rows for name in r['tool_receipts'])
    result=dict(schema='personal-stdio-probe-audit/v1',session=args.session.name,sequence_sha256=file_sha256(args.sequence),
                manifest_sha256=file_sha256(args.session/'manifest.json'),scope='Fresh offline tool run. No new model answers or lessons.',
                evidence_timestamp_keys=sorted(EVIDENCE_TIMES),modes=dict(Counter(r['mode'] for r in rows)),
                source_sha256=subject['replay_sha256'],same_match_log_sha256=subject['log_sha256'],
                tool_calls=dict(counts),new_clocks_beyond_previous_course=len(distinct),total_facts=sum(r['input_facts'] for r in rows),
                receipt_observation_timestamps=sum(x['observed_clock_fields_checked'] for r in rows for x in r['tool_receipts'].values()),
                same_target_chapters=sum(bool(r['same_target_distances_checked_from_source_points']) for r in rows),
                same_target_distances_checked=sum(r['same_target_distances_checked_from_source_points'] for r in rows),
                rejected_scope_overrides=sum(r['scope_overrides_rejected'] for r in rows),errors=[],future_observation_count=0,
                controls=asyncio.run(controls(args.session/next(r['step'] for r in rows if r['at'] in distinct))),
                movement_control=opposite_control(args.session,rows),steps=rows)
    if args.output.exists():
        verify(read(args.output)==result,'Existing audit differs. Use a separate output.')
    else:
        atomic_json(args.output,result)
    print(json.dumps({k:result[k] for k in ('modes','tool_calls','new_clocks_beyond_previous_course','total_facts',
                     'receipt_observation_timestamps','rejected_scope_overrides','future_observation_count')},ensure_ascii=False))


if __name__=='__main__':
    main()
