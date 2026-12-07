"""Apply a locally reviewed correction to its exact sealed source for the player."""
import json
from pathlib import Path

from .dialogue_session import load_checkpoint
from .file_model_bridge import file_sha256
from .reasoning_frame import digest


EDITS = 'classroom-edits.json'
SCHEMA = 'classroom-edits/v1'


def present(session, step, phase, source):
    session = Path(session)
    path = session / EDITS
    if not path.is_file():
        return source
    edition = json.loads(path.read_bytes())
    if (edition.get('schema') != SCHEMA
            or edition.get('manifest_sha256') != file_sha256(session / 'manifest.json')):
        raise ValueError('课堂勘误对应另一份会话清单。')
    record = edition['changes'].get(str(step), {}).get(phase)
    if record is None:
        return source
    if record['source_sha256'] != digest(source):
        raise ValueError('课堂勘误与原文不匹配。')
    result = source
    for edit in record['edits']:
        found = 0

        def replace(value):
            nonlocal found
            if isinstance(value, dict):
                return {k: (v if k in ('id', 'fact_refs', 'reference_refs', 'knowledge_refs', 'value')
                            else replace(v)) for k, v in value.items()}
            if isinstance(value, list):
                return [replace(v) for v in value]
            if isinstance(value, str):
                found += value.count(edit['old'])
                return value.replace(edit['old'], edit['new'])
            return value

        if not all(edit.get(k) for k in ('old', 'new', 'reason', 'fact_ids')) or edit['old'] == edit['new']:
            raise ValueError('课堂勘误缺少可核对的原句、修订或依据。')
        # Only prose shown or spoken by the coach can be revised.
        fields = {'decision': ('objective', 'change', 'immediate_action', 'options', 'recommendation', 'switch_if',
                               'follow_through', 'team_coordination', 'role_assignments', 'macro_round',
                               'continuation', 'lane_plan', 'open_questions', 'limits', 'why'),
                  'review': ('observed', 'tradeoff', 'lesson', 'unknowns'), 'reason': ('why',)}[phase]
        result = {k: replace(v) if k in fields else v for k, v in result.items()}
        if not found:
            raise ValueError(f'第 {step} 停 {phase} 勘误未找到对应原句：{edit["old"]}')
    return result


def classroom_checkpoint(session, step):
    bundle, answer = load_checkpoint(session, step)
    return bundle, present(session, step, 'decision', answer)


def classroom_reason(session, step, answer):
    why = (answer.get('recommendation') or {}).get('why') or answer.get('why') or answer.get('change')
    return present(session, step, 'reason', {'why': why})['why']
