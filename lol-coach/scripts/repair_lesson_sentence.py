"""Correct one locally identified mistake without transmitting the handout or tool receipts."""
import argparse
import json
from pathlib import Path

from lol_coach.file_model_bridge import atomic_json
from lol_coach.model_api import ModelAPI
from lol_coach.prose_revision import _field_path, _sentences
from lol_coach.reasoning_frame import digest
from lol_coach.scoped_coaching import acceptable_edit, clauses, focus, resolve_edit, usable_reply, request_sentence


def select_answer(result, candidate_call):
    if candidate_call is None:
        return result['answer']
    trace = result.get('trace',[])
    if any(e['event'] in ('local_editor_revision','scoped_sentence_edit') and e['call']==candidate_call for e in trace):
        raise ValueError('此轮是修订，无法作为作者原始答卷。')
    candidates = [e['response']['answer'] for e in trace if e['event']=='model_response'
                  and e['call']==candidate_call and isinstance(e['response'].get('answer'),dict)]
    if len(candidates)!=1:
        raise ValueError('该轮没有唯一的作者答卷。')
    return candidates[0]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('chapter',type=Path)
    parser.add_argument('--field',required=True)
    parser.add_argument('--candidate-call',type=int,help='Inspect the original author response at this call before later revisions.')
    dest=parser.add_mutually_exclusive_group(required=True)
    dest.add_argument('--preview',action='store_true')
    dest.add_argument('--output',type=Path,help='New local receipt. The sealed card stays intact.')
    dest.add_argument('--recheck',type=Path,help='Reopen a previously captured reply and check its original evidence locally')
    args=parser.parse_args()
    frame=json.loads((args.chapter/'bundle.json').read_bytes())['frame']
    answer=select_answer(json.loads((args.chapter/'result.json').read_bytes()),args.candidate_call)
    matches=[]
    for path,value in _sentences(answer):
        if _field_path(path)==args.field:
            for _,_,line in clauses(value):
                found=focus(frame,line,mistake=True)
                if found:
                    matches.append((line,found))
    if len(matches)!=1:
        parser.error('该字段须能在本机唯一定位到一条与证据相悖的原句。')
    line,found=matches[0]
    packet=found.packet(line)
    if args.preview:
        print(json.dumps(packet,ensure_ascii=False,indent=2))
        return 0
    if args.recheck:
        saved=json.loads(args.recheck.read_bytes())
        if (saved.get('scope')!='one_sentence_only' or saved.get('field')!=args.field
                or saved.get('answer_sha256')!=digest(answer) or saved.get('frame_sha256')!=digest(frame)
                or saved.get('payload')!=packet or not usable_reply(saved.get('replacement'))):
            parser.error('该回执与错句或当时的证据不一致。')
        passed=acceptable_edit(frame,found,line,saved['replacement'])
        delivered, method = resolve_edit(frame,found,line,saved['replacement'])
        released = acceptable_edit(frame,found,line,delivered)
        print(json.dumps(dict(same_input=True,known_conflict_removed=passed,whole_card_reviewed=False,http_requests=0,
                              delivery_check=released,delivered=delivered,method=method), ensure_ascii=False))
        return 0 if released else 2
    if args.output.exists():
        parser.error('结果文件已存在。')
    usage=[]
    result=request_sentence(ModelAPI.from_env(),found,line,usage=usage)
    passed=acceptable_edit(frame,found,line,result)
    delivered, method = resolve_edit(frame,found,line,result)
    released = acceptable_edit(frame,found,line,delivered)
    atomic_json(args.output,dict(scope='one_sentence_only',field=args.field,answer_sha256=digest(answer),
        frame_sha256=digest(frame),payload=packet,replacement=result,reported_usage=usage,
        local_contradiction_check=passed,whole_card_reviewed=False,delivered=delivered,method=method,delivery_check=released))
    print(delivered)
    return 0 if released else 2


if __name__=='__main__':
    raise SystemExit(main())
