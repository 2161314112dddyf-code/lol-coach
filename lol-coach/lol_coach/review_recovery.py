"""Reuse a contiguous, verified prefix when restarting the same personal course."""
import json
from pathlib import Path

from .dialogue_session import checked_checkpoint
from .file_model_bridge import ROOT, atomic_bytes, file_sha256
from .reasoning_frame import digest


def review_signature(frames, settings):
    paths = sorted((ROOT / 'lol_coach').glob('*.py')) + [ROOT/'scripts/run_review_agent.py', ROOT/'scripts/round_review_mcp.py']
    return digest(dict(code={p.relative_to(ROOT).as_posix():file_sha256(p) for p in paths},
                       settings=settings, inputs=[digest(f) for f in frames]))


def read_prefix(source, signature):
    source = Path(source).resolve()
    if not source.is_relative_to((ROOT/'data/private/reasoning_sessions').resolve()):
        raise ValueError('恢复来源须在本机的个人复盘会话目录内。')
    header = json.loads((source/'session-header.json').read_bytes())
    if header.get('run_signature') != signature:
        raise ValueError('代码、证据或模型设置已改变，请从头生成这局课程。')
    rows = []
    for step in range(1, header['planned_stops']+1):
        path = source/f'{step:02}'/'sealed-step.json'
        if not path.is_file():
            break
        rows.append(json.loads(path.read_bytes()))
    return {**header,'steps':rows}


def copy_checkpoint(source, target, step, index, bundle):
    previous, answer = checked_checkpoint(source, step, index)
    if previous != bundle:
        raise ValueError('恢复时该题的本人视角或上一回合建议已改变。')
    directory = source/f'{step:02}'
    result = json.loads((directory/'result.json').read_bytes())
    if result['status'] != 'completed' or result['validation']['status'] != 'PASS' or result['answer'] != answer:
        raise ValueError('恢复来源的通过回执与答卷不符。')
    files = ['answer.json','claim-review.json','claim-reviews.json','result.json',
             'damage-receipts.json','lesson-question.json','answer.md']
    if index.get('review_policy'):
        files.extend(p.name for pattern in ('decision-audit-*.json','decision-edit-*.json')
                     for p in sorted(directory.glob(pattern)))
    for name in files:
        atomic_bytes(target/name, (directory/name).read_bytes())
    return answer


def revalidation_prefix(source, header_sha256, current):
    """Open one caller-pinned original run; never discover or rank other sessions."""
    source = Path(source).resolve()
    if source.parent != (ROOT/'data/private/reasoning_sessions').resolve():
        raise ValueError('请指定本轮原始会话目录。')
    header = source/'session-header.json'
    if file_sha256(header) != header_sha256:
        raise ValueError('本轮会话封面摘要不一致。')
    origin = json.loads(header.read_bytes())
    keys = ('schema','perspective','backend','variant','model','history','verified_subject','planned_stops','review_policy')
    if (any(origin.get(key) != current.get(key) for key in keys)
            or origin.get('perspective') != 'personal' or origin.get('variant') != 'round_tools'
            or origin.get('backend') != 'api' or origin.get('revalidation_origin')):
        raise ValueError('本轮原始会话的玩家、模型、视角或课程不符。')
    index = read_prefix(source, origin['run_signature'])
    if any(row.get('reused_from') for row in index['steps']):
        raise ValueError('只能从本轮原始写作与独审记录恢复。')
    return index


def _exchange(directory, serial):
    name = f'{serial:02}.json'
    request = json.loads((directory/'requests'/name).read_bytes())
    reply = json.loads((directory/'responses'/name).read_bytes())
    key = 'request_' + digest(dict(sequence=serial,request=request['request']))
    if request['request_id'] != key or reply['request_id'] != key:
        raise ValueError('本地请求和回执配对失败。')
    return request['request'], reply['response']['answer']


def _verify_tools(bundle, result):
    from .round_tools import round_call
    requests, receipts, reads = {}, [], []
    for event in result['trace']:
        if event['event']=='model_response':
            requests.update({q['id']:q for q in event['response'].get('tool_requests', [])})
        if event['event'] not in ('tool_results','reference_results'):
            continue
        for row in event['results']:
            if event.get('origin') == 'host_prefetch':
                name, args = row['name'], row.get('arguments',{})
            else:
                query = requests.pop(row['id'])
                name, args = query['name'], query['arguments']
                if row.get('name','get_reference') != name:
                    raise ValueError('工具请求和回执名称不符。')
            if row['content'] != round_call(bundle,name,args):
                raise ValueError(f'工具 {name} 用当前代码复算已改变。')
            if name == 'get_reference':
                reads.append(args['reference_id'])
            receipts.append(dict(name=name, arguments=args, sha256=digest(row['content'])))
    if requests or not any(r['name']=='review_personal_action' for r in receipts) or reads!=result['reference_reads']:
        raise ValueError('本人证据、资料读取或工具回执不完整。')
    return receipts


