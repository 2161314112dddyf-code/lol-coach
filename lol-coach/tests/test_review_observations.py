from copy import deepcopy

from lol_coach.autonomous_review import _past_excerpt
from lol_coach.review_observations import (
    allied_counts_at_pause, cite_prior_assessment, clarify_goal_direction, current_subjects,
    name_current_visibility, observable_lane_check, quoted_prior_reason, relevant_counts,
)
from test_bottom_lane_teaching import fixture


def test_count_uses_valid_pause_and_side_even_without_a_fresh_minion_coordinate():
    from lol_coach.decision_grounding import decision_grounding,lane_total_errors
    frame=fixture()['frame']
    fid=frame['lane_fact_ids'][-1]
    fact=frame['facts'][fid]
    fact['value'].update(units=[],counts=[{'kind':'melee','team_id':100,'count':2},
                                         {'kind':'ranged','team_id':100,'count':7},
                                         {'kind':'siege','team_id':100,'count':1}])
    assert allied_counts_at_pause(frame)=={'bot':10}
    lanes=decision_grounding(frame)['lanes']
    assert not lane_total_errors('$.objective','下路己方存活小兵已到10个。',frame,lanes)
    assert '合计10只' in lane_total_errors('$.objective','下路己方存活小兵已到11个。',frame,lanes)[0]['message']
    assert not lane_total_errors('$.objective','如果下一波下路己方存活小兵有11个。',frame,lanes)
    rows=relevant_counts({'at':10,'allied_counts':{'bot':10}},'下路己方存活小兵已到10个。')
    assert '合计10个' in next(iter(rows.values()))
    assert not relevant_counts({'at':10,'allied_counts':{'bot':10}},'中路兵线')
    for key,value in [('observed_at_seconds',9),('available_at_seconds',11),('entity_id','lane:top')]:
        other=deepcopy(frame)
        other['facts'][fid][key]=value
        assert not allied_counts_at_pause(other)
    fact['value']['observer_team_id']=200
    assert not allied_counts_at_pause(frame)


def test_prior_quote_preserves_its_author_and_resolves_an_adjacent_pair_only():
    witness={'heroes':{n:{'name':n} for n in ('TahmKench','KogMaw','Caitlyn')},'option_outcomes':12,
             'previous_assessment':{'上停主讲选择的理由':'注意路口，塔姆和大嘴都在这个方向。'}}
    text='上一停把塔姆、大嘴当作威胁；本帧这两人没有可见记录，女警在下方。'
    prior=_past_excerpt(text,witness)
    assert set(current_subjects(witness,text,prior).split('、'))=={'TahmKench','KogMaw'}
    assert not current_subjects(witness,text.replace('本帧这两人','本帧女警'),prior)
    cited=cite_prior_assessment(witness,text,prior)
    assert quoted_prior_reason(witness,cited)=='上停主讲当时写的是「塔姆和大嘴都在这个方向」；'
    assert cited.split('；')[1:]==text.split('；')[1:]
    assert not quoted_prior_reason(witness,cited.replace('都在','不在'))
    assert cite_prior_assessment(witness,text.replace('大嘴','女警'),prior.replace('大嘴','女警'))==text.replace('大嘴','女警')


def test_current_segment_and_destination_are_different_on_a_bent_route():
    route={'first':'东','goal':'东南'}
    text='沿当前东南方向走到看见己方小兵的位置即停。'
    assert clarify_goal_direction(route,text)=='朝原指令终点的东南方向走到看见己方小兵的位置即停。'
    assert clarify_goal_direction({'first':'东南','goal':'东南'},text)==text
    assert clarify_goal_direction(route,'上一停沿西边走到塔下。')=='上一停沿西边走到塔下。'


def test_visible_teammate_does_not_supply_a_missing_enemy_pronoun():
    heroes={'t':{'name':'TahmKench','chinese':'塔姆','side':'enemy'},'k':{'name':'KogMaw','chinese':'大嘴','side':'enemy'},
            'c':{'name':'Caitlyn','chinese':'女警','side':'ally'}}
    witness={'heroes':heroes,'observer_states':{'t':{'visible':False},'k':{'visible':False},'c':{'visible':True}}}
    prior='上一停把大嘴、塔姆当作威胁'
    current='本帧这两人都没有可见记录，女警在东南。'
    full=prior+'；'+current
    assert name_current_visibility(witness,full,prior,current)=='本帧本队看不到塔姆和大嘴，女警在东南。'
    witness['observer_states']['k']['visible']=True
    assert '塔姆不可见、大嘴可见' in name_current_visibility(witness,full,prior,current)
    del witness['observer_states']['t']
    assert name_current_visibility(witness,full,prior,current)==current
    assert observable_lane_check(witness,'若下一眼看到女警仍在接线，先等。')=='若下一眼看到女警在接线，先等。'
    assert observable_lane_check(witness,'本帧女警仍在接线。')=='本帧女警仍在接线。'


