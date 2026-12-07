"""Measure a new prospective full-game run against its original selection, including unanswered stops."""
import argparse
from collections import Counter
import json
from pathlib import Path

from lol_coach.dialogue_session import checked_checkpoint
from lol_coach.file_model_bridge import atomic_json, file_sha256
from lol_coach.reasoning_frame import digest
from lol_coach.round_chain import _check_bundle, _source
from scripts.run_review_agent import match_sequence_paths


def read(path):
    return json.loads(path.read_bytes())


def continuity(previous, plan, first):
    if first:
        return 'external_seed' if plan else 'opening'
    if previous is None:
        return 'unverified_link' if plan else 'reset_after_failure'
    if not plan:
        return 'missing_link'
    if (previous['frame_id'], previous['at'], previous['answer_sha256']) != (
            plan.get('previous_frame_id'), plan.get('previous_at_seconds'), plan.get('previous_answer_sha256')):
        return 'unverified_link'
    return 'linked'


def candidates(trace):
    edited = {e['call'] for e in trace if e['event'] in ('local_editor_revision', 'scoped_sentence_edit')}
    drafts = [e for e in trace if e['event'] == 'model_response'
              and e['call'] not in edited and isinstance(e['response'].get('answer'), dict)]
    if not drafts:
        return 0, False
    call = drafts[0]['call']
    passed = any(e['event'] == 'validation' and e['call'] == call and e['result'].get('status') == 'PASS'
                 for e in trace)
    return len(drafts), passed


def authorship(trace):
    local = [e for e in trace if e['event']=='local_editor_revision']
    if local:
        from lol_coach.autonomous_review import POLICY
        return 'autonomous_local_edit' if all(e.get('policy')==POLICY for e in local) else 'local_editor'
    edits = [e for e in trace if e['event']=='scoped_sentence_edit']
    if any(e.get('method')=='local_fact_explanation' for e in edits):
        return 'local_fact_explanation'
    if edits:
        return 'scoped_cloud_edit' if all(e.get('method')=='model_scoped' for e in edits) else 'unattributed_edit'
    return 'provider'


