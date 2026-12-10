import json

import pytest

from lol_coach import coach_edition as ce


def chapter(**over):
    base = {
        'title': '先回女警身边再找机会', 'situation': '女警在你南边，塔姆刚在同一个屏幕内露头。' * 3,
        'call': '停下朝东的指令，先折回女警一侧。', 'why': ['理由一' * 140, '理由二' * 140],
        'matchup_note': '按技能资料，塔姆Q射程900。', 'if_then': [{'see': '看到大嘴前压', 'do': '准备W'} ,
                                                         {'see': '看到塔姆靠近', 'do': '和女警一起退'}],
        'next_look': '先看女警的位置', 'plan_ahead': ['先回到女警身边的己方小兵一侧', '等大嘴为补刀前压时再看W能不能跟上'],
        'common_mistake': '最常见的错是顺着旧指令继续走，让塔姆有机会先手。' * 2,
        'attack_window': {'verdict': '有条件可以打', 'when': '塔姆不在大嘴身边且女警同屏', 'how': '用W晕大嘴，女警跟输出',
                          'risk': '塔姆从侧面吞走大嘴反打'}, 'review': {'what_you_did': '你实际朝南走了一段。' * 5, 'verdict_label': '做得对',
                                            'verdict': '方向和建议一致。' * 10, 'takeaway': '下局先看射手再动。' * 4},
        'limits': '回放不能证明技能是否命中。', 'habit_tags': ['离开射手身边'],
    }
    base.update(over)
    return base


def test_compass_uses_east_x_north_z():
    assert ce.compass(10, 0) == '东'
    assert ce.compass(0, 10) == '北'
    assert ce.compass(-10, -10) == '西南'
    assert ce.compass(0, 0) == '原地'


def test_localise_replaces_english_ids():
    assert ce.localise('朝Caitlyn靠，别追KogMaw') == '朝女警靠，别追大嘴'
    assert ce.localise('TahmKench') == '塔姆'


def test_program_check_refuses_new_numbers_and_english_names():
    c = chapter(call='走约777码回到Caitlyn身边，先折回女警一侧。')
    problems = ce.program_check(c, {'900'}, has_review=True)
    assert any('777' in p for p in problems)
    assert any('Caitlyn' in p for p in problems)


def test_program_check_accepts_known_numbers():
    assert ce.program_check(chapter(), {'900'}, has_review=True) == []


def test_program_check_review_presence_follows_evidence():
    assert any('review' in p for p in ce.program_check(chapter(review=None), {'900'}, has_review=True))
    assert any('review' in p for p in ce.program_check(chapter(), {'900'}, has_review=False))


def test_program_check_requires_substance():
    short = chapter(why=['短理由一二三四五六', '短理由七八九十一二'], situation='女警在南边，塔姆露头了，要小心一点。',
                    review=None)
    assert any('太短' in p for p in ce.program_check(short, {'900'}, has_review=False))


def test_execution_summary_reports_direction_band_and_pings():
    execution = {'decision_at': 365.0, 'observed_through': 381.0, 'player_entity_id': 'me', 'actual': {
        'a': {'kind': 'own_position_and_command', 'at': 365.1, 'observed_xz': [1000, 1000],
              'command_xz': [[1000, 1000], [2000, 1000]]},
        'b': {'kind': 'own_position_and_command', 'at': 380.0, 'observed_xz': [1000, 0]},
        'c': {'kind': 'nearby_opponent_seen_by_team', 'at': 370.0, 'champion': 'TahmKench',
              'distance_world_units': 1207.8},
        'd': {'kind': 'map_ping_sent', 'at': 378.0, 'actor_id': 'me', 'ping_kind': 'push'},
        'e': {'kind': 'map_ping_sent', 'at': 379.0, 'actor_id': 'ally', 'ping_kind': 'danger'}}}
    s = ce.execution_summary(execution, 'me')
    assert '朝南' in s['本人移动'] and '1000码' in s['本人移动']
    assert s['第一条点地指令'] == '朝东'
    assert s['附近出现的对手'] == ['6:10 队伍看到塔姆，距你约1208码（同一个屏幕内）']
    assert s['你发的信号'] == ['6:18 推进']


