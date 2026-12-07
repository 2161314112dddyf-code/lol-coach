from lol_coach.jungle_departure import empty_camp_claim_errors, jungle_departure, known_empty_camps
from lol_coach.movement_1622 import RED_JUNGLE_REPLAY, VERSION
from lol_coach.reasoning_frame import digest


def recent_blue(at=110.513):
    d=dict(at_seconds=at,build=VERSION,observer_team_id=200,player_entity_id='p')
    observed=78.75
    r=dict(entity_id='p',field='personal_jungle_camp_observation',temporal_scope='historical_personal_camp_hud',
           observed_at_seconds=observed,value=dict(observer_team_id=200,camp='blue',locator='ChaosBlueBuff1',
                                                  state='cleared',reward_time_seconds=78.679))
    fid='f_'+digest(r)[:20]
    return dict(decision=d,task={'review_origin':{'replay_sha256':RED_JUNGLE_REPLAY}},
                personal_camp_fact_ids=[fid],facts={fid:r})


def test_dated_clear_excludes_same_camp_but_not_an_enemy_camp_or_ward():
    frame=recent_blue()
    g=dict(perspective={'assigned_role':'JUNGLE','team':200},known_empty_camps=known_empty_camps(frame),
           relative_positions={'command':dict(at=110.513,fact_id='p',start=[11038,8674])})
    row,=g['known_empty_camps']
    assert (row['camp'],row['floor_seconds'],row['remaining_at_least'])==('blue',298,266.17)
    coords=jungle_departure(frame['decision'],g)['choices']
    assert coords[0]['locator']=='ChaosWolves1'
    assert all(c['locator']!='ChaosBlueBuff1' and '营地中心' in c['landmark_type'] for c in coords)
    assert empty_camp_claim_errors('$.action','没有活狼就改走蓝区入口，仍先确认再攻击。',g)
    assert not empty_camp_claim_errors('$.action','可以经过蓝区放眼，不为刷野。',g)
    assert not empty_camp_claim_errors('$.action','队友确认可以入侵后，去敌方蓝区核对有无活野。',g)


def test_timer_never_peeks_ahead_or_predicts_a_live_respawn():
    assert not known_empty_camps(recent_blue(at=77))
    assert not known_empty_camps(recent_blue(at=376.679))
    f=recent_blue()
    f['task']['review_origin']['replay_sha256']='not-a-calibrated-source'
    assert not known_empty_camps(f)
