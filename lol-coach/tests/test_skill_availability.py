"""Availability, cast history and a future decision have separate witnesses."""
from copy import deepcopy
import json

from lol_coach.claim_witness import freeze, mechanical_edits
from lol_coach.scoped_coaching import CORRECT, allowed_packet, correct_field
from lol_coach.skill_availability import skill_knowledge, unsupported_own_spell
from test_claim_witness import examples


def source():
    frame, scene = examples()
    frame['facts']['id'] = dict(entity_id='p', field='identity', value={'champion':'Pantheon'}, observed_at_seconds=0)
    return frame, scene


def test_future_opportunity_is_preserved_and_enemy_cast_is_distinct():
    frame, scene = source()
    w = freeze(frame,scene)
    path = '$.options[0].gains[1]'
    bad = 'W未交，塔姆下一次前压时你还有一次眩晕威胁。'
    revised = mechanical_edits(w,{'L1':dict(field=path,text=bad)})[path]['value']
    assert revised == '如果技能栏显示W已学且可用，塔姆下一次前压时你还有一次眩晕威胁。'
    for sentence in ('你等W就绪再出手。','塔姆W未交，留距离。','塔姆过来了，W未交，留距离。',
                     '如果W未交，就继续给压力。','W先不交，等对手进范围再考虑。'):
        assert unsupported_own_spell(w['skill_scope'],sentence) is None
    assert not mechanical_edits(w,{'L1':dict(field='$.role_assignments[2].role',text=bad,support={'actor':'e'})})
    assert not mechanical_edits(w,{'L1':dict(field=path,text=revised)})


def test_ally_repair_requires_an_exact_rejected_quote_and_exports_only_that_ally():
    from lol_coach.scoped_coaching import rejected_ally_action
    frame,_=source()
    sentence='女警已经跟上，你可以考虑换血'
    answer={'immediate_action':'W未交。'+sentence+'。'}
    assert rejected_ally_action(frame,sentence)
    assert not rejected_ally_action(frame,'如果女警已经跟上，再考虑换血')
    seen=[]
    class Writer:
        def complete(self,messages,schema,**kwargs):
            seen.append(json.loads(messages[1]['content']))
            return {'sentence':'先看女警是否往前跟，看到回应再配合。'}
    message='$.immediate_action 原句“'+answer['immediate_action']+'”。“'+sentence+'。”与记录“女警位置采样”对照'
    revised=correct_field(Writer(),frame,answer,[dict(path='evidence',message=message)],[])
    assert len(seen)==1 and seen[0]==dict(sentence=sentence,facts=['女警的己方位置采样在暂停前 3.00 秒','本次可用观测没有记录女警跟进或集火的动作'])
    assert revised['immediate_action'].startswith('W未交。先看女警') and len(revised)==1
    assert not allowed_packet(dict(sentence=sentence,facts=[seen[0]['facts'][0],'本次可用观测没有记录塔姆跟进或集火的动作']),CORRECT)
    frame['facts']['seen']=dict(entity_id='a',field='action_observation',observed_at_seconds=9,temporal_scope='observed_action',
                                value={'action_key':'join','status':'completed'})
    assert not rejected_ally_action(frame,sentence)


def test_missing_enemy_readiness_is_verifiable_without_guessing_whether_a_spell_was_cast():
    from lol_coach.skill_availability import skill_unknowns, unknown_skill_subject
    f,scene=source()
    w={**freeze(f,scene),'unknown_skill_slots':skill_unknowns(f)}
    line='命令终点到塔姆采样还有一段距离；其技能是否就绪未知。'
    assert unknown_skill_subject(w,line,'其技能是否就绪未知。')=='塔姆'
    assert unknown_skill_subject(w,line.replace('塔姆','女警和塔姆'),'其技能是否就绪未知。') is None
    assert unknown_skill_subject(w,'塔姆W已就绪。','塔姆W已就绪。') is None
    f['lineup'][2]['current_skill_readiness']={'W':True}
    w['unknown_skill_slots']=skill_unknowns(f)
    assert unknown_skill_subject(w,line,'其技能是否就绪未知。') is None
    assert unknown_skill_subject(w,'塔姆Q是否就绪未知。','塔姆Q是否就绪未知。')=='塔姆'


