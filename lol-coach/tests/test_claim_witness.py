"""Counterexamples distinguish the current plan, previous plan and sampled movement."""

import pytest

from lol_coach.claim_witness import freeze, history_clause, mechanical_edits, observations
from lol_coach.review_model import verify_judgment


def examples():
    def fact(actor, field, t, value):
        return dict(entity_id=actor,field=field,observed_at_seconds=t,value=value)
    frame = dict(decision=dict(at_seconds=10,observer_team_id=100,player_entity_id='p'),
                 lineup=[dict(entity_id=a,champion=c,relation=s) for a,c,s in
                         [('p','Pantheon','ally'),('a','Caitlyn','ally'),('e','TahmKench','enemy')]],
                 task=dict(previous_plan=dict(decision_card=dict(immediate_action='观察中路的队友，W先留着。'))),
                 facts={'vis':fact('e','visibility',8,False),
                        'own':fact('p','allied_path_start_sample',8,{'xz':[0,0]}),
                        'ally':fact('a','allied_path_start_sample',7,{'xz':[-20,0]}),
                        'move':fact('p','personal_movement_sample',8,
                                    {'commanded_path_xz':[[0,0],[5,0],[-40,-40]]})})
    geo=dict(command=dict(fact_id='move',start=[0,0],direction='西南',at=8),own_to_hero=[])
    return frame,{'relative_positions':geo}


def fix(w, path, text, actor=None):
    return mechanical_edits(w,{'L1':dict(field=path,text=text,support=dict(actor=actor))}).get(path)


def test_known_invisible_missing_channel_and_future_visibility():
    frame,scene=examples()
    frame['facts']['later']=dict(frame['facts']['vis'],observed_at_seconds=11,value=True)
    w=freeze(frame,scene)
    assert '最近记录为不可见' in fix(w,'$.role_assignments[0].role','塔姆：本帧对其可见性查询为未观测/未解析，位置未知。','e')['value']
    assert not fix(w,'$.role_assignments[0].role','塔姆：位置未知。','e')
    del frame['facts']['vis']
    assert not fix(freeze(frame,scene),'$.role_assignments[0].role','塔姆：可见性状态未知。','e')


def test_recall_never_uses_this_stops_heading_and_a_proposal_is_unchanged():
    f,scene=examples()
    w=freeze(f,scene)
    text='上一计划默认继续沿西南方向撤。本帧我改点向女警。'
    field='$.continuation.reason'
    out=fix(w,field,text)['value']
    assert '观察中路的队友，W先留着' in out and out.endswith('本帧我改点向女警。')
    assert history_clause(text)=='上一计划默认继续沿西南方向撤'
    assert not fix(w,field,'上一次计划是观察队友。本帧向西南另点一步。')
    assert not fix(w,'$.immediate_action','改向朝女警靠，原指令向西南。')


def test_a_verified_new_click_is_compatible_with_an_opposing_old_command():
    from lol_coach.claim_witness import feasible_redirect
    frame,scene=examples()
    scene['relative_positions']['own_to_hero']=[dict(champion='Caitlyn',direction='东',gap=200)]
    w=freeze(frame,scene)
    finding=dict(quote='把当前西南指令改成朝女警的东方向靠。',source_key='实际观察',reason='当前净位移向西南。')
    assert feasible_redirect(w,finding['quote'],finding,{'check_before_moving':False})
    wrong={**finding,'quote':finding['quote'].replace('东方向','北方向')}
    assert not feasible_redirect(w,wrong['quote'],wrong,{})
    assert not feasible_redirect(w,finding['quote'],finding,{'check_before_moving':True})
    assert history_clause('上一帧已判应向女警一侧回靠、W保留，但本帧本人最新指令向西南，方向与上一计划相反。')=='上一帧已判应向女警一侧回靠、W保留'


def test_path_turn_and_dated_position_have_independent_evidence():
    f,scene=examples();w=freeze(f,scene)
    assert w['route']['first']=='东' and w['route']['goal']=='西南'
    rows=observations(w,'按旧指令向女警方向走')
    assert '首段向东' in rows['原指令']
    assert '2.00' not in rows['女警(Caitlyn)位置采样'] and '3.00 秒' in rows['女警(Caitlyn)位置采样']
    role='$.role_assignments[1].role'
    out=fix(w,role,'女警：本帧采样在本人西侧，先确认能否接应。','a')['value']
    assert '8.0 秒' in out and '7.0 秒' in out and '现在的方位要再看画面' in out
    assert not fix(w,role,'女警：如果现在在本人西侧，就靠过去。','a')