class Fake:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []
        self.usage = []

    def ask(self, system, payload, schema):
        self.calls.append(payload)
        return self.answers.pop(0)


def course_with(stop):
    return {'stops': [stop], 'lineup': [], 'kits': {'塔姆': {'技能': {'Q': {'射程': 900}}}}, 'local_champion': '潘森'}


def stop(executed=True):
    return ce.Stop(1, '06:05', {'objective': '回女警身边'}, {'available': True}, {},
                   {'本人移动': '朝南'} if executed else None)


def test_write_chapter_retries_with_reviewer_feedback_then_accepts():
    first = chapter(call='塔姆已经交了W，先折回女警一侧。')
    second = chapter()
    writer = Fake([first, second])
    reviewer = Fake([{'problems': [{'quote': '塔姆已经交了W', 'kind': 'A', 'why': '材料没有'}]}, {'problems': []}])
    r = ce.write_chapter(course_with(stop()), stop(), writer, reviewer)
    assert r.accepted and r.chapter == second
    assert writer.calls[1]['上一稿被退回的原因'] == ['「塔姆已经交了W」：材料没有']


def test_write_chapter_ignores_reviewer_quotes_not_in_text():
    writer = Fake([chapter()])
    reviewer = Fake([{'problems': [{'quote': '讲稿里没有这句话', 'kind': 'A', 'why': 'x'}]}])
    r = ce.write_chapter(course_with(stop()), stop(), writer, reviewer)
    assert r.accepted and r.attempts[0]['unquoted'] == 1


def test_write_chapter_reports_failure_after_rounds():
    bad = chapter(call='走约777码，先折回女警一侧。')
    r = ce.write_chapter(course_with(stop()), stop(), Fake([bad] * 3), Fake([]))
    assert not r.accepted and len(r.attempts) == 3


def test_render_marks_unaccepted_and_lists_diagnosis():
    results = [ce.ChapterResult(1, '06:05', chapter(), [], True), ce.ChapterResult(2, '07:34', chapter(), [], False)]
    diagnosis = {'problems': [{'title': '离开射手', 'evidence': '第1停和第2停都离开了女警。', 'stops': [1, 2],
                               'why_it_matters': '射手会被单独留给对面。', 'drill': '每次点地前先看女警。'}] * 3,
                 'strengths': [{'point': '信号发得及时', 'stops': [1]}], 'next_game_focus': '先看射手再动。'}
    text = ce.render({}, results, diagnosis)
    assert '整局诊断' in text and '第1停（06:05）' in text
    assert text.count('仍有审稿意见未解决') == 1


def test_schemas_are_valid_json_schema():
    jsonschema = pytest.importorskip('jsonschema')
    for schema in (ce.CHAPTER_SCHEMA, ce.REVIEW_SCHEMA, ce.DIAGNOSIS_SCHEMA):
        jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(json.loads(json.dumps(chapter())), ce.CHAPTER_SCHEMA)


def test_execution_summary_flags_jump_to_fountain():
    execution = {'decision_at': 564.0, 'observed_through': 593.0, 'player_entity_id': 'me', 'actual': {
        'a': {'kind': 'own_position_and_command', 'at': 583.0, 'observed_xz': [9000, 9000], 'command_xz': [[9000, 9000]]},
        'b': {'kind': 'own_position_and_command', 'at': 591.0, 'observed_xz': [394, 462]}}}
    s = ce.execution_summary(execution, 'me')
    assert s['第一条点地指令'] == '点在脚下（相当于停下）'
    assert '落点在己方泉水' in s['位置跳变'][0] and '很可能是回城' in s['位置跳变'][0]


def test_classify_jump_by_silent_gap():
    assert '回城' in ce.classify_jump(8.02, 12814, True)
    assert '阵亡' in ce.classify_jump(16.0, 10921, True)
    assert '潘森大招' in ce.classify_jump(2.21, 5245, False, 'Pantheon')
    assert '无法判断' in ce.classify_jump(2.21, 5245, False, 'Caitlyn')
    assert '无法判断' in ce.classify_jump(0.03, 4252, False, 'Pantheon')


