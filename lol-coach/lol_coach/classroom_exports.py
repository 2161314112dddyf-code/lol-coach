"""Player-facing exports of the same corrected decisions and reviews as the classroom."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .classroom_edition import EDITS, classroom_checkpoint
from .classroom_view import step_detail, step_review
from .file_model_bridge import file_sha256


ORIGINALS = 'sealed-originals'
PLAYER = 'player-review.md'
HINDSIGHT = 'execution-review.md'
DECISIONS = 'review.md'
LESSONS = 'player-review.lessons.json'
NAMES = (PLAYER, HINDSIGHT, DECISIONS, LESSONS)


def render_classroom_exports(session):
    session = Path(session)
    edition = session / EDITS
    if not edition.is_file():
        raise ValueError('玩家版导出需要一份已发布的课堂勘误。')
    manifest = json.loads((session / 'manifest.json').read_bytes())
    both, before, after, cards = [], [], [], []
    for step in range(1, len(manifest['steps']) + 1):
        detail = step_detail(session, step)
        lesson = detail['lesson']
        review = step_review(session, step)
        _, answer = classroom_checkpoint(session, step)
        heading = f"## {detail['clock']}　{detail['title']}"
        choice = [f"**先怎么做**　{lesson['first_step']}", f"**为什么**　{lesson['why']}"]
        for option in lesson['options']:
            trade = ' '.join([*option['gains'], *option['costs']])
            choice.append('**这条路的得失**　' + ' '.join([option['action'], trade]).strip())
        choice.extend('**何时换手**　' + line for line in lesson['switch_if'])
        for beat in (answer.get('follow_through') or {}).get('steps', []):
            choice.append('**下一拍**　' + ' '.join(beat[k] for k in (
                'action', 'expected_state', 'check_when', 'if_confirmed', 'if_not_confirmed') if beat.get(k)))
        if review['available']:
            follow = [f"**实际发生**　{review['observed']}", review['tradeoff'],
                      f"**下次记住**　{review['lesson']}"]
            follow.extend('**尚待确认**　' + item for item in review['unknowns'])
        else:
            follow = [review.get('empty_reason') or '这一停没有可核验的后续记录。']
        before.extend([heading, *choice])
        after.extend([heading, *follow])
        both.extend([heading, *choice, *follow])
        cards.append(dict(step=step, clock=detail['clock'], title=detail['title'], lesson=lesson, review=review))
    documents = {PLAYER: '# 个人复盘讲义', DECISIONS: '# 暂停时的选择', HINDSIGHT: '# 回放中的实际行动'}
    for name, content in ((PLAYER, both), (DECISIONS, before), (HINDSIGHT, after)):
        documents[name] = '\n\n'.join([documents[name], *content]) + '\n'
    documents[LESSONS] = json.dumps(dict(schema='classroom-player-lessons/v1', edition_sha256=file_sha256(edition),
                                          chapters=cards), ensure_ascii=False, indent=2) + '\n'
    if not any(path.is_file() for path in (session / 'execution-course.json', session / HINDSIGHT,
                                           session / ORIGINALS / HINDSIGHT)):
        # A decisions-only course must not acquire the marker used to enable hindsight audio.
        documents.pop(HINDSIGHT)
    return documents


def export_classroom_edition(session):
    """Idempotently archive the sealed inputs and atomically replace each readable export."""
    session = Path(session)
    documents = render_classroom_exports(session)
    archive = session / ORIGINALS
    with TemporaryDirectory(dir=session) as tempdir:
        temp = Path(tempdir)
        for name, content in documents.items():
            (temp / name).write_bytes(content.encode('utf-8'))
        if not archive.exists():
            staged = temp / ORIGINALS
            staged.mkdir()
            for name in NAMES:
                if (session / name).is_file():
                    shutil.copy2(session / name, staged / name)
            seal = session / 'execution-course.json'
            if seal.is_file():
                record = json.loads(seal.read_bytes())
                for name, key in ((PLAYER, 'player_review_sha256'), (HINDSIGHT, 'execution_review_sha256')):
                    if file_sha256(staged / name) != record[key]:
                        raise ValueError('封存原稿与整局回执的摘要不符。')
            staged.rename(archive)
        for name in documents:
            (temp / name).replace(session / name)
    return documents


def verify_classroom_exports(session):
    for name, expected in render_classroom_exports(session).items():
        if (session / name).read_bytes() != expected.encode('utf-8'):
            raise ValueError(f'玩家导出与课堂内容不一致：{name}')
