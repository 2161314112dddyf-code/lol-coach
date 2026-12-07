"""Publish a reviewed classroom edition while retaining its original evidence and answers."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from lol_coach.classroom_edition import EDITS, SCHEMA, present
from lol_coach.classroom_exports import export_classroom_edition
from lol_coach.classroom_view import step_review
from lol_coach.dialogue_session import load_checkpoint
from lol_coach.file_model_bridge import file_sha256
from lol_coach.reasoning_frame import digest


def publish(source, corrections, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source) or (source / EDITS).exists():
        raise ValueError('需要原始封存课堂和一个新的独立输出目录。')
    grouped = defaultdict(list)
    for edit in corrections:
        step, phase = edit['step'], edit['phase']
        if type(step) is not int or phase not in ('decision', 'review'):
            raise ValueError('勘误停点或阶段不正确。')
        if edit.get('field') == 'why' and phase == 'decision':
            phase = 'reason'
        grouped[step, phase].append({k: edit[k] for k in ('old', 'new', 'reason', 'fact_ids')})
    changes = {}
    originals = {}
    for (step, phase), edits in grouped.items():
        bundle, answer = load_checkpoint(source, step)
        known_ids = set(bundle['frame']['facts'])
        original = answer
        if phase == 'reason':
            original = {'why': (answer.get('recommendation') or {}).get('why') or answer.get('why') or answer.get('change')}
        if phase == 'review':
            original = step_review(source, step)
            if not original['available']:
                raise ValueError('没有可供修订的事后记录。')
            evidence = json.loads((source / f'{step:02}' / 'execution.json').read_bytes())
            known_ids.update(evidence['actual'])
        for edit in edits:
            missing = set(edit['fact_ids']) - known_ids
            if not edit['fact_ids'] or missing:
                raise ValueError(f'第 {step} 停 {phase} 缺少可核对的举证：{sorted(missing)}')
        originals[step, phase] = original
        changes.setdefault(str(step), {})[phase] = dict(source_sha256=digest(original), edits=edits)
    edition = dict(schema=SCHEMA, manifest_sha256=file_sha256(source / 'manifest.json'), changes=changes)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / 'course'
        shutil.copytree(source, staged)
        (staged / EDITS).write_text(json.dumps(edition, ensure_ascii=False, indent=2), encoding='utf-8')
        for (step, phase), original in originals.items():
            prepared = present(staged, step, phase, original)
            if phase == 'decision':
                from lol_coach.decision_grounding import _coaching_lines
                for edit in grouped[step, phase]:
                    if any(edit['old'] in text for _, text in _coaching_lines(prepared)):
                        raise ValueError(f'第 {step} 停仍有教学字段引用了旧句。')
        export_classroom_edition(staged)
        from scripts.audit_course_run import verify_edition_decisions
        verify_edition_decisions(staged)
        staged.rename(destination)
    return edition


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('corrections', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    publish(args.source, json.loads(args.corrections.read_bytes()), args.destination)
