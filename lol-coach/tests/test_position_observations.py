"""The viewer, editor and reviewer must attach each distance to the two sampled heroes."""
from copy import deepcopy

from lol_coach.claim_witness import freeze, observations
from lol_coach.position_observations import dated_comparison, sample_pairs
from test_claim_witness import examples


def position_input():
    frame,scene=examples()
    previous=frame['task']['previous_plan']
    previous.update(previous_frame_id='earlier',previous_at_seconds=5,historical_facts={})
    for hero,point in (('p',[0,0]),('a',[20,0])):
        previous['historical_facts'][hero]=dict(entity_id=hero,field='allied_path_start_sample',
            unit='map11_world_xz',previous_frame_id='earlier',observed_at_seconds=4.5,
            value=dict(xz=point,observer_team_id=100))
    witness=freeze(frame,scene)
    witness['sample_pairs']=sample_pairs(frame,witness)
    return frame,witness


def test_same_actor_distances_separate_previous_and_dated_points():
    _,w=position_input()
    reports=observations(w,'上一停女警在近处，看看现在她的位置。')
    assert '东方' in reports['女警(Caitlyn)上停两点比较']
    assert '西方' in reports['女警(Caitlyn)本停两点比较']
    assert '缺少一秒内' in reports['女警(Caitlyn)相对位置']
    source='上一张卡的前提是女警就在近处（约20码），本帧她已跑到东面远处，本人到她约400码。再看兵线。'
    revised=dated_comparison(w,source)
    assert revised.startswith(source.split('，')[0]+'。')
    assert '400码' not in revised and '相距20码' in revised and revised.endswith('再看兵线。')
    assert dated_comparison(w,revised)==revised
    assert dated_comparison(w,source.replace('约20码','约2000码'))==source.replace('约20码','约2000码')


def test_future_wrong_team_wrong_frame_and_lost_vision_supply_no_current_comparison():
    frame,w=position_input()
    original=frame['task']['previous_plan']['historical_facts']['a']
    for key,value in [('previous_frame_id','unrelated'),('observed_at_seconds',6),('unit','pixel')]:
        frame['task']['previous_plan']['historical_facts']['a']={**original,key:value}
        assert 'a' not in sample_pairs(frame,w)['prior']
    frame['task']['previous_plan']['historical_facts']['a']={**original,'value':dict(xz=[30,10],observer_team_id=200)}
    assert 'a' not in sample_pairs(frame,w)['prior']
    w['heroes']['e']['last_position']=deepcopy(w['heroes']['a']['last_position'])
    assert 'e' not in sample_pairs(frame,w)['current']
    w['observed_motion']=dict(gap=48,direction='北')
    fact=observations(w,'女警在移动吗？')['实际观察']
    assert '位移只属于潘森' in fact


def test_current_team_query_does_not_expire_at_the_last_transition():
    from lol_coach.position_observations import future_stop_cue, observer_states
    frame,w=position_input()
    query=dict(field='observer_visibility',entity_id='entity:e',temporal_scope='queried_at_decision_time',
               value=dict(team_id=100,visible=False),observed_at_seconds=9.1)
    frame['facts']['query']=query
    frame['facts']['red']={**query,'value':dict(team_id=200,visible=True),'observed_at_seconds':9.8}
    frame['facts']['future']={**query,'value':dict(team_id=100,visible=True),'available_at_seconds':11}
    w['observer_states']=observer_states(frame)
    assert w['observer_states']=={'e':dict(visible=False,at=10,fact='query',observed=9.1)}
    assert '10.00秒暂停时，本队查询为不可见' in observations(w,'观察塔姆')['塔姆(TahmKench)暂停时本队视野查询']
    finding=dict(quote='一旦塔姆在你和大嘴之间露头，就停步不再往前。',source_key='塔姆可见状态',reason='塔姆当前不可见。')
    assert future_stop_cue(w,'$.options[0].action',finding)
    assert not future_stop_cue(w,'$.options[0].action',{**finding,'quote':'塔姆已经露头，就停步不再往前。'})
    assert not future_stop_cue(w,'$.options[0].action',{**finding,'quote':'一旦塔姆在900码外露头，就停步。'})
    assert not future_stop_cue(w,'$.options[0].action',{**finding,'reason':'塔姆已死亡，交战者身份错误。'})
    assert not future_stop_cue(w,'$.recommendation.why',finding)
    follow={**finding,'quote':'若他朝本人压来或退进看不见的区域，本人先停步。'}
    assert future_stop_cue(w,'$.role_assignments[2].role',follow,actor='e')
    assert not future_stop_cue(w,'$.role_assignments[2].role',follow,actor='a')