def test_each_projected_distance_requires_its_own_stationary_target():
    f,scene=examples()
    for name in ['Caitlyn','TahmKench']:
        scene['relative_positions']['own_to_hero'].append(dict(champion=name,command_gap_if_target_stays={'endpoint_gap':50,'delta':5}))
    w=freeze(f,scene)
    field='$.recommendation.why'
    out=fix(w,field,'若走到指令终点且女警不动，到女警约100码，到塔姆约200码。')['value']
    assert '女警、塔姆各自留在采样点' in out
    assert not fix(w,field,'若走到指令终点且女警、塔姆各自停在采样点，到女警约100码，到塔姆约200码。')


def test_trigger_needs_a_witness_that_can_refute_a_future_condition():
    from lol_coach.claim_witness import current_state_cannot_refute_trigger
    reason=dict(reason='本帧女警当前可见，未提供随后失去视野的记录。')
    assert current_state_cannot_refute_trigger('$.options[0].abort_signals[0]','下一眼看不到女警就停。',reason)
    assert current_state_cannot_refute_trigger('$.follow_through.steps[2].check_when','塔姆出现，或大嘴同时向前压时。',reason)
    assert not current_state_cannot_refute_trigger('$.macro_round.opponent_reply','塔姆已经在草里；大嘴可能前压。',
                                                  dict(quote='塔姆已经在草里；',reason='未提供草丛记录。'))
    assert not current_state_cannot_refute_trigger('$.immediate_action','本帧看不到女警。',reason)
    assert not current_state_cannot_refute_trigger('$.recommendation.switch_conditions[0]','若在900码用W必中。',reason)
    assert not current_state_cannot_refute_trigger('$.options[1].abort_signals[0]','若队友卡特在这侧。',
                                                  dict(reason='阵营相反，本队名单没有这名队友。'))


def test_two_champions_can_be_compared_when_player_position_is_older():
    frame,scene=examples()
    frame['lineup'][1]['champion']='Aatrox'
    frame['facts']['ally']['observed_at_seconds']=9.75
    frame['facts']['seen']=dict(entity_id='e',field='visibility',value=True,observed_at_seconds=9.9)
    frame['facts']['peer']=dict(entity_id='e',field='observer_visibility',observed_at_seconds=9.9,
                                value=dict(team_id=100,visible=True,last_observed_position={'xz':[-14,8],'sampled_at':9.9}))
    evidence=observations(freeze(frame,scene),'阿托克斯和塔姆的位置。')
    assert '相距10.0码' in evidence['剑魔与塔姆间距']
    frame['facts']['seen']['value']=False
    assert '剑魔与塔姆间距' not in observations(freeze(frame,scene),'阿托克斯和塔姆的位置。')


def test_ping_claim_reads_local_send_even_when_selector_points_to_geometry():
    from lol_coach.autonomous_review import _pair_evidence
    frame,scene=examples(); w=freeze(frame,scene)
    packet=dict(witness=w,lines={'L1':dict(field='$.team_coordination.known_information',text='本人已发出协助信号。')},
                evidence={'scene.perspective':{'actor':'p','team':100},'scene.relative_positions':{}})
    row=dict(field='map_ping_sent',entity_id='p',temporal_scope='communication_event',observed_at_seconds=9,
             value=dict(kind='assist_me',known_as='own_sent',observer_team_id=100,available_at_seconds=9))
    available=dict(sent=row,enemy={**row,'entity_id':'e'},later={**row,'value':{**row['value'],'available_at_seconds':11}})
    facts=_pair_evidence(packet,'L1','scene.relative_positions',available)
    matched=[v for k,v in facts.items() if k.startswith('本人发出的信号')]
    assert len(matched)==1 and '协助我' in matched[0] and '另外观察' in matched[0]


