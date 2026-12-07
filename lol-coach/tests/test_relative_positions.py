from lol_coach.relative_positions import bearing, command_path_spacing, contradicted_widening, relation_errors, scene_positions
from lol_coach.teaching_evidence import EVIDENCE_VERSION


def row(field,who,t,**value):
    return dict(field=field,entity_id=who,observed_at_seconds=t,unit='map11_world_xz',value=value)


def test_route_direction_does_not_locate_someone_who_might_appear_on_it():
    frame=dict(task={},decision=dict(player_entity_id='self',at_seconds=10),lineup=[dict(champion='Pantheon',entity_id='self')])
    view=dict(public_deaths=[],command=None,own_to_hero=[dict(champion='KogMaw',direction='东北',dx=1122,dz=866)])
    path='$.options[0].abort_signals[1]'
    assert not relation_errors(path,'塔姆肯奇或大嘴出现在你南向路线前方。',frame,view)
    assert not relation_errors(path,'大嘴出现在你西南向路线前方。',frame,view)
    assert not relation_errors(path,'塔姆或大嘴出现在你南侧或西侧的退路上。',frame,view)
    assert relation_errors(path,'大嘴已经出现在你南侧。',frame,view)
    assert relation_errors(path,'大嘴现在在你南侧。',frame,view)
    assert relation_errors(path,'大嘴现在在你西南侧。',frame,view)


def test_missing_ally_rank_preserves_the_wave_and_safe_teammate_conditions():
    from lol_coach.relative_positions import qualify_missing_ally_rank
    frame=dict(decision=dict(player_entity_id='self'),lineup=[dict(entity_id='a',champion='Aatrox',relation='ally')])
    relations=dict(ally_comparison=dict(status='unavailable',nearest_sampled=[]),own_to_hero=[])
    original='下路只看到己方兵，不能据此判断女警安全。当前能互相照应的最近队友是阿托克斯。'
    fixed=qualify_missing_ally_rank(original,frame,relations)
    assert fixed.startswith(original.split('。')[0]+'。') and '双方没有同时的位置采样' in fixed and '阿托克斯' not in fixed
    conditional='如果下一眼确认最近队友是阿托克斯，就看他有没有向你靠。'
    assert qualify_missing_ally_rank(conditional,frame,relations)==conditional
    relations['ally_comparison']=dict(status='complete',nearest_sampled=['Aatrox'])
    assert qualify_missing_ally_rank(original,frame,relations)==original


def test_route_minimum_uses_each_waypoint_and_does_not_treat_an_endpoint_as_monotonic():
    vector = dict(fact_ids=['own','ally'], command_gap_if_target_stays={'delta':1.4})
    cmd = dict(fact_id='move',start=[0,0],goal=[4,4])
    facts = {'move':row('personal_movement_sample','self',10,start_xz=[0,0],commanded_path_xz=[[0,0],[4,0],[4,4]]),
             'ally':row('allied_path_start_sample','ally',10,xz=[2,1])}
    assert command_path_spacing(facts,cmd,vector) == dict(minimum_distance=1,contains_approach=True,contains_separation=True)
    facts['ally']['value']['xz'] = [-1,-1]
    assert command_path_spacing(facts,cmd,vector) == dict(minimum_distance=1.4,contains_approach=False,contains_separation=True)
    assert command_path_spacing(facts,cmd,{**vector,'command_gap_if_target_stays':None}) is None


def test_a_stationary_target_and_uninterrupted_route_are_distinct_from_actual_movement():
    cmd = dict(fact_id='move', start=[0,0], goal=[400,400])
    vector = dict(champion='Caitlyn',gap=224,fact_ids=['p','a'],command_gap_if_target_stays={'endpoint_gap':361})
    frame = {'facts':{'move':row('personal_movement_sample','p',10,start_xz=[0,0],commanded_path_xz=[[400,0],[400,400]]),
                      'a':row('allied_path_start_sample','a',10,xz=[200,100])}}
    scene = dict(command=cmd,own_to_hero=[vector])
    assert contradicted_widening('沿原指令走，女警不动，你与她的间距会继续拉大。',frame,scene) == (vector,100)
    assert contradicted_widening('女警不动，按原指令走到终点会更远。',frame,scene) is None
    assert contradicted_widening('若女警也在后撤，沿原指令走间距可能持续拉大。',frame,scene) is None


