"""Dialogue at a sealed player's checkpoint; stores no changes in the replay session."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .lesson_dialogue import dialogue_binding, student_question
from .reasoning_frame import canonical, digest
from .round_chain import _check_bundle, _source


def load_checkpoint(session, step):
    """Load exactly one one-based personal decision, without reading hindsight files."""
    session = Path(session)
    manifest = json.loads((session / 'manifest.json').read_bytes())
    return checked_checkpoint(session, step, manifest)


def checked_checkpoint(session, step, manifest, *, attempt=None):
    """Verify one decision against the supplied session index, including an interrupted run's index."""
    if manifest.get('schema') != 'round-agent-session/v1' or manifest.get('perspective') != 'personal':
        raise ValueError('需要本人视角的复盘会话。')
    steps = manifest['steps']
    if type(step) is not int or not 1 <= step <= len(steps):
        raise ValueError('暂停点序号超出范围。')
    row = steps[step - 1]
    if row['status'] != 'completed':
        raise ValueError('这个暂停点还没有封存的答卷。')
    directory = session / f'{step:02}'
    raw = (directory / 'bundle.json').read_bytes()
    if attempt is not None:
        if attempt.resolve()!=attempt or attempt.parent!=directory/'attempts':
            raise ValueError('订正资料不在这个暂停点的尝试目录内。')
        directory=attempt
    if sha256(raw).hexdigest() != row['input_sha256']:
        raise ValueError('暂停点输入与封存摘要不符。')
    bundle = json.loads(raw)
    frame = _check_bundle(bundle)
    decision = frame['decision']
    subject = manifest.get('verified_subject') or {}
    champion = [h['champion'] for h in frame['lineup']
                if h['entity_id'] == decision['player_entity_id'] and h['relation'] == 'ally']
    if (frame['task'].get('personal_action_review') != 'personal-actions/v1'
            or frame['frame_id'] != row['frame_id'] or decision['at_seconds'] != row['at_seconds']
            or decision['player_entity_id'] != row['player_entity_id']
            or decision['observer_team_id'] != subject.get('local_team_id')
            or _source(bundle) != row['source_sha256'] or row['source_sha256'] != subject.get('replay_sha256')
            or champion != [row['champion']] or row['champion'] != subject.get('local_champion')):
        raise ValueError('回放、玩家、视角或决策时刻与封存记录不符。')
    answer = json.loads((directory / 'answer.json').read_bytes())
    audit = json.loads((directory / 'claim-review.json').read_bytes())
    if (audit.get('accepted') is not True or audit.get('answer_sha256') != digest(answer)
            or answer.get('frame_id') != frame['frame_id']):
        raise ValueError('答卷与已通过的证据审核不符。')
    if manifest.get('review_policy') or audit.get('method')=='autonomous-local-review/v1':
        from .autonomous_review import qualified_controls, verify_history
        if not qualified_controls(manifest.get('reviewer_controls'),manifest.get('review_policy')):
            raise ValueError('本局缺少这套权重通过正反对照的记录。')
        result = json.loads((directory/'result.json').read_bytes())
        if result['answer']!=answer or result['status']!='completed':
            raise ValueError('封存答卷与自动复核运行不符。')
        verify_history(directory,bundle,result,manifest.get('review_policy'))
    return bundle, answer


def _scope(bundle, answer):
    return digest(dialogue_binding(bundle, answer))


@contextmanager
def _transaction(store):
    store = Path(store)
    store.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(store / 'dialogues.sqlite3', timeout=10)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS turns (
            turn INTEGER PRIMARY KEY, scope TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL,
            question TEXT NOT NULL, reply TEXT)''')
        db.execute('CREATE INDEX IF NOT EXISTS turns_by_scope ON turns(scope, turn)')
        yield db


def _state(db, scope):
    history = []
    pending = None
    for req, question, raw in db.execute(
            'SELECT request_id, question, reply FROM turns WHERE scope = ? ORDER BY turn', (scope,)):
        item = dict(request_id=req, question=question)
        if raw is None:
            pending = item
        else:
            history.append({**item, 'reply': json.loads(raw)})
    return dict(history=history, pending=pending)


def read_dialogue(store, bundle, answer):
    if not (Path(store) / 'dialogues.sqlite3').is_file():
        return dict(history=[], pending=None)
    with _transaction(store) as db:
        return _state(db, _scope(bundle, answer))


def ask_dialogue(store, bundle, answer, question):
    student_question(question)
    scope = _scope(bundle, answer)
    with _transaction(store) as db:
        state = _state(db, scope)
        if state['pending']:
            if state['pending']['question'] != question:
                raise ValueError('上一条提问仍待答，可以先撤回再换个问法。')
            return state
        request_id = 'dialogue_' + uuid4().hex
        db.execute('INSERT INTO turns(scope, request_id, question) VALUES (?, ?, ?)',
                   (scope, request_id, question))
        state['pending'] = dict(request_id=request_id, question=question)
        return state


def submit_dialogue(store, bundle, answer, request_id, reply):
    """Commit a previously validated model turn once, matching the outstanding question."""
    binding = dialogue_binding(bundle, answer)
    scope = digest(binding)
    with _transaction(store) as db:
        state = _state(db, scope)
        pending = state['pending']
        if pending is None and state['history']:
            last = state['history'][-1]
            if last['request_id'] == request_id and last['reply'] == reply:
                return state
        if pending is None or pending['request_id'] != request_id:
            raise ValueError('答复没有对应当前待答问题，请读取最新对话。')
        if (not isinstance(reply, dict) or reply.get('question') != pending['question']
                or any(reply.get(key) != value for key, value in binding.items())):
            raise ValueError('答复对应的提问与玩家原话不符。')
        db.execute('UPDATE turns SET reply = ? WHERE scope = ? AND request_id = ?',
                   (canonical(reply), scope, request_id))
        state['history'].append({**pending, 'reply': reply})
        state['pending'] = None
        return state


def cancel_dialogue(store, bundle, answer, request_id):
    scope = _scope(bundle, answer)
    with _transaction(store) as db:
        changed = db.execute('DELETE FROM turns WHERE scope = ? AND request_id = ? AND reply IS NULL',
                             (scope, request_id)).rowcount
        if not changed:
            raise ValueError('该问题已撤回、已回答，或属于另一个暂停点。')
        return _state(db, scope)
