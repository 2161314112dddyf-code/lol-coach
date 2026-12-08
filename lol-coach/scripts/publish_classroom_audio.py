"""Render or recover the complete spoken edition of a sealed personal course offline."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave

from lol_coach import classroom_narration
from lol_coach.file_model_bridge import ROOT, atomic_json, file_sha256
from lol_coach.reasoning_frame import digest
from scripts.audit_course_run import audit
from scripts.audit_playable_classroom import verify_local_narration


def verified_track(session, target, engine):
    report = verify_local_narration(session, target, engine)
    record = target/'narration-audit.json'
    if not record.exists():
        try:
            atomic_json(record, report)
            return report
        except FileExistsError:
            pass  # Concurrent publication. Compare the winning receipt below.
    if json.loads(record.read_bytes()) != report:
        raise ValueError('原语音验收记录与实测结果不同。')
    return report


def render(session, destination, engine, cache):
    python = Path(sys.executable)
    options = []
    if engine == 'neural':
        env = ROOT/'data/private/local_voice/env'
        python = next((path for path in (env/'Scripts/python.exe', env/'bin/python') if path.is_file()), python)
        options = ['--clip-cache', cache]
    subprocess.run([python, '-X', 'utf8', '-m', 'scripts.render_classroom_audio', session, destination,
                    '--with-review', '--engine', engine, *options], cwd=ROOT, check=True)


def publish(session, engine='neural', output=None, clip_cache=None):
    session = Path(session).resolve()
    if engine not in ('neural', 'system') or (clip_cache is not None and engine != 'neural'):
        raise ValueError('语句缓存仅用于神经语音。')
    if not audit(session)['course_complete']:
        raise ValueError('请先完成整局讲义与事后讲评的审核。')
    private = ROOT/'data/private'
    base = private/(session.name+'-audio')
    target = Path(output).resolve() if output is not None else base
    if output is None and base.exists():
        try:
            report = verified_track(session, base, engine)
            return base, report
        except (OSError, ValueError, KeyError, TypeError, EOFError, wave.Error):
            # Keep the previous edition intact when the player changes voice or lesson.
            version = digest([file_sha256(session/'execution-course.json'),
                              classroom_narration.edition_sha256(session)])[:16]
            target = base.with_name(f'{base.name}-{engine}-{version}')
    if target.exists():
        return target, verified_track(session, target, engine)
    cache = private/'local_voice/course-clips.sqlite'
    if clip_cache is not None:
        cache = Path(clip_cache).resolve()
    elif not cache.exists() and (private/'course-tts-1202.sqlite').is_file():
        cache = private/'course-tts-1202.sqlite'
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        rendered = Path(staging)/'course'
        render(session, rendered, engine, cache)
        report = verified_track(session, rendered, engine)
        try:
            rendered.rename(target)
        except OSError:
            if not target.is_dir():
                raise
            # A concurrent publisher may have finished the same course first.
            report = verified_track(session, target, engine)
    return target, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path, help='已封存的个人课程目录')
    parser.add_argument('--engine', choices=('neural', 'system'), default='neural')
    parser.add_argument('--output', type=Path, help='可选的独立交付目录')
    parser.add_argument('--clip-cache', type=Path, help='可选的本机神经语音语句缓存')
    args = parser.parse_args()
    try:
        target, report = publish(args.session, args.engine, args.output, args.clip_cache)
    except (OSError, ValueError, KeyError, TypeError, EOFError, wave.Error, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'配音未交付。{exc}\n')
    print(f'{target}\n{json.dumps(report, ensure_ascii=False)}')


if __name__ == '__main__':
    main()
