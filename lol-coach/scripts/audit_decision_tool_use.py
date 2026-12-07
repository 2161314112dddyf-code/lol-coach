"""Replay archived teaching drafts against two local grounding contracts, without a model."""
import argparse
import asyncio
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile

from lol_coach.brief_update import is_brief
from lol_coach.decision_grounding import RESOURCE_LANDMARK_VERSION, VERSION, grounding_errors
from lol_coach.file_model_bridge import atomic_json
from lol_coach.jungle_departure import CAMP_CLOCK_VERSION
from lol_coach.personal_episode import refresh_identity
from lol_coach.reasoning_frame import digest
from lol_coach.review_wire import compact_personal_receipt
from lol_coach.round_chain import _check_bundle
from lol_coach.round_tools import round_call
from lol_coach.scoped_coaching import clauses
from lol_coach.teaching_evidence import EVIDENCE_VERSION


DEFAULT = Path('data/private')
PREFIX = 'deepseek-release-release-1202-'


def read(path):
    return json.loads(path.read_bytes())


def prospective(bundle, enabled):
    # Copy only the modified containers. Sealed answers and on-disk files are never rewritten.
    frame = bundle['frame']
    task = dict(frame['task'], personal_grounding=VERSION, resource_landmark_version=RESOURCE_LANDMARK_VERSION,
                camp_clock_version=CAMP_CLOCK_VERSION)
    task.pop('teaching_evidence_version', None)
    if enabled:
        task['teaching_evidence_version'] = EVIDENCE_VERSION
    return refresh_identity({**bundle, 'frame':{**frame, 'task':task}})


def trace_use(trace):
    advertised, asked, delivered, host, present = set(), Counter(), Counter(), Counter(), set()
    prefetch, passed_to_adapter = [], []
    first_request = True
    requests = {}
    for event in trace:
        if event['event'] == 'model_request':
            advertised.update(tool['function']['name'] for tool in event['request']['tools'])
            if first_request:
                first_request = False
                packets = [json.loads(m['content']) for m in event['request']['messages']
                           if m['role']=='user' and m['content'].startswith('{')]
                for item in prefetch:
                    if any(p == item['content'] or item in p.get('tool_results',[]) for p in packets):
                        passed_to_adapter.append(item['name'])
        elif event['event'] == 'model_response':
            for item in event['response'].get('tool_requests', []):
                asked[item['name']] += 1
                requests[item['id']] = item['name']
        elif event['event'] in ('tool_results','reference_results'):
            for item in event['results']:
                if event.get('origin') == 'host_prefetch':
                    name = item['name']
                    prefetch.append(item)
                    host[name] += 1
                    if name == 'review_personal_action':
                        present.update(item['content'].get('decision_grounding',{}))
                else:
                    name = requests[item['id']]
                    if item.get('name', name) != name:
                        raise ValueError('tool result does not match the request')
                    delivered[name] += 1
    return dict(advertised=sorted(advertised), model_requested=dict(asked), model_received=dict(delivered),
                host_prefetched=dict(host), prefetch_in_first_model_input=passed_to_adapter,
                original_grounding_fields=sorted(present))


