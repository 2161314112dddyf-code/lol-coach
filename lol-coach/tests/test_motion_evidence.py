from lol_coach.base_approach import command_to_base, old_command_claim_errors
from lol_coach.relative_positions import relation_errors, scene_positions
from lol_coach.teaching_evidence import EVIDENCE_VERSION


def frame():
    return dict(decision=dict(player_entity_id='p', observer_team_id=200, build='16.22.836.1077', at_seconds=20),
                task=dict(teaching_evidence_version=EVIDENCE_VERSION),
                lineup=[dict(entity_id='p', champion='Pantheon', relation='ally')])


def move(when, start, goal):
    return dict(entity_id='p', field='personal_movement_sample', unit='map11_world_xz',
                observed_at_seconds=when, value=dict(start_xz=start, commanded_path_xz=[goal]))


def test_cancel_a_direction_checks_both_actual_displacement_and_order():
    f = frame()
    rows = [('first', move(18,[7300,7600],[7100,7200])),
            ('last', move(19.8,[7100,7300],[7400,6900]))]
    def errors(line):
        return relation_errors('$.options[1].action', line, f, scene_positions(f,rows,include_team=True))
    scene = scene_positions(f,rows,include_team=True)
    assert scene['movement_evidence']['last_observed_segment']['direction'] == '西南'
    assert scene['movement_evidence']['last_observed_segment']['fact_ids'] == ['first','last']
    assert scene['command']['direction'] == '东南'
    assert errors('停止向北深入，转回队友这边。')
    assert errors('你正在朝东北前进，先停一下。')
    assert not errors('若画面显示你已转向北，停止向北深入。')
    assert not errors('别向北深入，能操作就重新点地。')
    assert not errors('先报点，让队友停止向北深入。')
    rows[1][1]['value']['commanded_path_xz'] = [[7100,7800]]
    assert not errors('停止向北深入。')
    rows[1][1]['value']['commanded_path_xz'] = [[7400,6900]]
    rows[0][1]['value']['start_xz'] = [7100,6900]
    assert not errors('停止向北深入。')


def test_stale_missing_or_conflicting_samples_do_not_prove_a_current_direction():
    f = frame()
    rows = [('one', move(19.7,[3100,3100],[3500,2900]))]
    def scene():
        return scene_positions(f,rows,include_team=True)
    assert scene()['movement_evidence']['last_observed_segment'] is None
    rows += [('old', move(17,[3000,3200],[3300,3000])), ('conflict', move(19.7,[3200,3100],[3450,2900]))]
    assert scene()['movement_evidence']['last_observed_segment'] is None
    rows.pop()
    f['decision']['at_seconds'] = 23
    assert not relation_errors('$.objective','停止向北深入。',f,scene())
    f['task'].clear()
    assert 'movement_evidence' not in scene()


def test_continuing_old_return_order_is_distinct_from_reclicking_or_a_local_detour():
    f = frame()
    p = scene_positions(f, [('cmd',move(16,[7400,7400],[7100,7100]))],include_team=True)
    def check(line):
        p['command_to_own_base'] = command_to_base(f['decision'],p['command'])
        return old_command_claim_errors('$.immediate_action',line,dict(relative_positions=p))
    assert check('沿旧移动指令的返回方向朝中路兵线与己方半区撤。')
    assert check('能操作就照着上一个命令的返程方向往中线和自家基地退。')
    assert not check('取消这条指令，朝己方基地重新点地。')
    assert not check('取消旧指令后往己方基地退。')
    assert not check('按旧指令的反方向重新往己方基地退。')
    assert not check('按刚才指令的反方向重新点地，向门牙塔撤。')
    assert not check('如果画面里队友来接，就离开原方向，往己方内侧走。')
    assert not check('沿旧命令先朝画面里队友的位置走。')
    f['decision']['observer_team_id'] = 100
    assert not check('沿旧移动指令的返回方向朝中路兵线与己方半区撤。')