def test_absolute_axes_do_not_flip_between_red_and_blue_or_certify_arrival():
    for team in (100,200):
        frame={'decision':dict(at_seconds=20,observer_team_id=team,player_entity_id='p'),
               'lineup':[dict(entity_id=k,champion=name,relation=side) for k,name,side in
                         [('p','Pantheon','ally'),('a','Ahri','ally'),('d','Darius','enemy')]]}
        rows=[('p',row('allied_path_start_sample','p',20,xz=[2000,2000])),
              ('a',row('allied_path_start_sample','a',19.5,xz=[2800,1900])),
              ('c',row('personal_movement_sample','p',20,start_xz=[2000,2000],commanded_path_xz=[[2434,1800]])),
              ('d',row('observer_visibility','d',20,team_id=team,visible=True,last_observed_position={'sampled_at':19.8,'xz':[1700,2000]}))]
        p=scene_positions(frame,rows,include_team=True)
        assert p['command']['direction']=='东南' and p['command']['gap']>0
        ally,enemy=p['own_to_hero']
        assert ally['direction']=='东' and enemy['command_gap_if_target_stays']['change']=='拉远'
        for incorrect in ('西行命令继续朝 Ahri 方向靠','向西侧往 Ahri 的方向靠拢','Ahri 距本人约 806 码、在西北'):
            assert relation_errors('$.objective',incorrect,frame,p)
        assert not relation_errors('$.objective','向东靠近 Ahri；到场时间仍需确认。',frame,p)
        for update in (
            row('observer_visibility','d',20.01,team_id=team,visible=False),
            row('observer_visibility','d',20.01,team_id=team,visible=True,last_observed_position={'sampled_at':15,'xz':[1700,2000]}),
        ):
            assert all(x['champion']!='Darius' for x in scene_positions(frame,rows+[('new',update)],include_team=True)['own_to_hero'])


def test_command_endpoint_distances_are_not_the_amount_closed_against_each_target():
    from lol_coach.relative_positions import _endpoint_used_as_change
    geometry = dict(command={'start':[13526,3018],'goal':[13780,3432]}, own_to_hero=[
        dict(champion='TahmKench',gap=390.2,command_gap_if_target_stays=dict(endpoint_gap=243.2,delta=-147.0)),
        dict(champion='KogMaw',gap=908.8,command_gap_if_target_stays=dict(endpoint_gap=616.9,delta=-291.9))])
    wrong = '若女警不跟，按采样到指令终点你会离她约1009码，且更靠近TahmKench约243码、KogMaw约617码。'
    reasons = list(_endpoint_used_as_change(wrong, geometry))
    assert len(reasons)==2 and '间距缩短147码' in reasons[0] and '间距缩短291.9码' in reasons[1]
    assert list(_endpoint_used_as_change('沿原指令走完，与塔姆的间距缩短约243码。',geometry))
    for sound in ('若两人各自留在采样点，走到指令终点距塔姆约243码、距大嘴约617码。',
                  '若对手不动，走到指令终点会更靠近塔姆约147码、KogMaw约292码。',
                  '若大嘴主动靠近塔姆约243码，再看能否出手。',
                  '走到指令终点后，若大嘴主动靠近塔姆约243码，再看是否出手。'):
        assert not list(_endpoint_used_as_change(sound,geometry))


def test_multiple_public_kills_qualify_interaction_not_the_entire_match():
    frame={'decision':dict(at_seconds=20,observer_team_id=200,player_entity_id='p'),
           'lineup':[dict(entity_id=id,champion=name,relation=side) for id,name,side in
                     [('p','Pantheon','ally'),('e','Ezreal','ally'),('j','Jhin','enemy'),('k','Karma','enemy')]]}
    rows=[('one',row('public_kill_feed','event:1',18,victim_entity_id='k',killer_entity_id='e')),
          ('two',row('public_kill_feed','event:2',19,victim_entity_id='j',killer_entity_id='p'))]
    p=scene_positions(frame,rows,include_team=False)
    assert [x['victim'] for x in p['public_deaths']]==['Karma','Jhin']
    assert relation_errors('$.objective','让泰坦先朝Karma方向靠',frame,p)
    assert not relation_errors('$.objective','先确认Karma复活，再考虑追击Karma',frame,p)
    frame['decision']['at_seconds']=60
    assert not relation_errors('$.objective','跟队友去追击Karma',frame,p)
    assert bearing([100,100],[100,100])['direction']=='重合'