def _verify_author(directory, row, result, frame, generator_factory, *, verify_inputs=False, edit_directory=None):
    from .local_decision_edit import apply_frame_edits
    edits_dir=edit_directory or directory
    paths = sorted(directory.glob('provider-stage-*.json'))
    start_ns = (directory.parent/'session-header.json').stat().st_mtime_ns
    if any(p.resolve().parent!=directory.resolve() or p.stat().st_mtime_ns < start_ns for p in paths):
        raise ValueError('原始回包不在本轮目录内或时间早于本轮开始。')
    stages = [json.loads(p.read_bytes()) for p in paths]
    scoped_paths = sorted(directory.glob('scoped-receipt-*.json'))
    if any(p.resolve().parent!=directory.resolve() or p.stat().st_mtime_ns<start_ns for p in scoped_paths):
        raise ValueError('逐句修订回执不属于本轮。')
    scoped = [json.loads(p.read_bytes()) for p in scoped_paths]
    if (not stages or [u for stage in stages+scoped for u in stage['usage']] != row['usage'] or not row['usage']
            or any(u.get('provider')!='deepseek' or not u.get('completion_tokens') for u in row['usage'])):
        raise ValueError('首代来源或原始提供方用量无法核验。')
    batches = []
    previous = None
    for stage in stages:
        reply = stage['response']
        if reply is not None and stage['response_sha256']!=digest(reply):
            raise ValueError('首代回包摘要不符。')
        if stage['stage'] in ('action','decision'):
            batches.append([])
        elif stage['stage']=='follow_through' and previous and previous['stage']=='follow_through':
            if (len(batches[-1])!=2 or stage['messages_sha256']!=previous['messages_sha256']
                    or stage['response_schema_sha256']!=previous['response_schema_sha256']):
                raise ValueError('第二阶段重试没有保持同一份原始输入。')
            batches.append([batches[-1][0]])
        if not batches or stage['stage'] not in ('action','follow_through','decision'):
            raise ValueError('原始写作阶段不完整。')
        batches[-1].append(stage)
        previous = stage

    forwarded_tools=set()

    class RecordedProvider:
        def __init__(self, rows):
            self.remaining = list(rows)
        def complete(self, messages, schema, *, usage):
            if not self.remaining:
                raise ValueError('原始写作回包不足。')
            item=self.remaining.pop(0)
            if verify_inputs:
                from .model_api import _wire_messages
                from .review_wire import writer_tool_receipts
                outgoing=_wire_messages(messages,schema)
                receipts=writer_tool_receipts(outgoing)
                if (item['messages_sha256']!=digest(outgoing) or item['response_schema_sha256']!=digest(schema)
                        or item.get('input_receipts')!=receipts):
                    raise ValueError('原始服务回包的输入消息、工具回执或输出契约与本次冻结调用不符。')
                forwarded_tools.update(r['name'] for r in receipts)
            return item['response']

    requests, pending_edits, scoped_edits = {}, set(), {}
    before, first, edits, failed_first = None, None, 0, []
    for event in result['trace']:
        call = event['call']
        if event['event']=='model_request':
            requests[call] = event['request']
        elif event['event']=='invalid_json':
            failed_first.append(dict(call=call,reason=event['error']))
            if not batches:
                raise ValueError('原始失败回包缺失。')
            batches.pop(0)
        elif event['event']=='local_editor_revision':
            if before is None or event['before_sha256']!=digest(before):
                raise ValueError('本轮编辑引用了其他答卷。')
            pending_edits.add(call)
        elif event['event']=='scoped_sentence_edit':
            if not scoped or digest(scoped[0])!=event.get('receipt_sha256'):
                raise ValueError('本轮源文件缺少可独立重放的逐句修订回执。')
            scoped_edits[call]=scoped.pop(0)
        elif event['event']=='model_response':
            response = event['response']
            if call in scoped_edits:
                from .scoped_coaching import correct_field
                saved=scoped_edits.pop(call)
                class ScopedReplay:
                    def complete(self,messages,schema,**kwargs):
                        if digest([messages,schema])!=saved['request_sha256']:
                            raise ValueError('单句和必要事实的原始请求摘要不符。')
                        return saved['response']
                if (digest(before)!=saved['before_sha256'] or digest(response['answer'])!=saved['after_sha256']
                        or correct_field(ScopedReplay(),frame,before,saved['errors'],[],
                                         quoted_selection=saved.get('quoted_selection',False))!=response['answer']):
                    raise ValueError('逐句修订和当前重放结果不符。')
            elif call in pending_edits:
                edits += 1
                if (edits_dir/f'decision-edit-{edits:02}.json').is_file():
                    from .autonomous_review import verify_edit
                    revision = verify_edit(edits_dir,edits,frame,before,result['trace'],call)
                else:
                    edit_request, revision = _exchange(edits_dir/'editor_exchange',edits)
                    packet = json.loads(edit_request['messages'][1]['content'])
                    if packet['rejected_answer'] != before or packet['frame'] != frame:
                        raise ValueError('编辑引用了其他答卷或冻结帧。')
                if apply_frame_edits(frame,before,revision) != response.get('answer'):
                    raise ValueError('编辑与本帧的原答、修订或结果不符。')
                pending_edits.remove(call)
            else:
                if not batches or call not in requests:
                    raise ValueError('缺少本轮首代回包或对应的请求。')
                batch=batches.pop(0)
                provider = RecordedProvider(batch)
                request=requests[call]
                legacy=verify_inputs and all(stage.get('schema_encoding','shared-python/v1')=='shared-python/v1' for stage in batch)
                if legacy:
                    from .decision_contract import output_schema
                    original_schema=output_schema(frame)
                    if original_schema!=request['response_schema']:
                        raise ValueError('旧格式的输入契约与该暂停点生成的契约不同。')
                    request={**request,'response_schema':original_schema}
                if verify_inputs:
                    bindings={stage.get('ally_evidence_contract',False) for stage in batch}
                    if len(bindings)!=1 or not all(type(value) is bool for value in bindings):
                        raise ValueError('同一首稿的队友观测契约版本不符。')
                    actions={stage.get('action_evidence_contract',False) for stage in batch}
                    if len(actions)!=1 or not all(type(value) is bool for value in actions):
                        raise ValueError('同一首稿的技能与行动依据版本不符。')
                    destinations={stage.get('distinct_destinations',False) for stage in batch}
                    if len(destinations)!=1 or not all(type(value) is bool for value in destinations):
                        raise ValueError('同一首稿的去处比较契约版本不符。')
                    positions={stage.get('position_sources',False) for stage in batch}
                    if len(positions)!=1 or not all(type(value) is bool for value in positions):
                        raise ValueError('同一首稿的位置依据版本不符。')
                    waves={stage.get('lane_grounding',False) for stage in batch}
                    if len(waves)!=1 or not all(type(value) is bool for value in waves):
                        raise ValueError('同一首稿的兵线依据版本不符。')
                    writer=generator_factory(provider,[],legacy_shared_schema=legacy,bind_ally_evidence=bindings.pop(),
                                             bind_action_evidence=actions.pop(),distinct_destinations=destinations.pop(),
                                             position_sources=positions.pop(),lane_grounding=waves.pop())
                else:
                    writer=generator_factory(provider,[])
                replayed = writer(request)
                if provider.remaining or replayed != response:
                    raise ValueError('首代写作回包与封存稿不符。')
                if first is None and 'answer' in response:
                    first = digest(response['answer'])
            if 'answer' in response:
                before = response['answer']
        elif event['event']=='validation' and event['result']['status']=='FAIL':
            failed_first.append(dict(call=call, errors=event['result']['errors']))
    if batches or pending_edits or scoped or scoped_edits or first is None or before != result['answer']:
        raise ValueError('首答到最后答卷的作者记录不连续。')
    if verify_inputs:
        called={r.get('name') for e in result['trace'] if e['event']=='tool_results' for r in e['results']}
        missing=called.intersection({'review_personal_action','review_round_plan','calculate_ability_damage',
                                     'compare_wave_plans','estimate_camp_exit','compare_round_options',
                                     'compare_help_duration'})-forwarded_tools
        if missing:
            raise ValueError('写作输入缺少本停实际使用的计算回执：'+', '.join(sorted(missing)))
    return dict(first_provider_answer_sha256=first, local_edits=edits, original_rejections=failed_first,
                forwarded_tools=sorted(forwarded_tools))


