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


def test_projection_and_player_position_refer_to_the_correct_subject_and_time():
    from lol_coach.teaching_phase import review_context
    assert review_context('$.options[1].end_state',option_outcomes=True)['phase']=='projection'
    assert review_context('$.options[1].end_state') is None  # Older signed packets.
    _,w=position_input()
    w['option_outcomes']=True
    w['heroes']['a']['relative']=None
    w['sample_pairs']['current']['a']['fresh']=True
    words=observations(w,'新采样时凯特琳在潘森旁边。')
    assert not any('缺少一秒' in str(v) for v in words.values())
    assert '女警(Caitlyn)本停两点比较' in words
    w['sample_pairs']['current']['a']['fresh']=False
    stale=observations(w,'新采样时凯特琳在潘森旁边。')
    assert '缺少' in stale['女警(Caitlyn)相对位置']
    assert '潘森(Pantheon)相对位置' not in stale


def test_only_fresh_allied_minions_of_the_named_lane_prove_the_stop_landmark():
    from lol_coach.position_observations import allied_wave_positions
    frame,w=position_input()
    w['heroes']['p']['last_position']={'xz':[100,100],'at':9.8,'age':.2}
    units=[dict(sampled_at=t,last_xz=[x,100],team_id=team) for t,x,team in
           [(9.5,155,100),(9.8,170,100),(9.8,101,200),(10.1,100,100),(8,999,100)]]
    fact=dict(field='lane_current_units_and_groups',observed_at_seconds=10,
              value=dict(lane='bot',observer_team_id=100,count_scope='own_team_observed_live_only',units=units))
    frame['facts']['wave']=fact
    rows=allied_wave_positions(frame,w)
    assert rows=={'bot':dict(player_at=9.8,unit_at=9.5,xz=[155,100],gap=55,count=2)}
    w['allied_wave_positions']=rows
    known=observations(w,'先和凯特琳到下路小兵附近停。')
    assert '凯特琳' in known['女警(Caitlyn)英雄身份'] and '55码' in known['下路己方小兵']
    fact['available_at_seconds']=11
    assert not allied_wave_positions(frame,w)
    fact['available_at_seconds']=10
    fact['value']['observer_team_id']=200
    assert not allied_wave_positions(frame,w)


def test_last_observed_order_corrects_a_wrong_heading_without_touching_other_people_or_plans():
    from lol_coach.position_observations import correct_reported_order
    orders={'本停':dict(at=269.514,first='北',goal='北'),'上停':dict(at=167.59,first='东北',goal='东北')}
    prefix='上一停要求你向西退，但本帧本人采样已到新的位置，'
    right=prefix+'最后一条命令又改为向北。'
    wrong=prefix+'最后一条命令又改为向西。'
    assert correct_reported_order(orders,right)==right
    fixed=correct_reported_order(orders,wrong)
    assert fixed==prefix+'你在269.51秒发出的移动指令，首段和终点都朝北。'
    assert correct_reported_order(orders,'你最后一条移动指令朝西。')==fixed[len(prefix):]
    for line in ('女警最后一条命令又改为向西。','上一停你最后一条命令是向西。',
                 '如果你最后一条命令是向西，就回头。','上停建议“你最后一条命令改为向西”。'):
        assert correct_reported_order(orders,line)==line
    assert correct_reported_order({},wrong)==wrong
    assert correct_reported_order({'本停':dict(at=269.51,first='北',goal='西')},wrong)==wrong


def test_team_visibility_query_supersedes_a_past_event_and_names_the_hero_in_the_value():
    _,w=position_input()
    w['option_outcomes']=6
    w['observer_states']={'e':dict(visible=True,at=10,observed=9.9)}
    now=observations(w,'塔姆本帧可见。')
    assert '塔姆(TahmKench)可见状态' not in now
    assert '塔姆(TahmKench)过去的单次视野记录' not in now
    assert '10.00秒暂停时，本队查询的对象是敌方塔姆(TahmKench)，可见' in now['塔姆(TahmKench)暂停时本队视野查询']
    previous=observations(w,'塔姆此前有一次视野变化，现在可见。')
    assert '8.00秒的本队视野记录中，敌方塔姆(TahmKench)不可见' in previous['塔姆(TahmKench)过去的单次视野记录']
    w['option_outcomes']=4
    assert observations(w,'塔姆本帧可见。')['塔姆(TahmKench)可见状态']=='不可见，记录时刻 8.00 秒。'


