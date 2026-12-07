"""Verify who asked for each tool, and what reached the adapter before the sealed decision."""
import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path

from lol_coach.brief_update import is_brief
from lol_coach.coaching_knowledge import cited_knowledge
from lol_coach.decision_contract import MACRO_REVIEW, SUPPORT_LANE_REVIEW, TEAM_COORDINATION_REVIEW, quiet_personal_frame
from lol_coach.file_model_bridge import atomic_json, file_sha256
from lol_coach.reasoning_frame import digest
from lol_coach.resource_forecast import wave_timing_claim_errors
from lol_coach.round_tools import round_call
from scripts.audit_course_run import audit


def read(path):
    return json.loads(path.read_bytes())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inspect_step(folder):
    bundle, result = read(folder/'bundle.json'), read(folder/'result.json')
    frame = bundle['frame']
    task = frame['task']
    requests, seen, cited = {}, [], cited_knowledge(result['answer'], frame)
    needed = set()
    if not is_brief(frame):
        needed.add('review_personal_action' if task.get('personal_action_review') else 'compare_round_options')
        if not quiet_personal_frame(task) and (task.get('previous_plan') or task.get('macro_round_review')==MACRO_REVIEW
                or task.get('bottom_lane_review')==SUPPORT_LANE_REVIEW
                or task.get('team_coordination_review')==TEAM_COORDINATION_REVIEW):
            needed.add('review_round_plan')
    trace = result['trace']
    for event in trace:
        call = event['call']
        if event['event']=='model_request':
            packet = read(folder/'exchange/requests'/f'{call:02}.json')
            token = 'request_'+digest({'sequence':call,'request':event['request']})
            check(packet=={'request_id':token,'request':event['request']}, f'{folder.name} request {call} mismatch')
        elif event['event']=='model_response':
            packet = read(folder/'exchange/responses'/f'{call:02}.json')
            check(packet=={'request_id':token,'response':event['response']}, f'{folder.name} response {call} mismatch')
            for request in event['response'].get('tool_requests', []):
                key = (call,request['id'])
                check(key not in requests, f'{folder.name} duplicate tool ID in call {call}')
                requests[key] = request
        elif event['event'] in ('tool_results','reference_results'):
            check(event.get('origin')!='host_prefetch', 'This audit covers explicit file-adapter requests only')
            next_request = next(e for e in trace if e['event']=='model_request' and e['call']==call+1)
            packets = [json.loads(m['content']) for m in next_request['request']['messages']
                       if m['role']=='user' and m['content'].startswith('{')]
            check(any(p.get('tool_results')==event['results'] for p in packets),
                  f'{folder.name} tool output absent from following input')
            for item in event['results']:
                req = requests[(call,item['id'])]
                name, args, content = req['name'], req['arguments'], item['content']
                if name=='get_reference':
                    check(args['reference_id']==item['reference_id'] and content.get('id')==item['reference_id'].split(':',1)[1],
                          f'{folder.name} wrong reference text')
                else:
                    check(item['name']==name and content.get('frame_id')==frame['frame_id'], f'{folder.name} wrong tool/frame')
                seen.append(dict(name=name,arguments=args,call=call,request_id=item['id'],delivered_call=call+1,
                                 result_digest=digest(content)))
    names = {x['name'] for x in seen}
    reads = {x['arguments']['reference_id'] for x in seen if x['name']=='get_reference'}
    check({(x['call'],x['request_id']) for x in seen}==requests.keys() and len(seen)==len(requests),
          f'{folder.name} missing tool receipts')
    check(not needed-names and not cited-reads and reads==set(result['reference_reads']), f'{folder.name} required read missing')
    check(result['answer']==[e for e in trace if e['event']=='model_response'][-1]['response']['answer'],
          f'{folder.name} final answer does not match adapter response')
    judge = read(folder/'claim-review.json')
    check(judge['answer_sha256']==digest(result['answer']) and judge['accepted'], f'{folder.name} wrong sealed judgment')
    return dict(step=folder.name,at_seconds=frame['decision']['at_seconds'],status=result['status'],
                answer_digest=judge['answer_sha256'],archived_review_method=judge['method'],frame_id=frame['frame_id'],
                required_tools=sorted(needed),knowledge_cited=sorted(cited),knowledge_read=sorted(reads),calls=seen)