def comparison_frame():
    frame = dict(task={'teaching_evidence_version':EVIDENCE_VERSION},
                 decision=dict(at_seconds=20, observer_team_id=200, player_entity_id='p', build='16.22.836.1077'),
                 lineup=[dict(entity_id=key, champion=name, relation=side) for key,name,side in
                         [('p','Pantheon','ally'), ('a','Ahri','ally'), ('e','Ezreal','ally'), ('t','TwistedFate','enemy')]])
    rows = [('p',row('allied_path_start_sample','p',20,xz=[1000,1000])),
            ('a',row('allied_path_start_sample','a',19,xz=[600,1050])),
            ('e',row('allied_path_start_sample','e',20,xz=[800,1200]))]
    return frame, rows


def test_sampled_ranking_changes_when_player_or_peer_sample_changes():
    frame, rows = comparison_frame()
    scene = scene_positions(frame, rows, include_team=True)
    assert scene['ally_comparison']['status'] == 'complete'
    assert scene['ally_comparison']['nearest_sampled'] == ['Ezreal']
    last = lambda text: relation_errors('$.recommendation.why', text, frame, scene)
    assert last('阿狸方向最近，但她是否愿意接应还未知。')
    assert not last('Darius 离 Ahri 最近，可能先压 Ahri。')
    assert not last('诺手：离阿狸最近，可能先压她。')
    assert last('否则继续按撤退信号向东侧队友靠。')
    assert not last('若阿狸走到东面，向东侧队友靠。')
    assert not last('我会先选阿狸，虽然伊泽瑞尔离你最近。')
    assert not last('往西侧队友靠。')
    rows[1][1]['value']['xz'] = [1200,1200]
    scene = scene_positions(frame, rows, include_team=True)
    assert set(scene['ally_comparison']['nearest_sampled']) == {'Ezreal','Ahri'}
    assert not last('阿狸方向最近。')
    rows[1][1]['observed_at_seconds'] = 18.99
    scene = scene_positions(frame, rows, include_team=True)
    assert scene['ally_comparison']['status'] == 'partial'
    assert last('距本人最近的队友是 Ezreal。')
    assert not last('在已采到的队友中，距本人最近的队友是 Ezreal。')
    rows[0][1]['observed_at_seconds'] = 15.33
    scene = scene_positions(frame, rows, include_team=True)
    assert scene['ally_comparison']['status'] == 'no_fresh_player_sample'
    assert scene['ally_comparison']['player_sample']['age_seconds'] == 4.67
    assert last('最近能靠的己方是 Ezreal。')
    assert not last('先看能否朝 Ezreal 靠。')


def test_quiet_receipt_omits_comparison_and_still_checks_authored_rank():
    from lol_coach.decision_grounding import decision_grounding, grounding_errors, VERSION
    frame, rows = comparison_frame()
    frame['task']['personal_grounding'] = VERSION
    frame['facts'] = dict(rows)
    geometry = decision_grounding(frame)['relative_positions']
    assert not geometry['own_to_hero'] and 'ally_comparison' not in geometry
    assert grounding_errors(dict(objective='阿狸方向最近。'),frame)
    assert not grounding_errors(dict(objective='先看眼前这组野怪能不能打。'),frame)


def test_opposite_hero_cannot_still_stand_between_samples_but_can_move_there_later():
    frame, rows = comparison_frame()
    rows.append(('t',row('observer_visibility','t',20,team_id=200,visible=True,
                         last_observed_position={'sampled_at':20,'xz':[1200,900]})))
    scene = scene_positions(frame, rows, include_team=True)
    assert relation_errors('$.switch_if','若看到卡牌仍单独留在你与阿狸之间，就改走法。',frame,scene)
    assert not relation_errors('$.switch_if','若看到卡牌移动到你与阿狸之间，就改走法。',frame,scene)
    rows[-1][1]['value']['last_observed_position']['xz'] = [800,1025]
    scene = scene_positions(frame, rows, include_team=True)
    assert not relation_errors('$.switch_if','卡牌现在站在你与阿狸之间。',frame,scene)