def audit(session, sequence_path):
    raw_paths = match_sequence_paths(sequence_path)
    sequence = read(sequence_path)
    session = Path(session)
    if not session.is_dir():
        raise ValueError('该次运行尚未创建会话目录。')
    manifest_path = session/'manifest.json'
    manifest = read(manifest_path) if manifest_path.is_file() else None
    header_path=session/'session-header.json'
    header=manifest or (read(header_path) if header_path.is_file() else None)
    if header and (header.get('perspective') != 'personal' or
                   header['planned_stops'] != len(raw_paths) or len(header['steps']) > len(raw_paths)):
        raise ValueError('会话视角或计划分母与冻结选择不一致。')
    measures, tool_totals, usage_totals = Counter(), Counter(), Counter()
    accepted_by_author = Counter()
    rows, previous = [], None
    for step, (raw, choice) in enumerate(zip(raw_paths, sequence['selections'], strict=True), 1):
        raw_frame = read(raw)['frame']
        if raw_frame['task'].get('previous_plan'):
            raise ValueError('冻结输入中已嵌入事前答案，本轮无法作为无旧稿的测量。')
        directory = session/f'{step:02}'
        row = dict(step=step, at=choice['at'], status='not_started')
        rows.append(row)
        if not (directory/'bundle.json').exists():
            if manifest and step <= len(manifest['steps']):
                raise ValueError('已登记停点缺少输入。')
            previous = None
            continue
        bundle = read(directory/'bundle.json')
        frame = _check_bundle(bundle)
        raw_decision = raw_frame['decision']
        if (_source(bundle) != sequence['source_sha256'] or any(
                frame['decision'][k] != raw_decision[k]
                for k in ('observer_team_id','player_entity_id','at_seconds','build'))):
            raise ValueError(f'第 {step} 停的冻结来源与个人视角不符。')
        row['continuity'] = continuity(previous, frame['task'].get('previous_plan'), step == 1)
        previous = None
        detail = (manifest['steps'][step-1] if manifest and step <= len(manifest['steps']) else
                  next((read(directory/name) for name in ('evaluation.json','sealed-step.json')
                        if (directory/name).is_file()), None))
        row['status'] = 'started_no_finished_receipt'
        if detail is None:
            continue
        result = read(directory/'result.json')
        if (detail['frame_id'] != frame['frame_id'] or detail['input_sha256'] != file_sha256(directory/'bundle.json')
                or detail['status'] != result['status'] or detail['model_calls'] != result['model_calls']
                and not detail.get('reused_from')):
            raise ValueError(f'第 {step} 停结果或来源不匹配。')
        count, first_pass = candidates(result['trace'])
        trace = result['trace']
        syntax_retry = any(e['event'] == 'fresh_request_retry' for e in trace)
        reviews = [e['result'] for e in trace if e['event'] == 'evidence_review'
                   and e['result'].get('method') in ('model_evidence_review','model_evidence_and_scene_review','autonomous-local-review/v1')]
        tools = [item.get('name','get_reference') for e in trace if e['event'] in ('tool_results','reference_results')
                 for item in e['results']]
        usage = detail.get('usage') or []
        cloud = any(u.get('provider') == 'deepseek' and u.get('completion_tokens',0) > 0 for u in usage)
        if manifest:
            cloud = cloud and manifest['backend'] == 'api'
        reused = bool(detail.get('reused_from'))
        cloud = cloud and not reused
        if not reused:
            for response in usage:
                if response.get('provider') == 'deepseek':
                    usage_totals['responses'] += 1
                    for key in ('prompt_tokens','completion_tokens','total_tokens','reasoning_tokens','prompt_cache_hit_tokens'):
                        if isinstance(response.get(key),int):
                            usage_totals[key] += response[key]
        row.update(status=result['status'], candidate_drafts=count, fresh_provider_receipt=cloud,
                   first_candidate_passed=first_pass, initial_transport_retried=syntax_retry,
                   independent_reviews=len(reviews), tools=tools, reused=reused, cause=result['error'])
        measures['finished'] += 1
        measures['zero_model_call_stops'] += int(result['model_calls'] == 0 and not reused)
        measures['deepseek_response_stops'] += int(cloud)
        measures['first_pass_without_transport_retry'] += int(cloud and first_pass and not syntax_retry)
        measures['stops_reviewed'] += int(bool(reviews))
        measures['independent_verdicts'] += len(reviews)
        if not reused:
            tool_totals.update(tools)
        measures['new_deepseek_candidate_stops'] += int(cloud and count > 0)
        measures['new_first_candidate_passes'] += int(cloud and first_pass)
        if result['status'] == 'completed':
            index = manifest or dict(schema='round-agent-session/v1',perspective='personal',
                                     verified_subject=dict(local_team_id=sequence['team'],
                                                           replay_sha256=sequence['source_sha256'],
                                                           local_champion=sequence['champion']),
                                     steps=[None]*(step-1)+[detail])
            if manifest is None and header:
                index={**header,'steps':index['steps']}
            # Independently report what can still be proved about a historical run after an
            # input, evidence rule or file changes. A failed check breaks the accepted chain.
            failures={}
            if cloud and (header or {}).get('review_policy',{}).get('method')=='autonomous-local-review/v1':
                from lol_coach.review_recovery import _verify_author
                from scripts.run_review_agent import api_round_generator
                try:
                    proof=_verify_author(directory,detail,result,frame,api_round_generator,verify_inputs=True)
                except (ValueError,KeyError,OSError) as exc:
                    failures['provider']=str(exc)
                else:
                    row['verified_first_provider_sha256']=proof['first_provider_answer_sha256']
                    row['forwarded_tools']=proof['forwarded_tools']
                    measures['verified_provider_stops']+=1
                protocol=detail.get('mcp_protocol')
                if isinstance(protocol,str) and len(protocol)==10 and protocol[4:5]=='-' and protocol[7:8]=='-':
                    row['verified_mcp_protocol']=protocol
                    measures['stdio_mcp_stops']+=1
                else:
                    failures['mcp']='缺少该停实际与 MCP 服务协商的协议记录。'
            try:
                _, answer = checked_checkpoint(session,step,index)
                if result['answer'] != answer or result['validation']['status'] != 'PASS':
                    raise ValueError(f'第 {step} 停封存答案不符。')
                if (header or {}).get('review_policy',{}).get('method')=='autonomous-local-review/v1':
                    from lol_coach.claim_witness import action_alignment_fix, clean_player_field, freeze
                    from lol_coach.decision_grounding import _coaching_lines, decision_grounding
                    witness=freeze(frame,decision_grounding(frame))
                    conflicts=action_alignment_fix(witness,answer)
                    for field,line in _coaching_lines(answer):
                        if clean_player_field(witness,line)!=line:
                            conflicts[field]=dict(reason='讲义含有可核对的英雄名称笔误或编辑过程文字。')
                    if conflicts:
                        raise ValueError('；'.join(fix['reason'] for fix in conflicts.values()))
            except (ValueError,KeyError,OSError) as exc:
                failures['sealed_review']=str(exc)
            if failures:
                row.update(status='failed_verification',recorded_status=result['status'],verification_errors=failures)
                measures['verification_failures']+=1
                continue
            previous = dict(frame_id=frame['frame_id'], at=frame['decision']['at_seconds'],answer_sha256=digest(answer))
            measures['formally_accepted'] += 1
            if cloud and count > 0:
                author = authorship(result['trace'])
                row['accepted_answer_source'] = author
                accepted_by_author[author] += 1
                measures['new_deepseek_formally_accepted'] += int(author in ('provider','scoped_cloud_edit'))
    prepared_links=Counter(row['continuity'] for row in rows if 'continuity' in row)
    links=Counter(row['continuity'] for row in rows if row['status']=='completed' and 'continuity' in row)
    planned = len(raw_paths)
    complete = bool(manifest and measures['new_deepseek_formally_accepted'] == planned
                    and links == Counter(opening=1, linked=planned-1))
    sealed = bool(manifest and measures['formally_accepted'] == planned
                  and links == Counter(opening=1, linked=planned-1))
    policy = (manifest or {}).get('review_policy',{})
    from lol_coach.autonomous_review import verified_control_record
    controls_path=session/'reviewer-qualification.json'
    controls_verified=bool(header and controls_path.is_file() and verified_control_record(
        read(controls_path),header.get('reviewer_controls'),header.get('review_policy')))
    autonomous = bool(sealed and controls_verified
                      and policy.get('method')=='autonomous-local-review/v1'
                      and measures['deepseek_response_stops']==planned and measures['verified_provider_stops']==planned
                      and sum(accepted_by_author.values())==planned
                      and set(accepted_by_author)<={'provider','autonomous_local_edit','scoped_cloud_edit','local_fact_explanation'})
    autonomous_course = False
    from lol_coach.classroom_edition import EDITS
    if autonomous and not (session/EDITS).exists() and (session/'execution-course.json').is_file():
        from scripts.audit_course_run import audit as audit_course
        from lol_coach.execution_review import has_matching_hindsight_audit
        delivery = audit_course(session)
        seal = read(session/'execution-course.json')
        autonomous_course = bool(delivery['course_complete'] and all(
            not chapter['receipt_sha256'] or has_matching_hindsight_audit(
                session/f"{chapter['step']:02}",read(session/f"{chapter['step']:02}"/'execution.json'),
                read(session/f"{chapter['step']:02}"/'execution-answer.json'),policy=policy)
            for chapter in seal['chapters']))
    return dict(continuous_autonomous_decisions_complete=autonomous,autonomous_course_complete=autonomous_course,
                reviewer_controls_verified=controls_verified,
                schema='fresh-course-audit/v1', session=session.name, sequence_sha256=file_sha256(sequence_path),
                finalized=bool(manifest), planned=planned, finished=measures['finished'],
                zero_model_call_stops=measures['zero_model_call_stops'], deepseek_response_stops=measures['deepseek_response_stops'],
                verified_provider_stops=measures['verified_provider_stops'],stdio_mcp_stops=measures['stdio_mcp_stops'],
                verification_failures=measures['verification_failures'],
                first_pass_without_transport_retry=measures['first_pass_without_transport_retry'],
                stops_reviewed=measures['stops_reviewed'], reviewer_verdicts=measures['independent_verdicts'],
                tool_receipts=dict(tool_totals), reported_deepseek_usage=dict(usage_totals),
                unfinished=planned-measures['finished'], new_deepseek_candidate_stops=measures['new_deepseek_candidate_stops'],
                new_first_candidate_passes=measures['new_first_candidate_passes'],
                formally_accepted=measures['formally_accepted'],
                new_deepseek_formally_accepted=measures['new_deepseek_formally_accepted'],
                continuous_sealed_decisions_complete=sealed,
                accepted_from_new_cloud_drafts=dict(accepted_by_author),
                continuous_edited_delivery_complete=bool(manifest and sum(accepted_by_author.values())==planned
                                                         and links==Counter(opening=1,linked=planned-1)),
                links=dict(links), prepared_links=dict(prepared_links), continuous_fresh_decisions_complete=complete, steps=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    parser.add_argument('sequence',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--require', choices=('provider-only','reviewed-course','sealed-chain','autonomous-decisions','autonomous-course'), default='provider-only',
                        help='Require fresh provider authorship, a fresh edited course, or all linked accepted checkpoints regardless of author.')
    args = parser.parse_args()
    report = audit(args.session,args.sequence)
    if args.output:
        atomic_json(args.output,report)
    print(json.dumps({k:v for k,v in report.items() if k!='steps'},ensure_ascii=False))
    required = {'provider-only':'continuous_fresh_decisions_complete','reviewed-course':'continuous_edited_delivery_complete',
                'sealed-chain':'continuous_sealed_decisions_complete',
                'autonomous-decisions':'continuous_autonomous_decisions_complete','autonomous-course':'autonomous_course_complete'}[args.require]
    raise SystemExit(0 if report[required] else 2)