def test_distinct_roam_keeps_the_selected_action_and_uses_only_a_measured_alternative():
    from lol_coach.autonomous_review import distinct_destination
    old=dict(preferred='hold_bot',alternative='hold_bot',why='女警需要我照应。',switch_if='能独自接线才动。',fact_refs=['bot'])
    def ally(name, gap, fid):
        return dict(champion=name,gap=gap,age=.45,check='如果出现可以及时赶到的交手，再考虑离线',fact=fid)
    available={'hold_bot':ally('女警',800,'bot'),'mid_lane':ally('卡牌',1000,'mid'),'river_jungle':ally('杰斯',9000,'river')}
    fixed=distinct_destination(old,available)
    assert fixed['preferred']=='hold_bot' and fixed['alternative']=='mid_lane' and fixed['why'].startswith(old['why'])
    assert '卡牌' in fixed['switch_if'] and fixed['fact_refs']==['bot','mid'] and old['alternative']=='hold_bot'
    assert distinct_destination(old,{'hold_bot':available['hold_bot']}) is None


def test_action_and_projection_metadata_cannot_be_used_as_ground_truth():
    from lol_coach.teaching_phase import review_context, teaching_phase
    from lol_coach.review_model import claim_sources
    assert teaching_phase('$.follow_through.steps[0].expected_state')=='projection'
    assert teaching_phase('$.options[0].costs[1]')=='projection'
    assert teaching_phase('$.continuation.reason')=='continuation'
    assert teaching_phase('$.options[0].preconditions[1]')=='trigger'
    assert teaching_phase('$.immediate_action')=='instruction'
    assert teaching_phase('$.facts_used[0].value') is None
    assert dict(claim_sources({'现场距离':1200,'时态与用途':review_context('$.immediate_action')}))=={'现场距离':1200}


def test_current_actor_and_available_time_bound_skill_lookup():
    frame,_=source()
    def unknown():
        return skill_knowledge(frame)['unknown']
    frame['facts']['cast'] = dict(entity_id='e',field='spell_cast',value={'slot':'W'},observed_at_seconds=10)
    assert 'W' in unknown()
    frame['facts']['cast'].update(entity_id='p',available_at_seconds=11)
    assert 'W' in unknown()
    frame['facts']['cast']['available_at_seconds']=10
    assert 'W' not in unknown() and 'Q' in unknown()
    frame['lineup'][0]['current_skill_readiness']={'Q':True,'E':None}
    assert 'Q' not in unknown() and 'E' in unknown()


def test_scoped_skill_repair_sends_one_sentence_and_preserves_rejected_tactics():
    frame,_=source()
    sentence='W未交，塔姆前压时你还有一次出手机会'
    answer={'immediate_action':'先与女警保持同侧。'+sentence+'。'}
    seen=[]
    class Writer:
        def complete(self, messages, schema, **kwargs):
            seen.append(json.loads(messages[1]['content']))
            return {'sentence':'W已就绪，直接上。'}
    errors=[{'path':'evidence','message':'$.immediate_action 原句“'+sentence+'。”。'}]
    fixed=correct_field(Writer(),frame,deepcopy(answer),errors,[])
    assert seen==[dict(sentence=sentence,facts=['当前本人记录未提供 W 的施放或就绪观测'])]
    assert allowed_packet(seen[0],CORRECT)
    assert not allowed_packet(dict(seen[0],facts=['潘森早就交过 W']),CORRECT)
    assert fixed['immediate_action']=='先与女警保持同侧。如果技能栏显示W已学且可用，塔姆前压时你还有一次出手机会。'
def test_waiting_for_own_hud_can_never_verify_a_cast_enemy_skill_or_extra_claim():
    from lol_coach.skill_availability import waits_for_own_ready_icon
    witness=dict(option_outcomes=2,sample_pairs={'owner':'p'})
    entry=dict(field='$.role_assignments[0].role',support={'actor':'p'})
    cue='W 未确认亮着前只保留威胁，不先手。'
    assert waits_for_own_ready_icon(witness,entry,cue)
    for changed in ('W 已经就绪，不先手。','敌方 W 没确认亮着前不先手。',cue+'他已经交过 W。'):
        assert not waits_for_own_ready_icon(witness,entry,changed)
    assert not waits_for_own_ready_icon(witness,{**entry,'support':{'actor':'a'}},cue)
    assert not waits_for_own_ready_icon({**witness,'option_outcomes':True},entry,cue)