def test_zero_length_latest_order_is_never_replaced_by_an_earlier_direction():
    from lol_coach.position_observations import correct_reported_order,sampled_orders
    frame,_=position_input()
    def order(t,points):
        return dict(entity_id='p',field='personal_movement_sample',unit='map11_world_xz',observed_at_seconds=t,
                    value=dict(start_xz=[10,10],commanded_path_xz=points))
    frame['facts'].update(move=order(8,[[10,10],[10,30]]),zero=order(9.9,[[10,10],[10,10]]))
    current=sampled_orders(frame)
    assert current['本停']==dict(at=9.9,first='重合',goal='重合')
    assert sampled_orders(frame,include_stops=False)['本停']['first']=='北'
    assert correct_reported_order(current,'先停住，不沿旧指令继续向东南深入。')=='先停住，先别向东南深入。'
    for text in ('女警不沿旧指令继续向东南深入。','上一停教练说，你不沿旧指令继续向东南深入。'):
        assert correct_reported_order(current,text)==text
    frame['facts']['zero']=order(9.9,[[10,10],[20,10],[10,10]])
    assert sampled_orders(frame)['本停']==dict(at=9.9,first='东',goal='重合')


def test_named_switch_requires_a_real_option_and_each_observable_actor():
    from lol_coach.teaching_phase import action_language_issue,lost_option_switch,observable_option_switch
    _,w=position_input()
    w.update(switch_options=['continue_action','change_action'],observer_states={'e':dict(visible=False)})
    cue='若 Caitlyn 后撤或 TahmKench 先露头，就改走 change_action。'
    assert observable_option_switch(w,cue)
    for wrong in (cue.replace('Caitlyn','不在场的人'),cue.replace('先露头','已施放W'),cue.replace('change_action','other')):
        assert not observable_option_switch(w,wrong)
    w['observer_states']['e']['visible']=True
    assert not observable_option_switch(w,cue)
    assert lost_option_switch(cue,'队友没有后撤，故不触发 change_action。')
    assert not lost_option_switch(cue,'目前尚未触发。'+cue)
    assert action_language_issue('若队友后撤，该条件未被证实，需画面确认。')
    assert action_language_issue('先停步；技能未触发，当前状态为待观察。')
    assert not action_language_issue('保留技能，等队友先手再决定。')
    assert not action_language_issue('如果技能未触发，可以再看一次图标。')


def test_old_threat_assessment_uses_the_old_team_query_and_coaching_reason():
    from lol_coach.autonomous_review import _past_excerpt
    from lol_coach.teaching_phase import previous_assessment
    frame,w=position_input()
    past=frame['task']['previous_plan']
    past['decision_card']['recommendation']={'why':'当时塔姆可见，先和女警站一起。'}
    def record(clock,side,state):
        return dict(entity_id='entity:e',field='observer_visibility',previous_frame_id='earlier',
                    temporal_scope='historical_previous_frame',observed_at_seconds=clock,
                    value={'team_id':side,'visible':state})
    past['historical_facts'].update(old=record(4.9,100,True),future=record(5.1,100,False),
                                   other_team=record(5,200,False),late={**record(5,100,False),'available_at_seconds':7})
    w['previous_assessment']=previous_assessment(frame)
    assert '对本队可见' in w['previous_assessment']['上停本队视野中的TahmKench']
    assert w['previous_assessment']['上停主讲选择的理由']==past['decision_card']['recommendation']['why']
    assert _past_excerpt('上一停把塔姆当作近处威胁；本帧他不可见。',w)=='上一停把塔姆当作近处威胁'
    from lol_coach.position_observations import observed_stop_instruction
    w.update(teaching_integrity=2,option_outcomes=10,observer_states={'e':{'visible':True}})
    clause='若塔姆肯奇出现在本人与凯特琳之间，停止靠过去，改在能看见双方的位置停住。'
    assert observed_stop_instruction(w,'$.recommendation.switch_conditions[0]',clause,None)
    assert not observed_stop_instruction(w,'$.recommendation.switch_conditions[0]',clause.replace('若','现在'),None)
    assert not observed_stop_instruction(w,'$.recommendation.switch_conditions[0]',clause.replace('凯特琳','场外人物'),None)


