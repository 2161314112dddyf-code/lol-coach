"""Rehearse the autonomous reviewer offline on original provider drafts, one independent stop at a time."""
import argparse
import asyncio
from collections import deque
from copy import deepcopy
import json
from pathlib import Path

from lol_coach.autonomous_review import AutonomousReview
from lol_coach.decision_contract import validate_decision
from lol_coach.file_model_bridge import ROOT, atomic_json
from lol_coach.reasoning_frame import digest
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.review_model import LocalReviewModel
from lol_coach.round_tools import round_call


def load(path):
    return json.loads(path.read_bytes())


def original(directory,bundle):
    stages = [load(p) for p in sorted(directory.glob('provider-stage-*.json'))]
    if not stages or any(stage['response'] is not None and stage['response_sha256']!=digest(stage['response'])
                         for stage in stages) or not any(u.get('provider')=='deepseek' and u.get('completion_tokens')
                         for stage in stages for u in stage['usage']):
        raise ValueError('本停没有可核验的 DeepSeek 写作记录。')
    calls = []
    path = directory/'result.json'
    if path.exists():
        for event in load(path)['trace']:
            if event['event']=='model_response':
                response=event['response']
                if 'answer' in response:
                    return calls,response['answer']
                calls.append(response)
    # An interruption after writing can leave a first review request but no result.json.
    # Reconstruct the original two-stage provider reply. The first file-bridge request may already be edited.
    from scripts.run_review_agent import api_round_generator
    class Recorded:
        def complete(self,*args,**kwargs):
            return stages.pop(0)['response']
    rebuilt = run_reasoning(bundle,api_round_generator(Recorded(),[]),prefetch_personal_action=True,
                            catalog_history=True,round_tool_call=lambda n,a:round_call(bundle,n,a),
                            max_calls=1,max_repairs=0)
    if stages or not isinstance(rebuilt['answer'],dict):
        raise ValueError('中断停点的原始首稿无法从两阶段写作回包还原。')
    return [],rebuilt['answer']


def recheck(source, target, model, call=None):
    bundle = load(source/'bundle.json')
    calls,first = original(source,bundle)
    contract = validate_decision(first,bundle['frame'])
    row = dict(source_stop=source.name,frame_id=bundle['frame']['frame_id'],first_sha256=digest(first),
               original_contract=contract['status'],original_errors=contract['errors'])
    if model is None:
        return row
    target.mkdir()
    worker=AutonomousReview(bundle,model,target)
    initial=deque([*calls,{'answer':first}])
    def writer(_):
        if not initial:
            raise ValueError('离线重放没有第二份原稿。')
        return deepcopy(initial.popleft())
    writer.correct_sentence=lambda *_:None
    writer.local_edit,writer.edit_policy=worker.edit,'autonomous-local-review/v1'
    result = run_reasoning(bundle,writer,max_calls=9,max_repairs=3,
                           round_tool_call=call or (lambda n,a:round_call(bundle,n,a)),
                           catalog_history=True,prefetch_personal_action=True,separate_evidence_repairs=True,
                           answer_review=worker.review)
    checks=[e['result'] for e in result['trace'] if e['event']=='evidence_review']
    row.update(status=result['status'],error=result['error'],reviews=len(checks),edits=worker.edit_count,
               final_sha256=digest(result['answer']) if result['answer'] else None)
    if isinstance(result['answer'],dict):
        atomic_json(target/'reviewed-answer.json',dict(source='offline_original_draft',status=result['status'],
                    first_sha256=row['first_sha256'],final_sha256=row['final_sha256'],answer=result['answer']))
    if result['validation']:
        row['last_errors']=result['validation']['errors']
    if checks:
        atomic_json(target/'claim-reviews.json',checks)
    if result['status']=='completed':
        atomic_json(target/'claim-review.json',checks[-1])
        from lol_coach.autonomous_review import verify_history
        verify_history(target,bundle,result,dict(method=writer.edit_policy,**model.identity()))
    return row


async def stdio_recheck(source,target,model):
    from lol_coach.file_model_bridge import file_sha256
    from scripts.round_review_mcp import round_client, query
    path=source/'bundle.json'
    loop=asyncio.get_running_loop()
    async with round_client(path,file_sha256(path)) as (client, protocol):
        def call(name,args):
            return asyncio.run_coroutine_threadsafe(query(client,name,args),loop).result(timeout=45)
        row=await asyncio.to_thread(recheck,source,target,model,call)
    return dict(row,mcp_protocol=protocol)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stops',nargs='+',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--contract-only',action='store_true')
    parser.add_argument('--stdio-mcp',action='store_true',help='Use the formal MCP transport and compare the receipts locally')
    parser.add_argument('--review-model',default='qwen3:4b-instruct')
    args=parser.parse_args()
    base=(ROOT/'data/private').resolve()
    out=args.output.resolve()
    if not out.is_relative_to(base) or out==base:
        parser.error('实测回执须保存在本机 data/private 下的新目录。')
    out.mkdir(parents=True,exist_ok=False)
    model=None if args.contract_only else LocalReviewModel(args.review_model,recover_service=True)
    controls = None
    if model:
        from lol_coach.autonomous_review import qualify
        controls = qualify(model,lambda result:atomic_json(out/'reviewer-qualification.json',result))
        atomic_json(out/'reviewer-controls.json',controls)
    rows=[]
    for i,source in enumerate(args.stops,1):
        try:
            row=(asyncio.run(stdio_recheck(source,out/f'{i:02}',model)) if args.stdio_mcp and model
                 else recheck(source,out/f'{i:02}',model))
        except (ValueError,RuntimeError,KeyError,OSError,ExceptionGroup) as exc:
            # MCP closes its task group before returning a worker exception.
            detail=exc
            while isinstance(detail,BaseExceptionGroup):
                detail=detail.exceptions[0]
            row=dict(source_stop=source.name,status='failed',error=f'{type(detail).__name__}: {detail}')
        row['index']=i
        rows.append(row)
        atomic_json(out/f'stop-{i:02}.json',row)
        print(i,row.get('status',row.get('original_contract')),row.get('error') or '',flush=True)
    atomic_json(out/'summary.json',dict(independent_frozen_stops=True,cloud_calls=0,
                mode='contract_only' if not model else 'local_review',rows=rows))
    return int(any(r.get('status') not in (None,'completed') for r in rows))


if __name__=='__main__':
    raise SystemExit(main())
