"""Resume a real question at the same sealed personal checkpoint, without hindsight."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest

from lol_coach.dialogue_session import (
    ask_dialogue, cancel_dialogue, load_checkpoint, read_dialogue, submit_dialogue,
)
from lol_coach.file_model_bridge import atomic_json, file_sha256
from lol_coach.lesson_dialogue import dialogue_binding
from lol_coach.reasoning_frame import digest
from test_personal_episode import pair


def sealed_session(session):
    bundle, answer = pair()
    frame = bundle['frame']
    d = session / '01'
    d.mkdir(parents=True)
    atomic_json(d/'bundle.json', bundle)
    atomic_json(d/'answer.json', answer)
    atomic_json(d/'claim-review.json', dict(accepted=True, answer_sha256=digest(answer)))
    step = dict(status='completed', frame_id=frame['frame_id'], at_seconds=20, source_sha256='a'*64,
                player_entity_id='0x1', champion='A', input_sha256=file_sha256(d/'bundle.json'))
    subject = dict(replay_sha256='a'*64, local_team_id=100, local_champion='A')
    atomic_json(session/'manifest.json', dict(schema='round-agent-session/v1', perspective='personal',
                                              verified_subject=subject, steps=[step]))
    return bundle, answer


def test_checkpoint_only_requires_sealed_predecision_material(tmp_path):
    session = tmp_path / 'original'
    expected = sealed_session(session)
    assert load_checkpoint(session, 1) == expected
    for step in [0, 2, True]:
        with pytest.raises(ValueError):
            load_checkpoint(session, step)
    # The teacher should not need these files or even parse them.
    (session/'01/execution.json').write_text('later evidence', encoding='utf-8')
    (session/'01/execution-answer.json').write_text('later answer', encoding='utf-8')
    assert load_checkpoint(session, 1) == expected


@pytest.mark.parametrize('file,field,value', [
    ('manifest', 'perspective', 'red'), ('manifest', 'verified_subject.local_team_id', 200),
    ('manifest', 'verified_subject.local_champion', 'B'), ('step', 'champion', 'B'),
    ('manifest', 'verified_subject.replay_sha256', 'b'*64),
    ('step', 'at_seconds', 21), ('step', 'status', 'invalid_answer'), ('step', 'source_sha256', 'c'*64),
    ('step', 'player_entity_id', '0x2'), ('step', 'input_sha256', 'e'*64),
    ('answer', 'immediate_action', '改动答卷'), ('claim-review', 'accepted', False),
])
def test_rejects_unsealed_changes(tmp_path, file, field, value):
    session = tmp_path / 'original'
    sealed_session(session)
    path = session/'manifest.json' if file in ('manifest','step') else session/'01'/f'{file}.json'
    raw = json.loads(path.read_bytes())
    data = raw['steps'][0] if file == 'step' else raw
    keys = field.split('.')
    for key in keys[:-1]:
        data = data[key]
    data[keys[-1]] = value
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError):
        load_checkpoint(session, 1)


def test_persistent_history_and_cancellation(tmp_path):
    b, a = sealed_session(tmp_path/'session')
    store = tmp_path/'dialogue'
    q = ' 我觉得现在可以走，你怎么看？ '
    args = store, b, a
    assert read_dialogue(*args) == dict(history=[], pending=None) and not store.exists()
    pid = ask_dialogue(*args, q)['pending']['request_id']
    assert ask_dialogue(*args, q) == read_dialogue(*args)
    with pytest.raises(ValueError):
        ask_dialogue(*args, '追问')
    cancel_dialogue(*args, pid)
    req = ask_dialogue(*args, q)['pending']
    assert pid != req['request_id'] and req['question'] == q
    turn = dict(**dialogue_binding(b, a), question=q, reply='先留意兵线。', basis='limited', fact_refs=[])
    for foreign in (dict(turn, question='另一问'), dict(turn, frame_id='another-frame')):
        with pytest.raises(ValueError):
            submit_dialogue(*args, req['request_id'], foreign)
    with pytest.raises(ValueError):
        submit_dialogue(*args, pid, turn)
    completed = submit_dialogue(*args, req['request_id'], turn)
    assert submit_dialogue(*args, req['request_id'], turn) == completed
    assert read_dialogue(*args)['history'] == [{**req, 'reply': turn}]
    ask_dialogue(*args, '那如果我再等一下呢？')
    with pytest.raises(ValueError):
        submit_dialogue(*args, req['request_id'], turn)
    detached = deepcopy(b)
    detached['audit']['source_replay_sha256'] = 'b'*64
    assert read_dialogue(store, detached, a) == dict(history=[], pending=None)


def test_simultaneous_questions_keep_one_real_pending_row(tmp_path):
    b, a = sealed_session(tmp_path/'session')
    store = tmp_path/'dialogue'
    def ask(q):
        try:
            return ask_dialogue(store, b, a, q)['pending']
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(ask, ['能游走吗？', '现在交技能吗？', '等下一波呢？']))
    winner, = [item for item in results if item is not None]
    assert read_dialogue(store, b, a) == dict(history=[], pending=winner)