def test_own_command_length_cannot_be_confused_with_endpoint_to_teammate():
    from lol_coach.claim_witness import action_alignment_fix
    frame,scene=examples()
    w=freeze(frame,scene)
    assert w['route']['own_start_to_goal']==56.6
    selected='把移动改向女警所在的东北侧，确认她仍在才继续。'
    def card(first):
        return dict(immediate_action=first,recommendation={'preferred_option_id':'change_action'},
                    options=[dict(id='change_action',action=selected)])
    first='总终点在本人西南方向，间距1790码。移动方向为向西南，未调整。'
    assert action_alignment_fix(w,card(first))['$.immediate_action']['value']==selected
    assert action_alignment_fix(w,card('旧指令终点在本人西南，约1790码。先看女警。'))['$.immediate_action']['value']==(
        '旧指令终点在本人西南，约56.6码。先看女警。')
    assert not action_alignment_fix(w,card('旧指令终点在本人西南、约再57码。'+selected))
    assert not action_alignment_fix(w,card('若女警不动，走到原终点时，和她相距1790码。'+selected))
    assert not action_alignment_fix(w,card('刚才移动方向为向西南，未调整。下一步往东北点。'))


def test_a_move_assignment_does_not_prove_arrival_or_excuse_a_false_range():
    from lol_coach.claim_witness import supported_rendezvous
    frame,scene=examples()
    scene['relative_positions']['own_to_hero']=[dict(champion='Caitlyn',direction='西北',gap=92.2)]
    witness=freeze(frame,scene)
    quote='本人潘森：把下一段落点改到女警最近采样的同一侧并排停住；'
    finding=dict(quote=quote,source_key='女警位置采样',reason='缺少已经与女警并排的观察。')
    assert supported_rendezvous(witness,'$.role_assignments[0].role',finding,{})
    assert not supported_rendezvous(witness,'$.role_assignments[0].role',dict(finding,quote='女警已经与你并排。'),{})
    assert not supported_rendezvous(witness,'$.role_assignments[0].role',dict(finding,quote=quote+'保证W在900码能命中。'),{})
    assert not supported_rendezvous(witness,'$.role_assignments[0].role',finding,{'check_before_moving':True})


def test_local_adjudication_keeps_the_skill_sentence_out_of_the_movement_sentence():
    from lol_coach.review_model import LocalReviewModel
    model=LocalReviewModel()
    seen=[]
    evidence={'行动字段说明':'一个下一步和一个当前断言','可见目标间距':'900码，W射程600码。'}
    def complete(rules,packet,schema):
        quote=packet['line'];seen.append(quote)
        return dict(quote=quote,source_key='可见目标间距',reason='核对目标间距与W射程。',
                    vote='ERROR' if '直接打中' in quote else 'OK')
    model.complete=complete
    line='先朝队友改向；现在W可以直接打中目标。'
    result=model.adjudicate(evidence,line)
    assert seen==['先朝队友改向；','现在W可以直接打中目标。']
    assert verify_judgment(result,evidence,line)['quote']==seen[1]
    with pytest.raises(ValueError):
        verify_judgment({**result,'parts':result['parts'][:1]},evidence,line)


def test_wait_for_target_range_reads_the_correct_build_and_never_proves_a_hit():
    from lol_coach.claim_witness import constant_spell_ranges, waiting_for_cast_range
    frame,scene=examples()
    frame['decision']['build']='test-build'
    frame['task']['ability_damage_reference']='kit'
    spell=dict(build='test-build',champion='Pantheon',slot='W',max_rank=2,range_by_rank=[600,600],
               source={'spell_sha256':'a'*64})
    bundle=dict(frame=frame,reference_library={'kit':dict(build='test-build',champions={'Pantheon':{'W':spell}})})
    witness=freeze(frame,scene)
    witness['spell_ranges']=constant_spell_ranges(bundle)
    def judge(text):
        return waiting_for_cast_range(witness,'$.immediate_action',dict(quote=text,reason='当前采样没有显示敌人已经进射程。'))
    assert judge('W先不交，等塔姆走进你的W范围再考虑交。')
    assert judge('W先留着，只有塔姆进入W的600码范围才考虑出手。')
    assert not judge('W先留着，只有塔姆进入W的900码范围才考虑出手。')
    assert not judge('现在就用W打中塔姆。')
    bundle['reference_library']['kit']['build']='other-build'
    assert constant_spell_ranges(bundle)=={}


def test_student_paragraph_and_audio_keep_the_condition_and_omit_parenthetical_citations():
    from lol_coach.classroom_voice import spoken_coaching
    from lol_coach.resource_forecast import player_forecast_text
    text='女警在东北（F01/F20）。若她不动（这个条件很重要），间距会变大（这条记录/这条记录）。'
    clean='女警在东北。若她不动（这个条件很重要），间距会变大。'
    assert player_forecast_text(text)==clean and spoken_coaching(text)==clean


