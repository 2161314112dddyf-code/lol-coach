"""Build the coach edition of a sealed course (opt-in; sends the course text to DeepSeek).

Example:
    python -m scripts.build_coach_edition SESSION --kits SESSION/05/bundle.json --output OUT
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from lol_coach import coach_edition as ce
from lol_coach.file_model_bridge import ROOT
from lol_coach.model_api import ModelAPI, _setting
from lol_coach.reasoning_frame import digest


def client(model, markers, timeout):
    c = ModelAPI(_setting('DEEPSEEK_API_KEY'), model, timeout)
    c.retry_transient = True
    c.private_source_markers = tuple(markers)
    return c


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('session', type=Path, help='Sealed course directory (has player-review.lessons.json)')
    p.add_argument('--kits', type=Path, required=True, help='A stop bundle.json carrying the pinned champion data')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--writer-model', default='deepseek-v4-pro')
    p.add_argument('--reviewer-model', default='deepseek-v4-pro')
    p.add_argument('--reviewer-effort', default='low', help='none, low, high or max')
    p.add_argument('--steps', type=int, nargs='*', help='Only these stops (default: all)')
    p.add_argument('--workers', type=int, default=4)
    p.add_argument('--timeout', type=float, default=600)
    p.add_argument('--no-diagnosis', action='store_true')
    p.add_argument('--own-state-root', type=Path, default=ROOT / 'data/private/player_state',
                   help='Native-replay samples of your own level/death (lol_coach.player_state); missing is fine')
    a = p.parse_args(argv)

    bundle = json.loads(a.kits.read_text(encoding='utf-8'))
    external = next(v for k, v in bundle['reference_library'].items() if k.startswith('external_'))
    course = ce.load_course(a.session, external['champions'], a.own_state_root)
    stops = [s for s in course['stops'] if not a.steps or s.step in a.steps]
    out = a.output
    (out / 'chapters').mkdir(parents=True, exist_ok=True)

    writer = ce.JSONModel(client(a.writer_model, course['markers'], a.timeout))
    reviewer = ce.JSONModel(client(a.reviewer_model, course['markers'], a.timeout),
                           reasoning_effort=a.reviewer_effort)

    def run(stop):
        path = out / 'chapters' / f'{stop.step:02d}.json'
        stamp = path.with_suffix('.input')
        source = digest(stop.source())
        # A cached chapter is reused only if it was written from the same stop material.
        if path.exists() and (not stamp.exists() or stamp.read_text(encoding='utf-8') == source):
            saved = json.loads(path.read_text(encoding='utf-8'))
            if saved.get('accepted') and (stamp.exists() or not stop.own_state):
                return ce.ChapterResult(**saved)
        r = ce.write_chapter(course, stop, writer, reviewer)
        path.write_text(json.dumps(asdict(r), ensure_ascii=False, indent=1), encoding='utf-8')
        stamp.write_text(source, encoding='utf-8')
        print(f'第{stop.step}停 {"通过" if r.accepted else "未通过"}，尝试 {len(r.attempts)} 次', flush=True)
        return r

    with ThreadPoolExecutor(max(1, a.workers)) as pool:
        results = list(pool.map(run, stops))

    diagnosis, diagnosis_ok = (None, False)
    if not a.no_diagnosis:
        diagnosis, diagnosis_ok = ce.write_diagnosis(course, results, writer)
        (out / 'diagnosis.json').write_text(json.dumps({'ok': diagnosis_ok, 'diagnosis': diagnosis},
                                                       ensure_ascii=False, indent=1), encoding='utf-8')
    text = ce.render(course, results, diagnosis, diagnosis_ok=diagnosis_ok)
    (out / 'coach-edition.md').write_text(text, encoding='utf-8')

    def tokens(rows):
        return {k: sum(r.get(k, 0) for r in rows) for k in
                ('prompt_tokens', 'completion_tokens', 'prompt_cache_hit_tokens', 'reasoning_tokens')}
    audit = {
        'source_edition_sha256': course['edition_sha256'],
        'writer_model': a.writer_model, 'reviewer_model': a.reviewer_model,
        'stops': len(results), 'accepted': sum(r.accepted for r in results),
        'first_try_accepted': sum(r.accepted and len(r.attempts) == 1 for r in results),
        'diagnosis_ok': diagnosis_ok,
        'han_characters': ce.han_count(text),
        'writer_usage': tokens(writer.usage), 'reviewer_usage': tokens(reviewer.usage),
        'attempts': {r.step: r.attempts for r in results},
    }
    (out / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in audit.items() if k != 'attempts'}, ensure_ascii=False))
    return 0 if audit['accepted'] == len(results) else 2


if __name__ == '__main__':
    sys.exit(main())
