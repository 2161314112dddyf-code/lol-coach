"""Bind an optional continuous local audio track to the exact classroom and game clocks."""
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
import wave


@lru_cache(maxsize=8)
def _read_track(directory, timeline_stamp, audio_stamp):
    data = json.loads((directory / 'timeline.json').read_bytes())
    with (directory / 'course.wav').open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != data['audio_sha256']:
            raise ValueError('整课音频摘要不符。')
    with wave.open(str(directory / 'course.wav')) as wav:
        if wav.getnframes() != data['frames'] or wav.getframerate() != data['sample_rate']:
            raise ValueError('整课音频时长与字幕不符。')
    return data


@lru_cache(maxsize=512)
def _source_digest(path, stamp, size):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def edition_sha256(session):
    if session is None:
        return None
    try:
        with (Path(session)/'classroom-edits.json').open('rb') as stream:
            return file_digest(stream,'sha256').hexdigest()
    except FileNotFoundError:
        return None


def review_sources(session, stops):
    sources = []
    for stop in stops:
        directory = Path(session)/f'{stop["step"]:02}'
        record = {}
        for name in ('answer.json','execution.json','execution-answer.json','execution-receipt.json'):
            path = directory/name
            try:
                stat = path.stat()
                record[name] = _source_digest(path,stat.st_mtime_ns,stat.st_size)
            except FileNotFoundError:
                record[name] = None
        sources.append(record)
    return sources


def track(root, engine, summary, manifest_sha, session=None):
    if not root or engine not in ('neural', 'system'):
        return None
    directory = Path(root) / engine
    try:
        paths = [directory / name for name in ('timeline.json', 'course.wav', 'course.vtt')]
        stamps = [p.stat() for p in paths]
        binding = json.loads((Path(root) / 'course-binding.json').read_bytes())
        edition = edition_sha256(session)
        if binding.get('edition_sha256') != edition:
            return None
        for name, i in [('timeline_sha256',0),('captions_sha256',2)]:
            if (edition is not None or name in binding) and binding.get(name) != _source_digest(
                    paths[i],stamps[i].st_mtime_ns,stamps[i].st_size):
                return None
        data = _read_track(directory, stamps[0].st_mtime_ns, (stamps[1].st_mtime_ns, stamps[1].st_size))
        if data.get('edition_sha256') != edition:
            return None
        if 'review_sources' in binding and (
                session is None or binding['review_sources']!=review_sources(session,summary['stops'])):
            return None
        if binding['manifest_sha256'] != manifest_sha or (
            [c['oral_sha256'] for c in data['chapters']] != binding['oral_sha256']
        ):
            return None
        if any(data[k] != summary[k] for k in ('match_id', 'team', 'role', 'champion')):
            return None
        if [(c['step'], c['at']) for c in data['chapters']] != [(s['step'], s['at']) for s in summary['stops']]:
            return None
    except (OSError, KeyError, TypeError, ValueError, wave.Error):
        return None
    return directory