def test_student_can_hear_the_actual_alternative_and_retain_its_direction():
    from lol_coach.teaching_phase import player_switch_action
    options=[dict(id='change_action',action='停掉当前东北指令，朝女警方向退；等塔姆露头再决定。')]
    assert player_switch_action('若队友后撤，就改走 change_action。',options)=='若队友后撤，就换个走法，停掉当前东北指令，朝女警方向退。'
    assert player_switch_action('若队友后撤，就改走 no_such_option。',options).endswith('no_such_option。')


def test_previous_advice_cannot_overrule_an_actual_move_order():
    from lol_coach.position_observations import sampled_orders
    from lol_coach.autonomous_review import _pair_evidence
    frame,w=position_input()
    me=frame['decision']['player_entity_id']
    def order(t,xz):
        return dict(entity_id=me,field='personal_movement_sample',observed_at_seconds=t,available_at_seconds=t,
                    unit='map11_world_xz',value=dict(start_xz=[100,100],commanded_path_xz=[[100,100],xz]))
    before=order(4,[180,180]);before['previous_frame_id']='earlier'
    frame['task']['previous_plan']['historical_facts']['actual']=before
    frame['facts']['current-order']=order(9.99,[100,200])
    frame['facts']['future-order']=order(10.01,[20,100])
    frame['facts']['other-order']={**order(10,[20,100]),'entity_id':'a'}
    w['sampled_orders']=sampled_orders(frame)
    assert w['sampled_orders']=={'本停':dict(at=9.99,first='北',goal='北'),'上停':dict(at=4,first='东北',goal='东北')}
    w['authored_plans']={'上停建议':'向西走','本停建议':'去和队友并排'}
    packet=dict(witness=w,evidence={'scene.relative_positions':{},'additional':{}},
                lines={'L1':dict(field='$.continuation.reason',text='本帧最后一条命令又改为向北。')})
    facts=_pair_evidence(packet,'L1','scene.relative_positions')
    assert '首段朝北' in facts['本停最近的本人实际移动命令'] and '向西走' not in str(facts)
    before['previous_frame_id']='wrong'
    assert '上停' not in sampled_orders(frame)


def test_player_reads_a_measured_map_bearing_and_still_checks_their_own_screen(monkeypatch):
    from lol_coach import decision_grounding
    from lol_coach.position_observations import player_map_wording
    actor=dict(champion='Caitlyn',direction='西北',gap=92.2,sampled_at=[59.77,59.47])
    monkeypatch.setattr(decision_grounding,'decision_grounding',lambda f:{'relative_positions':{'own_to_hero':[actor]}})
    frame={'decision':{'at_seconds':59.97}}
    original='靠向凯特琳（她在你屏幕偏西北、同一屏约 92 码），再看她是否跟上。'
    assert player_map_wording(frame,original)=='靠向凯特琳（她在你西北方向，两个地图样点相距约92码），再看她是否跟上。'
    for text in (original.replace('凯特琳','塔姆'),original.replace('92','800'),
                 '如果'+original,'下一眼看看女警是否还跟你同一屏。'):
        assert player_map_wording(frame,text)==text
    actor['sampled_at'][1]=60.01
    assert player_map_wording(frame,original)==original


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
