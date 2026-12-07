import json

import pytest

from lol_coach.classroom_edition import EDITS, classroom_checkpoint
from lol_coach.classroom_exports import LESSONS, ORIGINALS, export_classroom_edition, verify_classroom_exports
from lol_coach.classroom_view import step_detail
from lol_coach.dialogue_session import load_checkpoint
from lol_coach.execution_review import historical_cast_errors
from lol_coach.player_review import write_player_review
from scripts.prepare_classroom_edition import publish
from test_dialogue_session import sealed_session


def test_edition_keeps_seal_and_checks_original_and_evidence(tmp_path):
    source, dest = tmp_path/'original', tmp_path/'edition'
    bundle, answer = sealed_session(source)
    fact = next(iter(bundle['frame']['facts']))
    edit = dict(step=1, phase='decision', old=answer['immediate_action'],
                new='先确认队友能靠，再落控制。', reason='接应要能到场。', fact_ids=[fact])
    with pytest.raises(ValueError, match='举证'):
        publish(source, [dict(edit, fact_ids=['actual_future'])], dest)
    with pytest.raises(ValueError, match='对应原句'):
        publish(source, [dict(edit, old='原稿里没有这句话')], dest)
    assert not dest.exists()
    publish(source, [edit], dest)
    assert load_checkpoint(source, 1) == load_checkpoint(dest, 1)
    assert step_detail(dest, 1)['lesson']['first_step'] == edit['new']
    assert classroom_checkpoint(dest, 1)[1]['facts_used'] == answer['facts_used']
    path = dest/EDITS
    proof = json.loads(path.read_bytes())
    proof['changes']['1']['decision']['source_sha256'] = '0'*64
    path.write_text(json.dumps(proof), encoding='utf8')
    with pytest.raises(ValueError, match='与原文不匹配'):
        step_detail(dest, 1)
    proof['manifest_sha256'] = '0'*64
    path.write_text(json.dumps(proof), encoding='utf8')
    with pytest.raises(ValueError, match='另一份会话清单'):
        classroom_checkpoint(dest, 1)


def test_walk_orders_do_not_timestamp_ultimate_but_future_checks_are_fine():
    evidence = {'1': {'kind':'own_position_and_command'}}
    assert historical_cast_errors({'lesson':'先把自己R落点指令的时间对上。'}, evidence)
    assert historical_cast_errors({'tradeoff':'与15.6秒的落点指令时间相邻。'}, evidence)
    assert not historical_cast_errors({'lesson':'下次开大前先确认落点。只有走位指令，无法确定R落点指令的时间。'}, evidence)
    claim = {'tradeoff':'与15.6秒的大招落点指令时间相邻。'}
    assert historical_cast_errors(claim, {'x':dict(kind='own_cast_position',ability_slot='Q',seconds_after_pause=15.6)})
    assert historical_cast_errors(claim, {'x':dict(kind='own_cast_position',ability_slot='R',seconds_after_pause=11)})


def test_positions_do_not_establish_safe_entrance_or_only_route():
    from lol_coach.teaching_evidence import area_visibility_errors
    assert area_visibility_errors('$.immediate_action','先随杰斯走同一条安全入口。')
    assert area_visibility_errors('$.immediate_action','站在对面突进到女警的必经一侧。')
    assert not area_visibility_errors('$.immediate_action','先确认有视野，再和杰斯走这条安全入口。')
    assert not area_visibility_errors('$.immediate_action','杰斯同向且入口看得见，再压过去。')


def test_publication_rechecks_the_corrected_text_before_exposing_the_directory(tmp_path):
    source, dest = tmp_path/'sealed', tmp_path/'edition'
    bundle, answer = sealed_session(source)
    fact = next(iter(bundle['frame']['facts']))
    edit = dict(step=1, phase='decision', old=answer['immediate_action'], new='跟队友走同一条安全入口。',
                reason='换一个入口。', fact_ids=[fact])
    with pytest.raises(ValueError, match='当前授课校验'):
        publish(source, [edit], dest)
    assert not dest.exists()