def test_slow_average_gap_into_fountain_still_counts_as_a_jump():
    execution = {'decision_at': 806.0, 'observed_through': 836.0, 'player_entity_id': 'me', 'actual': {
        'a': {'kind': 'own_position_and_command', 'at': 811.4, 'observed_xz': [11284, 1290]},
        'b': {'kind': 'own_position_and_command', 'at': 827.4, 'observed_xz': [394, 462]}}}
    s = ce.execution_summary(execution, 'me')
    assert '很可能是阵亡' in s['位置跳变'][0]


def test_answer_routes_questions_to_the_matching_part_of_the_chapter():
    from lol_coach.coach_edition import answer
    chapter = {'call': '先折回。', 'why': ['女警血少'], 'if_then': [{'see': '大嘴前压', 'do': '留W'}],
               'next_look': '看女警', 'plan_ahead': ['回线'], 'common_mistake': '追太深', 'matchup_note': '',
               'limits': '看不到技能', 'review': None,
               'attack_window': {'verdict': '这一停不该打', 'when': '无', 'how': '无', 'risk': '被包'}}
    assert '女警血少' in answer(chapter, '为啥这么走')
    assert '这一停不该打' in answer(chapter, '能不能打？')
    assert '看到大嘴前压，就留W' in answer(chapter, '万一他们压上来呢')
    assert answer(chapter, '我当时做得对吗') is None  # no review in this chapter
    assert answer(chapter, '对线怎么想') is None  # empty matchup note
    assert answer(None, '为什么') is None and answer(chapter, '金币多少') is None


def test_own_state_marks_the_death_after_a_stop_and_the_respawn_before_the_next():
    from lol_coach.coach_edition import own_state_notes
    alive = {'level': 4, 'is_dead': False, 'respawn_timer_seconds': None}
    dead = {'level': 4, 'is_dead': True, 'respawn_timer_seconds': 12.0}
    samples = [(300.0, alive), (320.0, dead), (740.0, dict(alive, level=6))]
    before = own_state_notes(samples, 269.5, 365.0)
    assert '5:00 时你还活着，5:20 时已阵亡' in before['这一停之后阵亡'] and '5:32' in before['这一停之后阵亡']
    after = own_state_notes(samples, 365.0, 381.0)
    assert '5:32' in after['刚复活'] and '暂停前最近一次' not in after
    assert own_state_notes(samples, 600.0, 700.0) is None
    assert own_state_notes(samples, 739.0, 800.0)['这一停之后的采样'] == '12:20 你 6 级，活着'
    assert own_state_notes([], 10, 20) is None


def test_own_state_samples_require_their_checksums(tmp_path):
    import pytest
    from lol_coach.coach_edition import own_state_samples
    from lol_coach.reasoning_frame import digest
    value = {'level': 4, 'is_dead': False, 'respawn_timer_seconds': None, 'inventory': [], 'creep_score': 0,
             'summoner_spells': ['Ignite', 'Flash'],
             'rune_ids': {'keystone': 8010, 'primaryRuneTree': 8000, 'secondaryRuneTree': 8400}}
    row = {'source': 'native_replay_liveclient_allplayers_self', 'time': 300.0, 'value': value,
           'sha256': digest(dict(replay='r', team=100, entity='0x1', time=300.0, value=value))}
    folder = tmp_path / 'r' / '0x1'
    folder.mkdir(parents=True)
    receipt = {'schema': 'own-replay-state/v1', 'source_sha256': 'r', 'entity_id': '0x1', 'team_id': 100,
               'samples': [row]}
    (folder / 'native_replay_liveclient_allplayers_self.json').write_text(json.dumps(receipt), encoding='utf-8')
    assert own_state_samples(tmp_path, 'r', '0x1', 100) == [(300.0, value)]
    assert own_state_samples(tmp_path, 'r', '0x2', 100) == []
    with pytest.raises(ValueError):
        own_state_samples(tmp_path, 'r', '0x1', 200)
    row['value'] = dict(value, level=5)
    (folder / 'native_replay_liveclient_allplayers_self.json').write_text(json.dumps(receipt), encoding='utf-8')
    with pytest.raises(ValueError):
        own_state_samples(tmp_path, 'r', '0x1', 100)
