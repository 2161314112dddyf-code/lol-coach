"""Ask the coach a question at a sealed, single-player replay decision."""
import json
import re

from .decision_contract import validate_decision
from .reasoning_frame import PRIVATE_FIELDS, canonical, digest
from .round_chain import _check_bundle, _source
from .spatial_coaching import CONTROL_COACHING, SPATIAL_COACHING


_TEACHER = (
    '你是陪这位玩家看自己录像的老师。学生可以先说他的打算，也可以质疑原讲稿或连续追问。'
    '直接接他刚说的内容。有道理就解释在什么条件下能做，也可指出原建议需要调整的地方。'
    '开场的两种走法按 sealed_advice.options 的前两项依次呈现。学生说“第二种”可以据此接话；指代不清就问他。'
    '只写你这一轮对学生说的话，给学生留出回答的空间。不要替他回答、猜测他的想法或编他下一句。'
    '局内事实仅引自这一帧 facts，引用编号放在 fact_refs。sealed_advice 是当时的建议，'
    '玩家在对话中自述的操作、意图、后来的结果都是自述，不能改写当时的证据。'
    '历史位置有采样时刻，队伍可见不等于本人注意到；未知的敌方状态不得补全。'
    '比较走法时，把推测的得失和下一眼看什么讲清楚。证据不足就用 limited 指明缺少哪一眼；'
    '问及后来结果时不要剧透，也别把学生的假设说成事实。回复 envelope 只有 answer。' + SPATIAL_COACHING + CONTROL_COACHING
)
_PERSONAL_FIELDS = PRIVATE_FIELDS | {
    'personal_client_state', 'personal_hud_state', 'personal_movement_sample',
    'selected_personal_runes', 'last_observed_personal_build',
}
_SPEAKER = re.compile(r'(?:^|\n)\s*(?:\*{1,2})?(?:学生|学员|玩家|用户|student|user)(?:\*{1,2})?\s*[:：]', re.I)


def student_question(value):
    """Validate input without changing what the student actually said."""
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError('expected a student question of 1 to 4000 characters')
    return value


def _reply(answer, facts):
    if not isinstance(answer, dict) or set(answer) != {'reply', 'basis', 'fact_refs'}:
        raise ValueError('expected a teacher reply, basis and fact_refs')
    reply = answer['reply']
    if not isinstance(reply, str) or not reply.strip() or len(reply) > 4000 or _SPEAKER.search(reply):
        raise ValueError('expected a single teacher reply')
    if re.search(r'\bf_[0-9a-f]{20}\b', reply, re.ASCII):
        raise ValueError('keep internal fact identifiers in fact_refs')
    refs = answer['fact_refs']
    if (not isinstance(refs, list) or any(not isinstance(fid, str) or fid not in facts for fid in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError('invalid frozen fact references')
    if answer['basis'] not in ('evidence', 'limited') or (answer['basis'] == 'evidence' and not refs):
        raise ValueError('a grounded reply requires frozen evidence')
    return dict(reply=reply, basis=answer['basis'], fact_refs=list(refs))


def dialogue_binding(bundle, answer):
    """Identify a validated personal decision, including its originating replay."""
    frame = _check_bundle(bundle)
    if frame['task'].get('personal_action_review') != 'personal-actions/v1':
        raise ValueError('dialogue requires a personal review')
    if validate_decision(answer, frame)['status'] != 'PASS':
        raise ValueError('invalid sealed personal decision')
    return dict(frame_id=frame['frame_id'], answer_sha256=digest(answer), source_sha256=_source(bundle))


def dialogue_request(bundle, answer, question, history=()):
    """Build a file-bridge request from a sealed decision and its own completed dialogue turns."""
    question = student_question(question)
    binding = dialogue_binding(bundle, answer)
    frame = bundle['frame']
    decision = frame['decision']
    # compile_frame and the personal checkpoint builders already apply the observer policy.
    # Only their frozen fact table is eligible; the bundle audit and later session files stay local.
    facts = frame['facts']
    for fact in facts.values():
        value = fact['value']
        when = fact['observed_at_seconds']
        if (not 0 <= when <= fact.get('available_at_seconds', when) <= decision['at_seconds']
                or (fact['field'] in _PERSONAL_FIELDS and fact['entity_id'] != decision['player_entity_id'])
                or (isinstance(value, dict) and value.get('observer_team_id', decision['observer_team_id'])
                    != decision['observer_team_id'])
                or (fact['field'] == 'observer_visibility' and isinstance(value, dict)
                    and value.get('team_id', decision['observer_team_id']) != decision['observer_team_id'])):
            raise ValueError('fact is outside the player perspective')
    advice = {k: answer[k] for k in ('objective', 'change', 'why', 'immediate_action', 'recommendation',
                                     'switch_if', 'follow_through', 'open_questions') if k in answer}
    if 'options' in answer:
        advice['options'] = [{k: option[k] for k in ('id', 'action', 'preconditions', 'gains', 'costs',
                            'abort_signals', 'fact_refs') if k in option} for option in answer['options']]
    packet = dict(binding=binding, decision=decision, facts=facts, sealed_advice=advice,
                  lineup=[{k: hero[k] for k in ('entity_id', 'champion', 'relation')} for hero in frame['lineup']])
    if frame['task'].get('personal_grounding'):
        from .decision_grounding import decision_grounding
        packet['grounding'] = decision_grounding(frame)
    messages = [dict(role='system', content=_TEACHER), dict(role='user', content=canonical(packet))]
    for turn in history:
        if not isinstance(turn, dict) or any(turn.get(k) != v for k, v in binding.items()):
            raise ValueError('history belongs to another replay decision')
        player_line = student_question(turn.get('question'))
        old_reply = _reply({k: turn.get(k) for k in ('reply', 'basis', 'fact_refs')}, facts)
        messages.extend([dict(role='user', content=player_line), dict(role='assistant', content=old_reply['reply'])])
    messages.append(dict(role='user', content=question))
    properties = dict(reply=dict(type='string', minLength=1, maxLength=4000),
                      basis=dict(enum=['evidence', 'limited']),
                      fact_refs=dict(type='array', items=dict(enum=list(facts)), uniqueItems=True)
                                if facts else dict(type='array', maxItems=0))
    return dict(messages=messages, tools=[], response_schema=dict(type='object', properties=properties,
                required=list(properties), additionalProperties=False))


def dialogue_turn(request, response):
    """Check one actual model response before adding it to the student's transcript."""
    if not isinstance(response, dict) or set(response) != {'answer'}:
        raise ValueError('expected an answer from the coach')
    messages = request['messages']
    packet = json.loads(messages[1]['content'])
    reply = _reply(response['answer'], packet['facts'])
    return dict(**packet['binding'], question=student_question(messages[-1]['content']), **reply)