def test_own_ping_requires_the_same_sender_and_label():
    from lol_coach.claim_witness import qualify_sent_record
    w={'communication_evidence':{'own_pings':[dict(label='正在路上',at=5)]}}
    text='C14只证明本人发出‘正在路上’，没有队友回应证据。还要看兵线。'
    revised=qualify_sent_record(w,text)
    assert '你发出的「正在路上」' in revised and revised.endswith('还要看兵线。')
    assert qualify_sent_record(w,text.replace('正在路上','协助我'))==text.replace('正在路上','协助我')
    assert qualify_sent_record(w,text.replace('本人','女警'))==text.replace('本人','女警')
    from lol_coach.claim_witness import verified_sent_record
    w['dated_communication']=True
    timed=qualify_sent_record(w,text).split('。')[0]+'。'
    assert timed=='5.00秒，你发出「正在路上」信号。' and verified_sent_record(w,timed)
    for wrong in ('5.01秒，你发出「正在路上」信号。','5.00秒，女警发出「正在路上」信号。','5.00秒，你发出「协助我」信号。'):
        assert not verified_sent_record(w,wrong)


def test_role_measurement_cannot_trade_names_or_use_an_invisible_target():
    from lol_coach.position_observations import measured_role_spacing
    _,w=position_input()
    w['heroes']['a']['last_position']=dict(xz=[30,40],age=0.3,at=9.7)
    w['heroes']['e']['last_position']=dict(xz=[30,60],age=0.2,at=9.8)
    w['observer_states']={'e':dict(visible=True)}
    role=dict(field='$.role_assignments[1].role',support=dict(actor='a'))
    text='她最近在30,40一带，距可见塔姆约20码；'
    assert measured_role_spacing(w,role,dict(quote=text))
    for wrong in (text.replace('30,40','30,60'),text.replace('约20','约22'),text.replace('她','潘森')):
        assert not measured_role_spacing(w,role,dict(quote=wrong))
    w['observer_states']['e']['visible']=False
    assert not measured_role_spacing(w,role,dict(quote=text))


def test_previous_plan_is_reviewed_against_its_own_clock():
    from lol_coach.autonomous_review import _pair_evidence
    from lol_coach.claim_witness import history_clause
    _,w=position_input()
    w['observer_states']={}
    line='原计划朝女警靠，但本帧女警的位置需要重新看。'
    assert history_clause(line,initial_plan=True)=='原计划朝女警靠'
    packet=dict(witness=w,lines={'L1':dict(field='$.continuation.reason',text=line)},
                evidence={'previous_plan':{},'scene.relative_positions':{}})
    current=_pair_evidence(packet,'L1','scene.relative_positions')
    old=_pair_evidence(packet,'L1','previous_plan')
    assert not any('上停两点比较' in key for key in current)
    assert old['上停封存第一步']==w['previous_action']


def test_short_move_preserves_the_named_target_without_borrowing_an_old_direction():
    from lol_coach.position_observations import ground_direction_to_visible_target
    _,w=position_input()
    w['observer_states']={}
    line='先向南短移接应女警。'
    assert ground_direction_to_visible_target(w,line)=='先在画面里确认目标的位置，再短移接应女警。'
    assert ground_direction_to_visible_target(w,'原计划向南短移接应女警。')=='原计划向南短移接应女警。'
    w['sample_pairs']['current']['a']['fresh']=True
    assert ground_direction_to_visible_target(w,line)=='先向西短移接应女警。'
    assert ground_direction_to_visible_target(w,'先向西短移接应女警。')=='先向西短移接应女警。'


def test_plan_comparison_can_requote_decisions_but_cannot_prove_execution():
    from lol_coach.teaching_phase import authored_plans, cited_plan, ground_plan_intent
    plans=authored_plans({'task':{'previous_plan':{'decision_card':{'immediate_action':'等女警露头，再靠近她。'}}}},
                         {'immediate_action':'先看自己能不能动。能走就靠到剑魔身后。',
                          'recommendation':{'preferred_option_id':'near'},'options':[{'id':'near','action':'靠近剑魔。'}]})
    field='$.continuation.reason'
    quote='保留“不独自深压”的意图，但把站位目标改为剑魔一侧。'
    value=ground_plan_intent({'authored_plans':plans},field,quote)
    assert value=='上停建议是「等女警露头，再靠近她」。本停建议是「能走就靠到剑魔身后」。'
    assert all(cited_plan(plans,field,s+'。') for s in value.rstrip('。').split('。'))
    assert not cited_plan(plans,field,'本停建议是「剑魔已经到场」。')
    assert not cited_plan(plans,'$.immediate_action','本停建议是「能走就靠到剑魔身后」。')
    assert ground_plan_intent({'authored_plans':plans},field,'因为剑魔已到，本人把目标改为大嘴。') is None


