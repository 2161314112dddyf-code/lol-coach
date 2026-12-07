"""Synthetic semantic checks. Historical game checks live in the offline audit."""
import pytest

from lol_coach.teaching_evidence import area_visibility_errors, event_claim_errors, switch_errors
from lol_coach.calculation_receipts import damage_claim_errors
from test_calculation_receipts import fixture
from test_brief_update import answer as brief_answer, contact_bundle
from lol_coach.brief_update import bind_brief
from lol_coach.personal_episode import bind_personal_checkpoint
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.round_tools import round_call
from lol_coach.resource_forecast import requested_wave_lane


def test_spoken_wave_conclusion_explains_missing_inputs_without_tool_codes():
    from lol_coach.classroom_voice import spoken_coaching
    line = spoken_coaching('compare_wave_plans 对四种走法都返回 insufficient_inputs。')
    assert '兵线推演' in line and '算不出结果' in line and '_' not in line


@pytest.mark.parametrize(('line','blocked'), [
    ('东段刚有 Ahri 击杀 TwistedFate 的播报。', True),
    ('等中路被击杀的卡牌复活。', True),
    ('中单卡牌刚被阿狸击杀。', False),
    ('播报不能确定中路被击杀的是卡牌。', False),
    ('若在中路见到卡牌复活，再看兵线。', False),
    ('先看 TwistedFate 能否给控。', True),
    ('等卡牌复活并重新到场，再看卡牌能否给控。', False),
    ('如果灰屏或动不了，就等复活。', True),
    ('若还活着但动不了，等控制解除。灰屏才等复活。', False),
    ('你距他五千米。', True),
    ('你距他五千码。', False),
])
def test_observed_event_supports_only_the_claim_it_contains(line, blocked):
    frame = {'decision': {'at_seconds': 100}}
    deaths = {'public_deaths': [dict(at=98, killer='Ahri', victim='TwistedFate')]}
    assert bool(event_claim_errors('$.why', line, frame, deaths)) == blocked


def test_visible_enemy_cannot_trigger_an_option_that_requires_him_to_be_missing():
    frame = {'lineup': [{'champion':'Amumu', 'relation':'enemy'}]}
    rec = dict(switch_conditions=['阿木木在下路出现，改change_action'])
    opt = dict(id='change_action', preconditions=['当前看不到Amumu位置，且队友没有先手或前压'])
    card = dict(recommendation=rec, options=[opt])
    assert switch_errors(card, frame)[0]['path'] == '$.recommendation.switch_conditions[0]'
    opt['preconditions'] = ['本人还有安全的后撤位置']
    assert not switch_errors(card, frame)
    opt['preconditions'] = ['看不到Amumu或已看见队友先手']
    assert not switch_errors(card, frame)


def test_entity_visibility_does_not_locate_a_whole_dark_region():
    assert area_visibility_errors('$.why', '这一步会离开杰斯，独自进入没有当前视野的东侧。')
    assert not area_visibility_errors('$.why', '先看东侧入口，若东侧整片都没有视野就回头。')
    assert not area_visibility_errors('$.why', '东侧的阿木木刚露头，能否安全经过仍需核对。')


def test_moving_enemy_can_change_the_gap_even_if_own_action_stays_the_same():
    frame = {'decision': {'at_seconds':100}}
    geometry = {'public_deaths':[], 'own_to_hero':[{'champion':'TwistedFate'}]}
    path = '$.follow_through.baseline_if_unchanged'
    text = '若本人继续后撤，卡牌与本人的间距维持或扩大。'
    assert event_claim_errors(path, text, frame, geometry)
    assert not event_claim_errors(path, text.replace('若本人','若卡牌不追且本人'), frame, geometry)
    assert not event_claim_errors('$.why', '刚才两次采样中卡牌与本人的间距扩大。', frame, geometry)


