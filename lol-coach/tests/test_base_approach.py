from lol_coach.base_approach import camp_clock_errors, command_to_base, old_command_claim_errors, opening_route_errors
from lol_coach.relative_positions import bearing
from lol_coach.jungle_departure import jungle_departure, waiting_only_errors


def test_map_side_and_patch_bind_the_meaning_of_return_to_base():
    start,goal=[8958,9494],[7752,7642]
    cmd=dict(start=start,goal=goal,at=1374.44,fact_id='own',**bearing(start,goal))
    red=command_to_base({'build':'16.22.836.1077','observer_team_id':200},cmd)
    blue=command_to_base({'build':'16.22.836.1077','observer_team_id':100},cmd)
    assert red['endpoint_distance_change']>0 and blue['endpoint_distance_change']<0
    assert command_to_base({'build':'unknown','observer_team_id':200},cmd) is None
    ground={'relative_positions':{'command':cmd,'command_to_own_base':red}}
    assert old_command_claim_errors('$.objective','沿上一条撤离指令方向往己方内侧走',ground)
    assert not old_command_claim_errors('$.objective','可以先沿原路避开贴身的敌人。',ground)
    assert not old_command_claim_errors('$.objective','原方向并非朝己方基地，先用画面检查安全路线。',ground)
    ground['relative_positions']['command_to_own_base']=blue
    assert not old_command_claim_errors('$.objective','沿上一条撤离指令方向往己方内侧走',ground)


def test_zero_length_old_order_can_be_stopped_without_ascribing_a_direction():
    ground={'relative_positions':{'command':{'gap':0}}}
    assert old_command_claim_errors('$.objective','别按旧指令单独往东冲',ground)
    assert not old_command_claim_errors('$.objective','若能控制，可以新下指令往东撤',ground)


def test_historical_camp_clock_does_not_become_its_age():
    camps=[{'age_seconds':881},{'age_seconds':859}]
    assert camp_clock_errors('$.objective','两个营地只是78—101秒前的清除记录',camps)
    assert not camp_clock_errors('$.objective','两个营地是859—881秒前的清除观测',camps)


def test_jungler_can_walk_before_the_first_camp_spawns():
    d=dict(at_seconds=0)
    p=dict(assigned_role='JUNGLE')
    assert opening_route_errors('$.objective','没有活野怪就停在当前可确认安全的位置',d,p)
    assert not opening_route_errors('$.objective','在商店准备后往首营走，到场确认野怪已出生才攻击',d,p)


def test_jungle_route_candidates_are_own_side_landmarks_not_inferred_camp_presence():
    ground=dict(perspective={'assigned_role':'JUNGLE'},relative_positions={'command':None})
    for team,label in ((100,'Order'),(200,'Chaos')):
        d=dict(at_seconds=0,build='16.22.836.1077',observer_team_id=team)
        p=jungle_departure(d,ground)
        assert {r['camp'] for r in p['choices']}=={'blue','red'}
        assert all(r['locator'].startswith(label) and r['scheduled_first_spawn']==55 for r in p['choices'])
        assert all('alive' not in r and 'arrives_at' not in r for r in p['choices'])
    d.update(at_seconds=190)
    assert jungle_departure(d,ground) is None
    ground['relative_positions']['command']={'at':189.8,'fact_id':'own','start':[11030,6992]}
    assert jungle_departure(d,ground)['choices'][0]['locator']=='ChaosBlueBuff1'
    d['build']='unsupported'
    assert jungle_departure(d,ground) is None


def test_waiting_and_watching_can_be_one_option_with_an_observable_alternative():
    g={'jungle_departure':{'control':'unknown'}}
    options=[{'action':'没有可见目标就原地等下一屏。'},{'action':'看不到活野就停在当前区域。'}]
    assert waiting_only_errors({'options':options},g)
    options[1]['action']='能操作就朝可见队友的方向走，看不到目标时先原地等一秒。'
    assert not waiting_only_errors({'options':options},g)