def test_player_documents_follow_the_public_edition_and_preserve_originals(tmp_path):
    source, edition = tmp_path / 'source', tmp_path / 'published'
    bundle, answer = sealed_session(source)
    old = answer['immediate_action']
    new = '先等队友打得到同一个人再控。'
    original = ('原封存答卷　' + old).encode('utf-8')
    for name in ['player-review.md', 'review.md', LESSONS]:
        (source / name).write_bytes(original)
    edit = dict(step=1, phase='decision', old=old, new=new, reason='接应距离尚待确认。',
                fact_ids=[next(iter(bundle['frame']['facts']))])
    publish(source, [edit], edition)
    assert not (edition / 'execution-review.md').exists()
    for name in ['player-review.md', 'review.md', LESSONS]:
        assert (edition / ORIGINALS / name).read_bytes() == original
        assert new in (edition / name).read_text(encoding='utf-8')
        assert old not in (edition / name).read_text(encoding='utf-8')
    first = (edition / 'player-review.md').read_bytes()
    export_classroom_edition(edition)
    assert (edition / 'player-review.md').read_bytes() == first
    assert (edition / ORIGINALS / 'player-review.md').read_bytes() == original
    custom = write_player_review(edition, tmp_path / 'copy.md')
    assert custom.read_bytes() == first
    assert custom.with_suffix('.lessons.json').read_bytes() == (edition / LESSONS).read_bytes()
    (edition / 'player-review.md').write_bytes(original)
    with pytest.raises(ValueError, match='玩家导出与课堂内容不一致'):
        verify_classroom_exports(edition)


def test_scoped_edit_preserves_sign_of_distance_change(monkeypatch):
    from lol_coach import scoped_coaching as coaching
    fact = '若伊泽瑞尔停在采样点，原指令终点与其间距将拉远约 336 码'
    selected = coaching.Focus('command',(fact,),('self','ally','command'))
    monkeypatch.setattr(coaching,'conflict_remains',lambda frame, reply: False)
    assert coaching.acceptable_edit({},selected,'继续直走靠近他','若他不动，走完会拉开约336码。')
    assert not coaching.acceptable_edit({},selected,'继续直走靠近他','若他不动，走完会缩短约336码。')


def test_fresh_brief_has_a_distinct_reason_on_its_model_wire():
    from lol_coach.brief_update import bind_brief, validate_brief
    from lol_coach.decision_contract import output_schema
    from lol_coach.reasoning_frame import canonical
    from lol_coach.round_model_format import prepare_round_request, expand_round_response
    from lol_coach.brief_update import brief_context
    from lol_coach.personal_episode import refresh_identity
    from test_brief_update import answer, contact_bundle
    original, selected = contact_bundle()
    original['frame']['task']['teaching_evidence_version'] = 'test'
    frame = bind_brief(refresh_identity(original), selected)['frame']
    context = brief_context(frame)
    request = dict(messages=[dict(role='system',content=''),dict(role='user',content=canonical(context))],
                   response_schema=output_schema(frame))
    _, wire = prepare_round_request(request)
    assert '判断理由' in wire['required']
    brief = answer(frame)
    del brief['why']
    assert validate_brief(brief, frame)['status'] == 'FAIL'
    assert validate_brief(dict(brief,why=brief['change']), frame)['status'] == 'FAIL'
    why = '对手刚露头，先留退路才能等队友靠近。'
    label = 'E'+str(list(context['facts']).index('sighting')+1)
    reply = dict(本人第一步=brief['immediate_action'],何时换手=brief['switch_if'],计划关系=brief['disposition'],
                 判断理由=why,证据编号=[label])
    actual = expand_round_response(request, reply)['answer']
    assert actual == dict(brief, why=why)
    assert validate_brief(actual, frame)['status'] == 'PASS'