def strings(node, keys=()):
    if isinstance(node, str):
        yield keys, node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in ('facts_used','value','reference_refs','fact_refs'):
                yield from strings(v, (*keys,k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from strings(v, (*keys,i))


def json_path(keys):
    return '$' + ''.join(f'[{k}]' if isinstance(k,int) else '.'+k for k in keys)


def at_field(answer, keys, text, frame):
    modified = deepcopy(answer)
    parent = modified
    for k in keys[:-1]:
        parent = parent[k]
    parent[keys[-1]] = text
    return {e['message'] for e in grounding_errors(modified,frame) if e['path']==json_path(keys)}


def check_quote(answer, frame, quote, paths, errors):
    """Attribute only a diagnostic already present on the real, unedited field."""
    levels = dict(exact_quote=[], enclosing_sentence=[], same_field_only=[])
    for keys, field in paths:
        original = {e['message'] for e in errors if e['path']==json_path(keys)}
        if not original:
            continue
        neutral = at_field(answer, keys, '先核对当前可见情况。', frame)
        by_quote = original & (at_field(answer,keys,quote,frame) - neutral)
        for issue in sorted(by_quote):
            levels['exact_quote'].append(dict(path=json_path(keys), message=issue))
        by_sentence = set()
        for _,_,sentence in clauses(field):
            if quote in sentence and sentence != quote:
                by_sentence.update(original & (at_field(answer,keys,sentence,frame)-neutral))
        for issue in sorted(by_sentence-by_quote):
            levels['enclosing_sentence'].append(dict(path=json_path(keys), message=issue))
        for issue in sorted(original - by_quote - by_sentence):
            levels['same_field_only'].append(dict(path=json_path(keys), message=issue))
    return levels


def inspect(directory, review_path):
    bundle, result, review = read(directory/'bundle.json'), read(directory/'result.json'), read(review_path)
    frame = _check_bundle(bundle)
    if (review['frame_id'], review['run'], review['status'], review['step']) != (
            frame['frame_id'], directory.parent.name, result['status'], int(directory.name)):
        raise ValueError(f'{directory}: archive or rating mismatch')
    drafts = [(e['call'],e['response']['answer']) for e in result['trace'] if e['event']=='model_response'
              and isinstance(e['response'].get('answer'),dict)]
    row = dict(stop=directory.name, frame_id=frame['frame_id'], original_status=result['status'],
               mode='brief' if is_brief(frame) else 'full', tools=trace_use(result['trace']))
    if not drafts:
        if review['answers'] or result['status']=='completed':
            raise ValueError(f'{directory}: missing final draft')
        return dict(row, judgment='no_readable_draft')
    call, answer = drafts[-1]
    rating = review['answers']['last']
    quote = rating['quote']
    if (digest(answer)!=rating['sha'] or call!=rating['call'] or result['answer']!=answer
            or rating['judgment'] not in ('error','uncertain','pass')
            or quote not in json.dumps(answer,ensure_ascii=False)
            or any(fid not in frame['facts'] for fid in rating['facts'])):
        raise ValueError(f'{directory}: final draft does not match judgment')
    row.update(judgment=rating['judgment'], quote=quote, final_sha256=rating['sha'])
    paths = [(keys, text) for keys,text in strings(answer) if quote and quote in text]
    for label, enable in [('before',False),('after',True)]:
        view = prospective(bundle,enable)['frame']
        errors = grounding_errors(answer,view)
        checked = check_quote(answer,view,quote,paths,errors) if rating['judgment']=='error' else {}
        row[label] = dict(errors=errors, quoted_issue=checked)
    return row


def summarize(rows):
    counters = defaultdict(Counter)
    for row in rows:
        verdict = row['judgment']
        counters['finished_modes'][row['mode']] += 1
        counters['judgments'][verdict] += 1
        if row['original_status']=='completed':
            counters['originally_accepted'][verdict] += 1
        for category, values in row['tools'].items():
            counters[category+'_'+row['mode']].update(values)
        if verdict=='no_readable_draft':
            continue
        for label in ('before','after'):
            check = row[label]
            if check['errors']:
                counters[label+'_any_diagnostic'][verdict] += 1
            if verdict=='error':
                level = next((k for k,v in check['quoted_issue'].items() if v),'none')
                counters[label+'_quoted_issue'][level] += 1
                if row['original_status']=='completed':
                    counters[label+'_accepted_error_quoted_issue'][level] += 1
        if not row['before']['errors'] and row['after']['errors']:
            counters['newly_flagged_cards'][verdict] += 1
    return dict(sorted(counters.items()))


async def stdio_probes(private):
    from scripts.round_review_mcp import query, round_client
    probes = []
    for step, name, args in [
            ('06','review_personal_action',{}), ('09','review_personal_action',{}),
            ('33','review_personal_action',{}), ('07','compare_wave_plans',{'lane':'mid','assumptions':{}})]:
        orig = read(private/'reasoning_sessions'/(PREFIX+'a')/step/'bundle.json')
        _check_bundle(orig)
        bundle = prospective(orig,True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'bundle.json'
            atomic_json(path,bundle)
            async with round_client(path,hashlib.sha256(path.read_bytes()).hexdigest()) as (client,protocol):
                receipt = await query(client,name,args)
        if receipt != round_call(bundle,name,args) or receipt.get('frame_id')!=bundle['frame']['frame_id']:
            raise ValueError(f'MCP diverged from the local tool at stop {step}: {name}')
        projection = compact_personal_receipt(dict(name=name,content=receipt),bundle['frame']['facts'],bundle['frame'])
        if name=='review_personal_action' and projection['content']['decision_grounding'] != receipt['decision_grounding']:
            raise ValueError('wire projection changed decision grounding')
        probes.append(dict(stop=step,tool=name,protocol=protocol,receipt_sha256=digest(receipt),
                           frame_id=receipt['frame_id'],grounding_fields=sorted(receipt.get('decision_grounding',{}))))
    return probes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private',type=Path,default=DEFAULT)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--stdio',action='store_true',help='also exercise the local stdio server (requires mcp)')
    args = parser.parse_args()
    batches = {}
    for key in ('a','d','f'):
        session = args.private/'reasoning_sessions'/(PREFIX+key)
        ratings = args.private/'red-full-class-20261125'/(session.name+'-semantic')
        dirs = sorted(path.parent for path in session.glob('[0-9][0-9]/result.json'))
        if not dirs or {p.name for p in dirs}!={p.stem for p in ratings.glob('[0-9][0-9].json')}:
            raise ValueError(f'{session}: need one rating per finished stop')
        rows = [inspect(p,ratings/(p.name+'.json')) for p in dirs]
        batches[key] = dict(summary=summarize(rows),stops=rows)
    probes = asyncio.run(stdio_probes(args.private)) if args.stdio else []
    report = dict(schema='decision-tool-use-audit/v1',
        replay_scope='Local grounding diagnostics over the same frozen stimuli and last drafts; no new model answers.',
        common_flags=dict(personal_grounding=VERSION,resource_landmark_version=RESOURCE_LANDMARK_VERSION,
                          camp_clock_version=CAMP_CLOCK_VERSION), after_flag=EVIDENCE_VERSION,
        batches=batches,stdio_probes=probes)
    if args.output.exists():
        if read(args.output) != report:
            parser.error('Existing output differs. Select a new --output path to keep both measurements.')
    else:
        atomic_json(args.output,report)
    for key,batch in batches.items():
        print(key,json.dumps(batch['summary'],ensure_ascii=False))
    print('stdio_probes',len(probes))


if __name__=='__main__':
    main()
