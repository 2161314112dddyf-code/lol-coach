"""Run current factual-prose checks on full decisions and the exact reasons shown to the student."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from lol_coach.calculation_receipts import damage_claim_errors
from lol_coach.classroom_edition import classroom_checkpoint, classroom_reason
from lol_coach.classroom_view import step_review
from lol_coach.decision_contract import validate_decision
from lol_coach.decision_grounding import grounding_errors
from lol_coach.execution_review import historical_cast_errors
from lol_coach.file_model_bridge import atomic_json, file_sha256
from lol_coach.reasoning_frame import digest
from lol_coach.resource_forecast import wave_timing_claim_errors
from scripts.audit_decision_tool_use import prospective, trace_use


def current_checks(bundle, trace, card):
    # These are the same shown words and evidence IDs. Only the copy's frame ID
    # changes, since the current contract flags are themselves inputs to its hash.
    frame=bundle['frame']
    answer={**card,'frame_id':frame['frame_id']}
    issues=validate_decision(answer,frame)['errors']
    for issue in (grounding_errors(answer,frame) + wave_timing_claim_errors(bundle,trace,answer)):
        if issue not in issues:
            issues.append(issue)
    return issues


def inspect(session):
    manifest = json.loads((session/'manifest.json').read_bytes())
    rows = []
    for i in range(1,len(manifest['steps'])+1):
        original, card = classroom_checkpoint(session,i)
        frame = prospective(original,True)
        folder=session/f'{i:02}'
        trace = json.loads((folder/'result.json').read_bytes())['trace']
        io=trace_use(trace)
        original_status=validate_decision(card,original['frame'])
        issues=current_checks(frame,trace,card)
        issues.extend(e for e in original_status['errors'] if e not in issues)
        issues.extend(damage_claim_errors(original,trace,card))
        shown_reason = classroom_reason(session,i,card)
        # The reason is a separately presented field. Keep the original action and
        # all surrounding fields so the action contract remains meaningfully testable.
        with_reason = deepcopy(card)
        if with_reason.get('recommendation',{}).get('why'):
            with_reason['recommendation']['why'] = shown_reason
        elif with_reason.get('why'):
            with_reason['why'] = shown_reason
        else:
            # In brief mode 'change' can be an immutable observation quote. The
            # classroom renders its explanation separately from that quoted field.
            with_reason['objective'] = shown_reason
        reason_issues=grounding_errors(with_reason,frame['frame'])+wave_timing_claim_errors(frame,trace,with_reason)
        reason_issues.extend(damage_claim_errors(original,trace,with_reason))
        retrospective=step_review(session,i)
        historical_errors=[]
        if retrospective['available']:
            actual=json.loads((folder/'execution.json').read_bytes())
            obs={k:{**v,'seconds_after_pause':round(v.get('available_at_seconds',v.get('at'))-actual['decision_at'],3)}
                 for k,v in actual['actual'].items()}
            historical_errors=historical_cast_errors(retrospective,obs)
        rows.append(dict(step=i,source_frame=original['frame']['frame_id'],at_seconds=original['frame']['decision']['at_seconds'],
                         full_presented_card_sha256=digest(card),presented_reason_sha256=digest(shown_reason),
                         legacy_contract=original_status['status'],original_adapter_reads=io['model_received'],
                         original_host_prefetch=io['host_prefetched'],original_prefetch_in_first_input=io['prefetch_in_first_model_input'],
                         retrospective_sha256=digest(retrospective),retrospective_available=retrospective['available'],
                         historical_cast_issues=historical_errors,
                         issues=issues,additional_with_presented_reason=[e for e in reason_issues if e not in issues]))
    return dict(session=session.name,edition_sha256=file_sha256(session/'classroom-edits.json'),stops=rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sessions',nargs='+',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    courses=[inspect(session) for session in args.sessions]
    findings=[(c['session'],r['step'],r['issues']+r['additional_with_presented_reason']+r['historical_cast_issues']) for c in courses
              for r in c['stops'] if r['issues'] or r['additional_with_presented_reason'] or r['historical_cast_issues']]
    result=dict(schema='presented-decision-grounding/v1',scope='Every full classroom decision and its displayed reason; '
                'presented retrospective narratives have a different evidence window.',courses=courses)
    if args.output.exists():
        if json.loads(args.output.read_bytes())!=result:
            raise ValueError('Existing audit differs. Use a separate path.')
    else:
        atomic_json(args.output,result)
    print(json.dumps(dict(stops=sum(len(c['stops']) for c in courses),findings=findings),ensure_ascii=False))
    return bool(findings)


if __name__=='__main__':
    raise SystemExit(main())
