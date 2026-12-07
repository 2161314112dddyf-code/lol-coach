"""A dialogue must stay at the student's sealed POV, including on follow-ups."""
import json

import pytest

from lol_coach.brief_update import bind_brief
from lol_coach.lesson_dialogue import SPATIAL_COACHING, dialogue_request, dialogue_turn
from lol_coach.personal_episode import refresh_identity
from test_brief_update import answer as brief_answer, contact_bundle
from test_personal_episode import pair


def test_two_real_student_messages_and_one_teacher_answer():
    bundle, advice = pair()
    bundle['audit']['afterwards'] = 'secret after the pause'
    bundle['reference_library']['future'] = 'more private data'
    question = '  我先往前走半步呢？ '
    req = dialogue_request(bundle, advice, question)
    assert SPATIAL_COACHING in req['messages'][0]['content']
    packet = json.loads(req['messages'][1]['content'])
    assert packet['facts'] == bundle['frame']['facts']
    assert packet['sealed_advice']['immediate_action'] == advice['immediate_action']
    assert 'secret after the pause' not in str(req) and 'more private data' not in str(req)
    assert req['messages'][-1] == dict(role='user', content=question) and req['tools'] == []
    ref = next(iter(packet['facts']))
    teacher = dict(basis='evidence', fact_refs=[ref], reply='先看队友能不能在同一侧跟到你。')
    turn = dialogue_turn(req, dict(answer=teacher))
    followup = dialogue_request(bundle, advice, '那他跟不上呢？', [turn])
    assert followup['messages'][2:] == [dict(role='user', content=question),
        dict(role='assistant', content=teacher['reply']), dict(role='user', content='那他跟不上呢？')]
    for key in ('frame_id', 'answer_sha256', 'source_sha256'):
        with pytest.raises(ValueError, match='another replay decision'):
            dialogue_request(bundle, advice, '接着说', [dict(turn, **{key: 'other'})])


def test_brief_and_unanswerable_question():
    b, selected = contact_bundle()
    b = bind_brief(b, selected)
    req = dialogue_request(b, brief_answer(b['frame']), '后来我杀了对面吗？')
    teacher = dict(basis='limited', fact_refs=[], reply='你问的是之后发生的事，这个时刻只看得到对手刚露头。')
    assert dialogue_turn(req, dict(answer=teacher))['reply'] == teacher['reply']
    for changes in [dict(fact_refs=['future']), dict(basis='evidence'), dict(reply='  '),
                    dict(reply='你先看队友。\n学生：我懂了。'), dict(reply='参见f_0123456789abcdef0123再走。'),
                    dict(student_answer='我同意')]:
        with pytest.raises(ValueError):
            dialogue_turn(req, dict(answer=dict(teacher, **changes)))


def test_invalid_seal_and_mismatched_pov():
    bundle, answer = pair()
    with pytest.raises(ValueError, match='invalid sealed'):
        dialogue_request(bundle, dict(answer, frame_id='another'), '为什么？')
    with pytest.raises(ValueError, match='student question'):
        dialogue_request(bundle, answer, '   ')
    value = dict(entity_id='other', field='personal_client_state', observed_at_seconds=0,
                 temporal_scope='personal_native_observation', value={})
    bundle['frame']['facts']['wrong_player'] = value
    bundle = refresh_identity(bundle)
    with pytest.raises(ValueError, match='perspective'):
        dialogue_request(bundle, dict(answer, frame_id=bundle['frame']['frame_id']), '为什么？')
    value = bundle['frame']['facts']['wrong_player']
    value['observed_at_seconds'] = bundle['frame']['decision']['at_seconds'] + 1
    later = refresh_identity(bundle)
    with pytest.raises(ValueError, match='fact_time'):
        dialogue_request(later, dict(answer, frame_id=later['frame']['frame_id']), '为什么？')
