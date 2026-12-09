"""Recompute coverage and formal acceptance from a personal course's saved results."""
import argparse
from collections import Counter
import json
from pathlib import Path
from lol_coach.classroom_edition import EDITS, classroom_checkpoint, classroom_reason
from lol_coach.classroom_exports import ORIGINALS, verify_classroom_exports
from lol_coach.dialogue_session import load_checkpoint
from lol_coach.file_model_bridge import file_sha256
from lol_coach.execution_review import has_matching_hindsight_audit
from lol_coach.player_review import _observed
from lol_coach.reasoning_frame import digest


def verify_edition_decisions(session):
    """Recheck every published coaching field against the current decision-time evidence rules."""
    from lol_coach.decision_grounding import grounding_errors
    from scripts.audit_decision_tool_use import prospective
    manifest = json.loads((session/'manifest.json').read_bytes())
    for step in range(1, len(manifest['steps'])+1):
        bundle, answer = classroom_checkpoint(session, step)
        frame = prospective(bundle, True)['frame']
        reasons = classroom_reason(session, step, answer)
        errors = grounding_errors({**answer, 'why':reasons}, frame)
        if errors:
            first = errors[0]
            raise ValueError(f"第 {step} 停 {first['path']} 尚未通过当前授课校验：{first['message']}")


def audit(session):
    manifest = json.loads((session/'manifest.json').read_bytes())
    if manifest.get('perspective') != 'personal':
        raise ValueError('需要已核对本人身份的会话。')
    groups = {}
    failures = Counter()
    retrospective = Counter(windows=0,with_evidence=0,sealed=0,independently_reviewed=0,reused=0)
    methods = Counter()
    usage = Counter()
    for i, row in enumerate(manifest['steps'], 1):
        folder = session/f'{i:02}'
        for path in (folder/'execution_exchange').glob('usage-*.json'):
            for item in json.loads(path.read_bytes()):
                usage['responses'] += 1
                for k in ('prompt_tokens','completion_tokens','total_tokens','prompt_cache_hit_tokens','reasoning_tokens'):
                    if isinstance(item.get(k),int):
                        usage[k] += item[k]
        if file_sha256(folder/'bundle.json') != row['input_sha256']:
            raise ValueError(f'第 {i} 题输入摘要不一致。')
        result = json.loads((folder/'result.json').read_bytes())
        if result['status'] != row['status']:
            raise ValueError(f'第 {i} 题完成状态不一致。')
        mode = row.get('review_mode', 'decision')
        bucket = groups.setdefault(mode, dict(attempted=0, passed=0))
        bucket['attempted'] += 1
        if row['status'] == 'completed':
            _, answer = load_checkpoint(session, i)
            if answer != result['answer'] or result['validation']['status'] != 'PASS':
                raise ValueError(f'第 {i} 题缺少对应的通过回执。')
            bucket['passed'] += 1
            actual_path = folder/'execution.json'
            if actual_path.is_file():
                retrospective['windows'] += 1
                until = row['at_seconds']+30
                if i < len(manifest['steps']):
                    until = min(until,manifest['steps'][i]['at_seconds'])
                reply = _observed(folder,row,digest(answer),until)
                if reply:
                    retrospective['with_evidence'] += 1
                receipt = folder/'execution-receipt.json'
                if receipt.exists():
                    if not (folder/'execution-answer.json').is_file():
                        raise ValueError(f'第 {i} 题事后回包尚未发布。')
                    info = json.loads(receipt.read_bytes())
                    retrospective['sealed'] += 1
                    methods[info['method']] += 1
                    reused = folder/'execution-reuse.json'
                    if reused.exists():
                        source = json.loads(reused.read_bytes())
                        if (source.get('model_calls')!=0 or source.get('answer_sha256')!=info['answer_sha256']
                                or source.get('request_sha256')!=info['request_sha256']):
                            raise ValueError(f'第 {i} 题事后复用回执不符。')
                        retrospective['reused'] += 1
                    if info['method']=='api' and has_matching_hindsight_audit(
                            folder,json.loads(actual_path.read_bytes()),info['answer']):
                        retrospective['independently_reviewed'] += 1
        else:
            failures[result['error'] or result['status']] += 1
    attempted = len(manifest['steps'])
    planned = manifest.get('planned_stops', attempted)
    passed = sum(row['passed'] for row in groups.values())
    complete = bool(planned) and planned==attempted==passed
    published = False
    expected = None
    seal = session/'execution-course.json'
    edition = (session / EDITS).is_file()
    if edition:
        verify_edition_decisions(session)
        verify_classroom_exports(session)
    if seal.is_file():
        course = json.loads(seal.read_bytes())
        originals = session / ORIGINALS if edition else session
        if (course['schema']!='sealed-personal-course/v1' or not complete or len(course['chapters'])!=planned
                or course['manifest_sha256']!=file_sha256(session/'manifest.json')
                or course['player_review_sha256']!=file_sha256(originals/'player-review.md')
                or course['execution_review_sha256']!=file_sha256(originals/'execution-review.md')):
            raise ValueError('整课封存记录与本机讲义不一致。')
        expected = 0
        for i,(row,item) in enumerate(zip(manifest['steps'],course['chapters']),1):
            at = row['at_seconds']
            next_at = (manifest['steps'][i]['at_seconds'] if i<planned else course['following_at'])
            through = min(at+30,course['replay_end'],next_at if next_at is not None else course['replay_end'])
            ref = session/f'{i:02}'/'execution-receipt.json'
            hashed = file_sha256(ref) if through>at else None
            if item!=dict(step=i,at=at,through=through,receipt_sha256=hashed):
                raise ValueError(f'第 {i} 题的事后时间窗或回执与整课不符。')
            expected += int(through>at)
        published = retrospective['sealed']==expected and retrospective['independently_reviewed']==methods['api']
    return dict(planned=planned, attempted=attempted, formally_accepted=passed, groups=groups,
                retrospective=dict(**retrospective,methods=dict(methods),reported_api_usage=dict(usage)),
                terminal_errors=dict(failures), all_accepted=complete, expected_retrospectives=expected, course_complete=published)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path)
    parser.add_argument('--require-course',action='store_true',help='Also require all eligible hindsight windows and the published player lesson')
    args = parser.parse_args(argv)
    result = audit(args.session)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['course_complete' if args.require_course else 'all_accepted'] else 2


if __name__=='__main__':
    raise SystemExit(main())
