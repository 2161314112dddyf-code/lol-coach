"""The player's own ratings of each stop's teaching, kept outside the sealed course.

A rating says whether a part of one stop was taught right, too cautiously, wrongly or uselessly,
with an optional note. Ratings are bound to the course manifest, so a rebuilt course starts clean.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading

from .file_model_bridge import file_sha256

RATINGS = ('讲得对', '太保守', '判断错', '没用')
PARTS = {'before': '当时判断', 'after': '事后回看', 'coach': '教练版'}
MAX_NOTE = 500
_LOCK = threading.Lock()


def _path(store, session):
    store, session = Path(store).resolve(), Path(session).resolve()
    if store.is_relative_to(session):
        raise ValueError('评分应保存在原复盘目录之外。')
    return store / 'ratings' / f"{file_sha256(session / 'manifest.json')[:24]}.json"


def read_ratings(store, session):
    path = _path(store, session)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    return data.get('ratings', {}) if isinstance(data, dict) else {}


def step_ratings(store, session, step):
    rows = read_ratings(store, session)
    return {part: rows[f'{step}:{part}'] for part in PARTS if f'{step}:{part}' in rows}


def save_rating(store, session, step, part, rating, note=''):
    if part not in PARTS:
        raise ValueError('请选择要评分的讲解部分。')
    if rating not in RATINGS:
        raise ValueError('评分只能是：' + '、'.join(RATINGS) + '。')
    note = (note or '').strip()
    if len(note) > MAX_NOTE:
        raise ValueError(f'备注请控制在 {MAX_NOTE} 字以内。')
    path = _path(store, session)
    with _LOCK:
        rows = read_ratings(store, session)
        rows[f'{step}:{part}'] = {'rating': rating, 'note': note,
                                   'at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps({'schema': 'lesson-ratings/v1', 'ratings': rows}, ensure_ascii=False, indent=1),
                        encoding='utf-8')
        os.replace(temp, path)
    return step_ratings(store, session, step)


def summary(store, session):
    """Counts per part and rating, plus every note, for reading back what the player thought."""
    rows = read_ratings(store, session)
    counts = {PARTS[p]: {r: 0 for r in RATINGS} for p in PARTS}
    notes = []
    for key, row in sorted(rows.items(), key=lambda kv: (int(kv[0].split(':')[0]), kv[0])):
        step, part = key.split(':')
        counts[PARTS[part]][row['rating']] += 1
        if row.get('note'):
            notes.append({'step': int(step), 'part': PARTS[part], 'rating': row['rating'], 'note': row['note']})
    return {'counts': counts, 'notes': notes, 'rated': len(rows)}