def test_stale_positions_and_reappearance_use_distinct_observations():
    from lol_coach.review_observations import previous_visibility_for_change,stale_position_wording,make_trigger_explicit
    witness={'heroes':{'c':{'name':'Caitlyn','chinese':'女警','side':'ally','last_position':{'at':1412.4909,'age':31.51}},'k':{'name':'Katarina','side':'enemy'},'t':{'name':'TwistedFate','side':'ally'}},
             'option_outcomes':15,'previous_assessment':{'上停本队视野中的Katarina':'上停不可见。','上停本队视野中的Caitlyn':'上停可见。'}}
    line='凯特琳仍停在 1412.49 秒的旧采样，没有新动作。'
    assert stale_position_wording(witness,line)=='女警最近一次位置记录在1412.49秒，距暂停31.51秒。'
    for other in (line.replace('1412.49','1400'),line.replace('凯特琳','如果凯特琳')):
        assert stale_position_wording(witness,other)==other
    assert previous_visibility_for_change(witness,'卡特琳娜回到可见范围。')=={'上停本队视野中的Katarina':'上停不可见。'}
    assert not previous_visibility_for_change(witness,'卡特琳娜当前可见。')
    trigger='卡牌被先手或被迫后退，改朝队友方向。'
    assert make_trigger_explicit(witness,'$.recommendation.switch_conditions[3]',trigger)=='如果你下一眼看到'+trigger
    assert make_trigger_explicit(witness,'$.observed_actions',trigger)==trigger
    precondition='卡特琳娜已朝卡牌或本人突进，或本人关键技能没就绪，只能先侧接。'
    assert make_trigger_explicit(witness,'$.options[1].preconditions[2]',precondition).startswith('如果你下一眼看到卡特琳娜朝卡牌或本人突进，或亲自看到')
    assert make_trigger_explicit(witness,'$.observed_actions',precondition)==precondition
    assert _past_excerpt('上一停让本人等女警，但之后本人位置已换，随后改向西北。',witness)=='上一停让本人等女警'


def test_one_opponent_two_allies_uses_both_fresh_distances_and_old_team_visibility():
    from lol_coach.observable_claims import verified_observation
    from lol_coach.review_observations import measured_group_contact
    heroes={}
    for key,name,chinese,x,side in [('t','TwistedFate','卡牌大师',0,'ally'),('j','Jayce','杰斯',650,'ally'),
                                    ('k','Katarina','卡特琳娜',200,'enemy')]:
        heroes[key]=dict(name=name,chinese=chinese,side=side,last_position=dict(at=100,age=0,xz=[x,20]))
    witness=dict(heroes=heroes,previous_team_visibility={'k':dict(at=88,seen=87,visible=False)},
                 observer_states={'k':dict(at=100,visible=True)},bounded_observations=2)
    source='同期卡特琳娜回到可见范围，卡牌与杰斯都在她近旁。'
    converted=measured_group_contact(witness,source)
    assert '88.00秒暂停时你们看不到卡特琳娜，这次暂停时你们能看到卡特琳娜。' in converted
    assert '200码。' in converted and '450码。' in converted
    for clause in converted.rstrip('。').split('。'):
        assert verified_observation(witness,{'field':'$.continuation.reason'},clause+'。')
    witness['heroes']['j']['last_position']['age']=4
    assert measured_group_contact(witness,source)==source
    witness['heroes']['j']['last_position']['age']=0
    witness['observer_states']['k']['visible']=False
    assert measured_group_contact(witness,source)==source


def test_separate_original_claims_have_finite_retries_even_if_an_editor_rephrases():
    from lol_coach.reasoning_runner import _count_field_edits,_repair_scopes
    field='$.continuation.reason'
    text='先让队友露脸。下路有十个己方兵。下一眼看大嘴。'
    initial={'continuation':{'reason':text}}
    def scope(current,quote):
        reason=f'{field} 原句“{current}”。“{quote}”与记录“地图样点”对照。'
        return _repair_scopes([{'path':'evidence','message':reason}],initial,{'continuation':{'reason':current}})
    first=scope(text,'先让队友露脸。')
    assert first[field]=={(field,0)}
    assert scope(text,'下路有十个己方兵。')[field]=={(field,1)}
    assert scope(text,'十个己方兵')[field]=={(field,1)}
    revised=text.replace('先让队友露脸','等待女警现身')
    later=scope(revised,'等待女警现身。')
    assert later[field]=={field}
    counts={}
    _count_field_edits(counts,'evidence',{field},initial,{'continuation':{'reason':revised}},first)
    _count_field_edits(counts,'evidence',{field},{'continuation':{'reason':revised}},initial,later)
    assert counts=={('evidence',(field,0)):1,('evidence',field):1}


def test_second_prior_citation_does_not_hide_the_first_prior_recollection():
    from lol_coach.autonomous_review import _prior_excerpts
    text='上一停让本人等女警，但之后本人改点西北。上停建议是「下一眼看女警在哪里」。本停建议是「先看卡牌」。'
    witness={'option_outcomes':17,'teaching_integrity':2,'observer_states':{}}
    assert _prior_excerpts(text,witness)==['上一停让本人等女警','上停建议是「下一眼看女警在哪里」。']