def test_opening_route_and_movement_depend_on_the_observation():
    frame = {'decision':{'at_seconds':0}}
    geometry = {'public_deaths':[], 'own_to_hero':[], 'command':{'gap':0}}
    assert event_claim_errors('$.why', '移动包仍在朝西南推进。', frame, geometry)
    geometry['command']['gap'] = 20
    assert not event_claim_errors('$.why', '移动包仍在朝西南推进。', frame, geometry)
    assert event_claim_errors('$.immediate_action', '看不到活野怪就换方向。', frame, geometry)
    assert not event_claim_errors('$.immediate_action', '刷新后看不到活野怪就换方向。', frame, geometry)


def test_damage_numbers_bind_target_slots_bounds_and_conditions_to_actual_call():
    bundle, result = fixture()
    bundle['frame'].update(decision={'player_entity_id':'self'}, lineup=[
        dict(champion='Pantheon', entity_id='self', relation='ally'),
        dict(champion='Jhin', entity_id='enemy', relation='enemy'),
        dict(champion='Karma', entity_id='other', relation='enemy')])
    line = '假设烬留在中心，你的R可造成200～250点伤害。'
    def check(text, trace):
        return damage_claim_errors(bundle, trace, {'immediate_action':text})
    assert not check(line, result['trace'])
    assert check(line, [])
    for old, new in [('烬','卡尔玛'), ('的R','的W'), ('200～250','225'), ('假设','确认')]:
        assert check(line.replace(old, new), result['trace'])
    assert not check('先看烬还在不在落点，再决定开大。', [])
    assert not check('敌人的技能可造成200点伤害。', [])


def test_normal_brief_pipeline_rejects_forecast_without_calculator_before_judge():
    bundle, selection = contact_bundle()
    bundle = bind_brief(bind_personal_checkpoint(bundle), selection)
    card = brief_answer(bundle['frame'])
    card['immediate_action'] = '若对手进入范围，你的Q可造成9999点伤害。'
    result = run_reasoning(bundle, lambda req:{'answer':card},
                           round_tool_call=lambda n, a:round_call(bundle, n, a),
                           answer_review=lambda _:pytest.fail('failed forecast reached review'),
                           max_calls=1)
    assert result['status'] == 'invalid_answer'
    assert any('calculate_ability_damage' in e['message'] for e in result['validation']['errors'])


@pytest.mark.parametrize(('question','lane'), [
    ('比较现在离开中线和尾刀再走，代价分别是什么？', 'mid'),
    ('下路慢推和速推有什么区别？', 'bot'),
    ('比较上路慢推和下路速推。', None),
    ('下路先留住 W，看对手给不给机会。', None),
    ('比较先后撤还是先点信号。', None),
    ('中路不用比较尾刀和慢推，先看能不能接控制。', None),
])
def test_prefetch_only_an_explicit_single_lane_comparison(question, lane):
    assert requested_wave_lane(question) == lane


def test_wave_prefetch_checks_identity_before_model_and_keeps_what_ifs_available():
    from test_personal_episode import pair
    bundle, _ = pair()
    bundle = bind_personal_checkpoint(bundle)
    question = '比较现在离开中线和留下速推。'
    def check_request(req):
        import json
        packet = json.loads(req['messages'][-1]['content'])
        wave, = [r for r in packet['tool_results'] if r['name'] == 'compare_wave_plans']
        assert wave['arguments'] == {'lane':'mid','assumptions':{}}
        assert wave['content']['crash_at'] is None
        assert 'compare_wave_plans' in {t['function']['name'] for t in req['tools']}
        return {'answer':{}}
    def call(name, args):
        return round_call(bundle, name, args)
    normal = run_reasoning(bundle, check_request, question=question, prefetch_personal_action=True,
                           round_tool_call=call, max_calls=1)
    assert normal['model_calls'] == 1 and normal['status'] == 'invalid_answer'
    wrong = run_reasoning(bundle, lambda _:pytest.fail('wrong lane reached model'), question=question,
                          round_tool_call=lambda n,a:call(n, {**a,'lane':'bot'} if n=='compare_wave_plans' else a),
                          prefetch_personal_action=True)
    assert wrong['status']=='failed' and wrong['model_calls']==0