async def probe_wave(session):
    from scripts.round_review_mcp import query, round_client
    path = session/'03/bundle.json'
    bundle = read(path)
    args = {'lane':'bot','assumptions':{}}
    async with round_client(path,file_sha256(path)) as (client,protocol):
        receipt = await query(client,'compare_wave_plans',args)
    check(receipt==round_call(bundle,'compare_wave_plans',args), 'stdio receipt differs from local calculator')
    check(receipt['crash_at'] is None and receipt['next_clash_at'] is None, 'expected both arrival times unknown')
    trace = [dict(event='tool_results',results=[dict(name='compare_wave_plans',content=receipt)])]
    cases = []
    for line,expected in [('这波下路兵会在6秒后进塔。',True),('12秒后兵线就交汇。',True),
                          ('如果6秒后看到兵线进塔，再回城。',False),('只补尾刀，随后再看是否能送线进塔。',False)]:
        errors = wave_timing_claim_errors(bundle,trace,{'objective':line})
        check(bool(errors)==expected, f'wrong verdict for {line}')
        cases.append(dict(text=line,rejected=bool(errors),diagnostics=errors))
    return dict(step='03',at_seconds=bundle['frame']['decision']['at_seconds'],mcp_protocol=protocol,arguments=args,
                receipt_sha256=digest(receipt),crash_at=receipt['crash_at'],next_clash_at=receipt['next_clash_at'],cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--api-archive-prefix',required=True)
    parser.add_argument('--fresh-session',required=True)
    args = parser.parse_args()
    session = args.session
    proof = audit(session)
    check(proof['course_complete'], 'sealed course incomplete')
    meta = read(session/'manifest.json')
    check(meta['backend']=='file', 'wrong course backend')
    steps = [inspect_step(session/f'{i:02}') for i in range(1,len(meta['steps'])+1)]
    totals = Counter(x['name'] for step in steps for x in step['calls'])
    required = Counter(x for step in steps for x in step['required_tools'])
    api = {}
    for folder in sorted(session.parent.glob(args.api_archive_prefix+'*')):
        rows = []
        for f in sorted(folder.glob('[0-9][0-9]/result.json')):
            rec,bundle = read(f),read(f.with_name('bundle.json'))
            rows.append(dict(step=f.parent.name,at_seconds=bundle['frame']['decision']['at_seconds'],
                             status=rec['status'],model_calls=rec['model_calls']))
        manifest = folder/'manifest.json'
        api[folder.name] = dict(backend=read(manifest)['backend'] if manifest.exists() else 'no_manifest',steps=rows)
    doc = dict(schema='file-course-tool-acceptance/v1',source=session.name,backend=meta['backend'],
               scope='Historical tool I/O and sealed answers verified locally. Delivery of a receipt alone cannot prove its influence on a decision.',
               checked_fresh_session=args.fresh_session,
               fresh_run_files_found=(session.parent/args.fresh_session).exists(),
               fresh_cloud_responses_in_this_audit=0,new_judge_verdicts_written=0,
               formal_course=proof,steps=steps,observed_calls=dict(totals),required_tool_reads=dict(required),
               reference_citations=sum(len(s['knowledge_cited']) for s in steps),
               historical_api_attempts=api,distinct_historical_api_clocks=sorted({r['at_seconds'] for a in api.values() for r in a['steps']}),
               wave_unsupported_number_probe=asyncio.run(probe_wave(session)))
    if args.output.exists():
        check(read(args.output)==doc, 'Existing output differs. Use a new path to preserve earlier evidence.')
    else:
        atomic_json(args.output,doc)
    print(json.dumps({k:doc[k] for k in ('source','observed_calls','required_tool_reads','reference_citations',
                     'distinct_historical_api_clocks','fresh_run_files_found')},ensure_ascii=False))


if __name__=='__main__':
    main()
