from lol_coach.observable_claims import replace_observation, verified_observation
from lol_coach.teaching_phase import asks_for_visible_check, remove_editor_comment
from test_position_observations import position_input


def test_only_disputed_measurement_changes_and_same_team_can_recompute_it():
    _,w=position_input()
    w.update(bounded_observations=True,observer_states={'e':dict(visible=False)})
    phrase='女警在你南侧，离你还有100码。'
    row=dict(field='$.recommendation.why',text=phrase+'等下路能安全接线，再去找中路机会。')
    corrected=replace_observation(w,row,phrase)
    assert '相距20码' in corrected and verified_observation(w,row,corrected)
    assert not verified_observation(w,row,corrected.replace('20码','200码'))
    assert not verified_observation(w,row,corrected.rstrip('。')+'，所以她肯定会来。')
    assert replace_observation(w,{**row,'text':phrase},phrase) is None
    assert replace_observation(w,{**row,'field':'$.immediate_action'},phrase) is None
    for qualifier in ('如果','己方已击杀','绝对保证'):
        wrong=qualifier+phrase
        assert replace_observation(w,{**row,'text':wrong+row['text']},wrong) is None


def test_screen_check_and_editor_feedback_are_distinct_from_current_enemy_locations():
    p='$.continuation.reason'
    assert asks_for_visible_check(p,'下路威胁位置需画面确认后判断。')
    assert not asks_for_visible_check(p,'下路威胁位置均已由画面确认。')
    assert not asks_for_visible_check(p,'塔姆已经走进草里，下路威胁位置需画面确认后判断。')
    assert not asks_for_visible_check(p,'隐身敌人的精确位置需小地图确认。')
    assert asks_for_visible_check(p,'看队友下一步有没有跟过来。',next_observation=True)
    assert not asks_for_visible_check(p,'看队友下一步有没有跟过来，他已经到了。',next_observation=True)
    assert remove_editor_comment('先看下路。——证据不足，无法支撑该判断，原句结论性过强。等女警靠近。')=='先看下路。等女警靠近。'


def test_obscured_route_requires_a_positive_sighting_of_the_blocker_elsewhere():
    from lol_coach.observable_claims import sight_condition
    _,w=position_input()
    w.update(bounded_observations=True,observer_states={'e':dict(visible=False)})
    path='$.options[1].preconditions[0]'
    original='塔姆肯奇没有出现在你和女警之间。'
    qualified=sight_condition(w,path,original)
    assert qualified and '只有亲眼看见塔姆在别处' in qualified and sight_condition(w,path,qualified)==qualified
    assert sight_condition(w,'$.recommendation.why',original) is None
    assert sight_condition(w,path,'女警没有出现在你和塔姆之间。') is None
    assert sight_condition(w,path,original+'所以一定安全。') is None


def test_two_hero_distances_from_the_player_do_not_become_distance_between_the_heroes():
    _,w=position_input()
    w.update(bounded_observations=2,observer_states={'e':dict(visible=True)})
    w['heroes']['e']['last_position']=dict(xz=[0,7],age=2.2,at=7.8)
    w['sample_pairs']['current']['e']=dict(own_at=8,peer_at=7.8,gap=7,direction='北',fresh=False)
    phrase='女警距本人约200码，塔姆也在本人身边约500码。'
    entry=dict(field='$.continuation.reason',text=phrase+'等两个人重新出现，再决定是否接应。')
    revised=replace_observation(w,entry,phrase)
    assert '你在8.00秒、女警在7.00秒' in revised and '你在8.00秒、塔姆在7.80秒' in revised
    assert '相距20码' in revised and '相距7码' in revised