def test_editor_notes_and_mixed_script_typos_are_not_teaching_claims():
    from lol_coach.claim_witness import clean_player_field
    frame,scene=examples(); witness=freeze(frame,scene)
    text='先朝Cait或lyn靠。此调整为基于现有证据的保守修正，避免因条件缺失导致误判。'
    assert clean_player_field(witness,text)=='先朝Caitlyn靠。'
    assert clean_player_field(witness,'等Q或W转好；这次撤退是为了下一波线。')=='等Q或W转好；这次撤退是为了下一波线。'


def test_personal_directive_is_checked_with_its_own_subject_time_and_direction():
    from lol_coach.claim_witness import observable_team_trigger, witnessed_player_instruction
    frame, scene=examples()
    scene['relative_positions']['own_to_hero']=[dict(champion='Caitlyn',direction='东北',gap=1317)]
    w={**freeze(frame,scene),'future_action_scope':1}
    entry=dict(field='$.role_assignments[0].role', support={'actor':'p'})
    def ruling(sentence, field=entry):
        return witnessed_player_instruction(w,field,dict(quote=sentence,source_key='女警相对位置',
                                            reason='缺少施法、行动或位置记录。'),{})
    assert ruling('W 不交。') and not ruling('W未交。')
    assert not ruling('W 已就绪。') and not ruling('W 不交。',dict(entry,support={'actor':'e'}))
    assert ruling('W先不交，等看到大嘴前压、塔姆不在中间再用。')
    assert not ruling('W先不交，等看到必杀再用。')
    good='把移动改向 Caitlyn 最近采样所在的本人东北侧，回到她身后同侧站位、不越过她的位置；'
    assert ruling(good)
    assert not ruling(good.replace('东北','西南'))
    assert not ruling(good.replace('回到','已经回到'))
    why=dict(quote='只在它为补刀前压且女警也打同一目标时才考虑施压。',source_key='女警位置采样',
             reason='没有记录女警正攻击同一个目标，无法确认。')
    assert observable_team_trigger(w,entry['field'],why,{})
    for quote in ('女警已经打同一目标，现在可以施压。','只有女警也打同一目标才保证击杀。',
                  '只在两人距离4000码时才考虑出手。'):
        assert not observable_team_trigger(w,entry['field'],dict(why,quote=quote),{})
    assert not observable_team_trigger(w,entry['field'],why,{'check_before_moving':True})


def test_a_ping_reports_only_what_the_player_sent_at_that_time():
    from lol_coach.claim_witness import communication_evidence, communication_fix
    f,_=examples()
    v={'kind':'push','known_as':'own_sent','observer_team_id':100}
    f['facts']['ping']=dict(entity_id='p',field='map_ping_sent',observed_at_seconds=7.02,
                            temporal_scope='communication_event',value=v)
    f['facts']['later']=dict(f['facts']['ping'],observed_at_seconds=10.1)
    f['facts']['ally_ping']=dict(f['facts']['ping'],entity_id='a')
    evidence=communication_evidence(f,{'immediate_action':'回到女警身后同侧。'})
    assert evidence['own_pings']==[dict(label='推进',at=7.02,age=2.98,fact='ping')]
    witness={'communication_evidence':evidence}
    original='本人2.98秒前发出推进信号，但接收、响应与执行状态均未被记录，无法确认该计划是否已实际执行。'
    assert '队友有没有跟要看下一拍' in communication_fix(witness,original)
    for bad in (original.replace('推进','协助我'),original.replace('2.98','12.98'),original.replace('本人','队友')):
        assert communication_fix(witness,bad)==bad


def test_wrong_sentence_or_forged_observation_cannot_be_replayed():
    evidence={'原指令':'首段向东'}
    row=dict(vote='ERROR',quote='首段向西。',reason='方向出现矛盾。',source_key='原指令',observed='首段向东')
    assert verify_judgment(row,evidence,'首段向西。原指令总终点在西南。')==row
    for change in [dict(quote='你上一停向西北。'),dict(observed='首段向北'),dict(source_key='上一停')]:
        with pytest.raises(ValueError):
            verify_judgment({**row,**change},evidence,'首段向西。')