def test_conditional_stop_checks_every_enemy_and_preserves_future_tense():
    from lol_coach.autonomous_review import _changes_plan_to_event
    from lol_coach.position_observations import observed_stop_instruction
    _,w=position_input()
    w['teaching_integrity']=True
    w['heroes']['other']={'name':'KogMaw','side':'enemy'}
    w['observer_states']={'other':{'visible':True},'e':{'visible':False}}
    field='$.options[0].action'
    cue='一旦塔姆在你和大嘴之间露头，或大嘴朝你压过来，就停步不再往前。'
    assert observed_stop_instruction(w,field,cue,None)
    for bad in (cue.replace('一旦','已经'),cue.replace('大嘴朝','女警朝'),cue.replace('露头','已经露头'),
                cue.replace('就停步','就必杀'),cue.replace('大嘴之间','无名英雄之间')):
        assert not observed_stop_instruction(w,field,bad,None)
    assert _changes_plan_to_event(cue,'塔姆在你和大嘴之间已存在，大嘴未朝你压过来。',protect_conditions=True)
    assert not _changes_plan_to_event(cue,'若塔姆出现在两人之间，就收手。',protect_conditions=True)


def test_quoted_prior_advice_and_punctuation_have_distinct_review_scope():
    from lol_coach.claim_witness import history_clause
    from lol_coach.review_model import claim_fragments
    advice='上停建议是「看到女警就停掉往南的指令」。'
    now='本停建议是「先看大嘴」。'
    assert history_clause(advice+now,initial_plan=True,cited_history=True)==advice
    assert claim_fragments({'子句规则':'逐句审稿'},'。；'+now)==[now]
    assert claim_fragments({},'。')==['。']


def test_returning_two_claims_preserves_neighboring_teaching_and_order():
    from lol_coach.autonomous_review import _keeps_undisputed_text, _quoted_disputes
    original='先留在女警这一侧。塔姆在附近。把退路留出来。大嘴在前面。等女警出手再跟。'
    disputes=['塔姆在附近。','大嘴在前面。']
    reasons=[f'$.options[0].action 原句“{original}”。“{quote}”与记录“缺少位置采样”对照：查证。' for quote in disputes]
    target=dict(original=original,issues=reasons)
    assert list(_quoted_disputes(target))==disputes
    revised=original.replace(disputes[0],'看塔姆的位置。').replace(disputes[1],'等大嘴露头。')
    assert _keeps_undisputed_text(target,revised)
    for kept in ('先留在女警这一侧。','把退路留出来。','等女警出手再跟。'):
        assert not _keeps_undisputed_text(target,revised.replace(kept,''))


def test_wave_citation_is_for_this_lane_team_and_clock():
    from lol_coach.decision_contract import bottom_wave_facts
    decision=dict(at_seconds=100,observer_team_id=100)
    wave=dict(field='lane_current_units_and_groups',entity_id='lane:bot',observed_at_seconds=100,
              value=dict(lane='bot',observer_team_id=100,count_scope='own_team_observed_live_only'))
    facts={'good':wave,'top':{**wave,'entity_id':'lane:top'},'old':{**wave,'observed_at_seconds':99},
           'future':{**wave,'available_at_seconds':101},'red':{**wave,'value':{**wave['value'],'observer_team_id':200}}}
    assert bottom_wave_facts(dict(decision=decision),facts)=={'good'}


def test_seeing_a_champion_now_cannot_cancel_a_future_fallback():
    from lol_coach.teaching_phase import discarded_fallback, observed_fallback, review_context
    _,w=position_input()
    w['teaching_integrity']=2
    w['heroes'].update(tf={'name':'TwistedFate'},kat={'name':'Katarina'})
    p='$.team_coordination.fallback'
    plan='看不到TwistedFate或Katarina、本人不能动，或塔姆露头：原地停住保W，不按旧方向追。'
    assert review_context(p,team_plan=True)['phase']=='trigger'
    assert observed_fallback(w,p,plan)
    for bad in (plan.replace('Katarina','Unknown'),plan.replace('本人不能动','本人已经移动48码'),
                plan.replace('停住保W','击杀塔姆')):
        assert not observed_fallback(w,p,bad)
    assert discarded_fallback(['team_coordination','fallback'],plan,'现在卡牌可见，故条件不成立，应按原方向继续推进。')
    assert not discarded_fallback(['team_coordination','fallback'],plan,'如果卡牌消失，就停在这里。')


def test_lane_matchup_heading_preserves_tactics_without_claiming_four_champions_arrived():
    from lol_coach.teaching_phase import ground_matchup_label, lane_matchup
    frame,w=position_input()
    w['heroes']['carry']={'side':'enemy','chinese':'大嘴'}
    frame['task']['bottom_lane_actors']=dict(support='p',carry='a',enemy_support='e',enemy_carry='carry')
    w['lane_matchup']=lane_matchup(frame,w)
    plan='先跟女警同侧，等大嘴上来补刀再看技能。'
    assert ground_matchup_label(w,'$.objective','下路四人对线初期：'+plan)=='这局下路是潘森配女警，对面是大嘴和塔姆。'+plan
    observed='下路四人已经到齐，直接开打。'
    assert ground_matchup_label(w,'$.objective',observed)==observed
    frame['task']['bottom_lane_actors']['enemy_carry']='a'
    assert lane_matchup(frame,w)=={}