def revalidate_checkpoint(source, target, step, index, bundle, generator_factory):
    from .calculation_receipts import damage_claim_errors, damage_receipts, render_damage_receipts
    from .coaching_knowledge import cited_knowledge
    from .decision_contract import render_decision, validate_decision
    from .decision_grounding import inventory_contradictions
    from .lesson_threads import register_question
    from .resource_forecast import wave_timing_claim_errors

    directory = source/f'{step:02}'
    original, answer = checked_checkpoint(source,step,index)
    if original != bundle:
        raise ValueError('当前重建的完整证据或上一回合答卷已改变。')
    row = index['steps'][step-1]
    result = json.loads((directory/'result.json').read_bytes())
    if (result['status']!='completed' or result['validation']['status']!='PASS' or result['answer']!=answer
            or result['model_calls']!=row['model_calls'] or row.get('reused_from')):
        raise ValueError('原始答卷的通过回执或调用数不符。')
    checks = _verify_tools(bundle,result)
    _check_current_tool_path(bundle,result)
    author = _verify_author(directory,row,result,bundle['frame'],generator_factory)
    reviews = [e['result'] for e in result['trace'] if e['event']=='evidence_review']
    if not reviews or reviews != json.loads((directory/'claim-reviews.json').read_bytes()):
        raise ValueError('独审历史与写作轨迹不符。')
    if index.get('review_policy'):
        from .autonomous_review import verify_history
        verify_history(directory,bundle,result,index['review_policy'])
    for i, review in enumerate(reviews if not index.get('review_policy') else [],1):
        req, verdict = _exchange(directory/'claim_exchange',i)
        packet = json.loads(req['messages'][1]['content'])
        judged_frame = packet.get('frame') or packet.get('context') or {}
        unwrapped = dict(req, messages=req['messages'][:-1],response_schema=req['response_schema']['properties']['answer'])
        if (review['method']!='model_evidence_review' or review['request_sha256']!=digest(unwrapped)
                or judged_frame.get('frame_id') != bundle['frame']['frame_id']
                or digest(packet['answer'])!=review['answer_sha256'] or
                any(verdict[k]!=review[k] for k in ('answer_sha256','accepted','issues'))):
            raise ValueError('独审回执或所审答卷不符。')
    if reviews[-1] != json.loads((directory/'claim-review.json').read_bytes()) or not reviews[-1]['accepted']:
        raise ValueError('最后独审没有接受这份答卷。')
    validation = validate_decision(answer,bundle['frame'])
    if (validation['status']!='PASS' or damage_claim_errors(bundle,result['trace'],answer)
            or wave_timing_claim_errors(bundle,result['trace'],answer) or inventory_contradictions(bundle,answer)
            or cited_knowledge(answer,bundle['frame']) - set(result['reference_reads'])):
        raise ValueError('原答未通过当前版本的本地证据或引用检验。')
    damage = damage_receipts(bundle,result)
    if (damage != json.loads((directory/'damage-receipts.json').read_bytes()) or
            register_question(bundle,answer) != json.loads((directory/'lesson-question.json').read_bytes())):
        raise ValueError('计算回执或封存教学问题与本题不符。')
    if target is not None:
        for name in ('answer.json','claim-review.json','claim-reviews.json','result.json','damage-receipts.json','lesson-question.json'):
            atomic_bytes(target/name,(directory/name).read_bytes())
        if index.get('review_policy'):
            for pattern in ('decision-audit-*.json','decision-edit-*.json'):
                for entry in directory.glob(pattern):
                    atomic_bytes(target/entry.name,entry.read_bytes())
        card = render_decision(answer,result['validation'],review_scope_label=row['review_scope']) + render_damage_receipts(damage)
        atomic_bytes(target/'answer.md',card.encode('utf-8'))
    return answer, dict(**author,original_run=source.name,original_model_calls=result['model_calls'],
                       original_usage=row['usage'], answer_sha256=digest(answer), source_result_sha256=file_sha256(directory/'result.json'),
                       final_review_sha256=digest(reviews[-1]), receipts=checks)


def _check_current_tool_path(bundle, result):
    """Exercise present-day mandatory prefetch and tool requirements before reusing an original verdict."""
    from .reasoning_runner import run_reasoning
    from .round_tools import round_call
    first = next(e['request'] for e in result['trace'] if e['event']=='model_request')
    question = next((json.loads(m['content'])['review_question'] for m in first['messages']
                     if m['role']=='user' and m['content'].startswith('{"review_question":')), None)
    calls = [e['response'] for e in result['trace'] if e['event']=='model_response' and 'tool_requests' in e['response']]
    replies = iter([*calls, {'answer':result['answer']}])
    verified = run_reasoning(bundle, lambda request:next(replies), round_tool_call=lambda name,args:round_call(bundle,name,args),
                             question=question,max_calls=len(calls)+1,max_repairs=0,prefetch_personal_action=True)
    def prefetch(trace):
        return [e['results'] for e in trace if e.get('origin')=='host_prefetch']
    if verified['status']!='completed' or prefetch(verified['trace']) != prefetch(result['trace']):
        raise ValueError('原答或已送达的工具证据未通过当前运行器核验。')
