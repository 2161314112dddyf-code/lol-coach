from copy import deepcopy

from lol_coach.endpoint_range import checked_forecast_sentence, forecast_edits, range_witness
from lol_coach.reasoning_frame import digest


def setup_range():
    data={'patch':'16.22','snapshot_id':'snap','champions':{'Katarina':{'abilities':{'R':{'range_by_rank':[550]*3}}}}}
    ref={'kind':'versioned_external_data','patch':'16.22','snapshot_id':'snap','content_sha256':digest(data)}
    frame={'decision':{'build':'16.22.1.1','at_seconds':100},'task':{'external_data_reference':'static'},'references':{'static':ref}}
    bundle={'frame':frame,'reference_library':{'static':data}}
    scene={'relative_positions':{'own_to_hero':[{'relation':'enemy','champion':'Katarina','sampled_at':[99.2,100],
           'command_gap_if_target_stays':{'endpoint_gap':306.8}}]}}
    heroes={'k':{'name':'Katarina','chinese':'卡特琳娜','side':'enemy'},'y':{'name':'Yone','chinese':'永恩','side':'enemy'}}
    return bundle,scene,heroes


def test_range_forecast_has_a_stationary_target_and_a_bound_patch():
    bundle,scene,heroes=setup_range()
    field='$.options[0].costs[0]'
    source='走到指令终点就进入卡特琳娜大招范围，可能先被集火。'
    def revise(text,source_bundle=bundle,geo=scene):
        witness={'heroes':heroes,'endpoint_ranges':range_witness(source_bundle,geo)}
        return forecast_edits(witness,{'L':{'field':field,'text':text}}).get(field,{}).get('value',text)
    actual=revise(source)
    assert '如果卡特琳娜留在采样点' in actual and '306.8码' in actual and '550码' in actual and actual.endswith('可能先被集火。')
    assert revise('若卡特琳娜不动，你'+source)=='若卡特琳娜不动，你'+source
    assert '如果卡特琳娜留在采样点' in revise('若永恩不动，你'+source)
    assert revise('卡特琳娜的 R 是 550 码范围爆发，本人走到指令终点已在她范围内，她开大就先退。').count('550')==1
    altered=deepcopy(bundle)
    altered['reference_library']['static']['champions']['Katarina']['abilities']['R']['range_by_rank']=[900]*3
    assert '306.8码' in revise(source,altered) and '900' not in revise(source,altered)
    other=deepcopy(bundle)
    other['frame']['decision']['build']='16.23.1.1'
    assert '550' not in revise(source,other)
    scene['relative_positions']['own_to_hero'][0]['sampled_at'][0]=90
    assert '306.8' not in revise(source) and '先确认' in revise(source)


def test_tactical_range_fact_cannot_certify_a_changed_number_or_a_future_cast():
    bundle,scene,heroes=setup_range()
    witness={'heroes':heroes,'endpoint_ranges':range_witness(bundle,scene)}
    phrase='如果卡特琳娜留在采样点，你按原指令走到终点时，离卡特琳娜约306.8码。'
    assert checked_forecast_sentence(witness,phrase)
    assert not checked_forecast_sentence(witness,phrase.replace('306.8','1306.8'))
    assert not checked_forecast_sentence(witness,'走到终点时卡特琳娜一定会开大。')


def test_command_toward_base_is_distinct_from_the_first_segment_and_actual_travel():
    from lol_coach.base_approach import retire_direction_claims
    witness=dict(command_to_own_base={'command_fact_id':'f1','endpoint_distance_change':-2287.2,'from_start':'西南'},
                 route={'fact':'f1','first':'东','goal':'西南'},observed_motion={'direction':'重合','gap':0})
    field='$.macro_round.map_goal'
    def changed(text):
        return retire_direction_claims(witness,{'line':{'field':field,'text':text}}).get(field,{}).get('value',text)
    raw='沿实际位移方向向己方基地侧退，先保留技能。'
    assert changed(raw)=='以己方基地一侧为撤退目标（原指令首段向东，终点在起点的西南侧），先保留技能。'
    assert changed('沿最后指令的西南方向朝己方基地侧退。').startswith('以己方基地一侧为撤退目标')
    witness['observed_motion']={'direction':'西南','gap':125}
    assert changed(raw)==raw
    witness['command_to_own_base']['endpoint_distance_change']=250
    assert changed('沿最后指令向己方基地侧退。')=='沿最后指令向己方基地侧退。'
