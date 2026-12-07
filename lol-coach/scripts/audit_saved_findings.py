"""Measure which independently identified mistakes can be isolated using the frozen game facts."""
import argparse
from collections import Counter
import json
from pathlib import Path

from lol_coach.file_model_bridge import atomic_json
from lol_coach.prose_revision import _field_path, _sentences
from lol_coach.scoped_coaching import acceptable_edit, clauses, conflict_remains, focus, request_sentence
from lol_coach.reasoning_frame import digest
from scripts.audit_course_ratings import audit


def measure(session,ratings):
    scores=audit(session,ratings)
    rows=[]
    for entry in sorted(ratings.glob('[0-9][0-9].json')):
        rating=json.loads(entry.read_bytes())
        final=rating['answers'].get('last')
        if not final or final['judgment']!='error':
            continue
        folder=session/entry.stem
        frame=json.loads((folder/'bundle.json').read_bytes())['frame']
        result=json.loads((folder/'result.json').read_bytes())
        card=next(ev['response']['answer'] for ev in reversed(result['trace']) if ev['event']=='model_response'
                  and ev['call']==final['call'] and 'answer' in ev['response'])
        seen=set()
        found=[]
        for path,field in _sentences(card):
            for _,_,text in clauses(field):
                if final['quote'] not in text or text in seen:
                    continue
                selected=focus(frame,text,mistake=True)
                if selected:
                    found.append(dict(field=_field_path(path),topic=selected.topic,payload=selected.packet(text)))
                    seen.add(text)
        rows.append(dict(step=rating['step'],answer_sha256=final['sha'],scoped=(len(found)==1),
                         evidence=found if len(found)==1 else []))
    return dict(prior_readings=scores,known_errors=len(rows),isolated=sum(r['scoped'] for r in rows),
                topics=dict(Counter(r['evidence'][0]['topic'] for r in rows if r['scoped'])),
                http_requests=0,rows=rows)


def correct_verified(session,reading,directory,retry=False):
    from lol_coach.model_api import ModelAPI
    directory.mkdir(parents=True,exist_ok=True)
    client=ModelAPI.from_env()
    for row in reading['rows']:
        if not row['scoped']:
            continue
        step=row['step']
        found=row['evidence'][0]
        packet=found['payload']
        chapter=session/f'{step:02}'
        frame=json.loads((chapter/'bundle.json').read_bytes())['frame']
        selected=focus(frame,packet['sentence'],mistake=True)
        if selected is None or selected.packet(packet['sentence'])!=packet:
            raise ValueError('错句与冻结证据已改变。')
        binding=digest([row['answer_sha256'],found])
        path=directory/f'{step:02}.json'
        if path.exists():
            old=json.loads(path.read_bytes())
            if old['binding']!=binding:
                raise ValueError('同名纠错回执来自另一张讲义。')
            if not retry or not (old.get('error') or old.get('previous_conflict_detected')):
                continue
            path=directory/f'{step:02}-retry.json'
            if path.exists():
                if json.loads(path.read_bytes())['binding']!=binding:
                    raise ValueError('重试回执与原句不对应。')
                continue
        usage=[]
        receipt=dict(step=step,binding=binding,payload=packet,whole_card_reviewed=False,reported_usage=usage)
        try:
            replacement=request_sentence(client,selected,packet['sentence'],usage=usage)
            receipt.update(replacement=replacement,previous_conflict_detected=conflict_remains(frame,replacement))
        except ValueError as error:
            receipt['error']=str(error)
        atomic_json(path,receipt)
        print(f'{step:02} 完成逐句请求',flush=True)


def settle(session,reading,directory):
    rows=[]
    for row in reading['rows']:
        if not row['scoped']:
            continue
        step=row['step']
        found=row['evidence'][0]
        frame=json.loads((session/f'{step:02}'/'bundle.json').read_bytes())['frame']
        packet=found['payload']
        selected=focus(frame,packet['sentence'],mistake=True)
        if not selected or selected.packet(packet['sentence'])!=packet:
            raise ValueError('必要事实已改变。')
        path=directory/f'{step:02}-retry.json'
        if not path.exists():
            path=directory/f'{step:02}.json'
        attempt=json.loads(path.read_bytes())
        if (attempt['binding']!=digest([row['answer_sha256'],found]) or attempt['payload']!=packet
                or attempt['step']!=step):
            raise ValueError('回执与被纠正的原句不符。')
        text=attempt.get('replacement')
        take=text and acceptable_edit(frame,selected,packet['sentence'],text)
        rows.append(dict(step=step,source_receipt=path.name,source_sha256=digest(attempt),
                         method='model_scoped' if take else 'local_fact_explanation',
                         correction=text if take else selected.local_explanation(),whole_card_reviewed=False))
    return dict(http_requests=0,methods=dict(Counter(r['method'] for r in rows)),rows=rows)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('session',type=Path)
    p.add_argument('ratings',type=Path)
    p.add_argument('--output',type=Path,required=True)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--correct-to',type=Path,help='Send only the isolated mistake and its necessary facts, retaining each response locally')
    mode.add_argument('--settle-from',type=Path,help='Check saved replies and write final sentence corrections entirely offline')
    p.add_argument('--settled-output',type=Path,help='Save a new version when the local acceptance checks change')
    p.add_argument('--retry-rejected',action='store_true',help='Retry the exact same minimal input once after a rejected response')
    a=p.parse_args()
    result=measure(a.session,a.ratings)
    if a.output.exists():
        if json.loads(a.output.read_bytes())!=result:
            p.error('已有本机检查来自另一份输入或另一套事实选择规则。')
    else:
        atomic_json(a.output,result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=False))
    if a.correct_to:
        correct_verified(a.session,result,a.correct_to,a.retry_rejected)
    if a.settle_from:
        final=settle(a.session,result,a.settle_from)
        target=a.settled_output or a.settle_from/'resolved.json'
        if not target.exists():
            atomic_json(target,final)
        elif json.loads(target.read_bytes())!=final:
            p.error('已完成的逐句核对与当前资料不同。')
        print(json.dumps(final['methods'],ensure_ascii=False))
