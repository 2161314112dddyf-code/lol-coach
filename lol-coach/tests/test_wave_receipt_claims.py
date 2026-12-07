import pytest

from lol_coach.personal_episode import refresh_identity
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.resource_forecast import wave_timing_claim_errors
from lol_coach.round_tools import round_call
from lol_coach.teaching_evidence import EVIDENCE_VERSION
from test_personal_episode import pair


@pytest.mark.parametrize(('line','reject'), [
    ('中线再过六秒一定进塔。', True),
    ('这波下路兵会在6秒后进塔。', True),
    ('12秒后兵线就交汇。', True),
    ('只要速推这波兵6秒后就进塔。', True),
    ('如果速推这波兵6秒后一定进塔。', True),
    ('如果6秒后看到兵线进塔，再回城。', False),
    ('如果6秒后兵线进塔，你再回城。', False),
    ('下路清前排需要6秒，能否送进塔还要看对手。', False),
    ('10秒前兵线进塔。', False),
    ('待会儿再看兵线能否进塔。', False),
])
def test_unknown_crash_clock_and_observation_deadline_are_separate(line, reject):
    bundle, _ = pair()
    args = {'lane':'bot', 'assumptions':{}}
    receipt = round_call(bundle,'compare_wave_plans',args)
    assert receipt['crash_at'] is None and receipt['next_clash_at'] is None
    trace = [dict(event='tool_results', results=[dict(name='compare_wave_plans', content=receipt)])]
    assert bool(wave_timing_claim_errors(bundle, trace, {'objective':line})) == reject


def test_clicking_the_wave_tool_does_not_authorize_an_empty_arrival_time():
    bundle, card = pair()
    bundle['frame']['task']['teaching_evidence_version'] = EVIDENCE_VERSION
    bundle = refresh_identity(bundle)
    card.update(frame_id=bundle['frame']['frame_id'],objective='这波下路兵会在6秒后进塔。')
    result = run_reasoning(bundle,lambda _: {'answer':card}, round_tool_call=lambda n,a:round_call(bundle,n,a),
                           prefetch_personal_action=True, question='比较下路尾刀与快推。',
                           max_calls=1, max_repairs=0)
    assert result['status']=='invalid_answer'
    assert any(e['path']=='$.objective' and '回执缺少对应时刻' in e['message'] for e in result['validation']['errors'])
