"""Ask the configured DeepSeek backend one new synthetic wave question. Uses no saved game."""
import argparse
from pathlib import Path
import sys

from lol_coach.file_model_bridge import ROOT, atomic_json
from lol_coach.model_api import ModelAPI
from lol_coach.personal_episode import bind_personal_checkpoint, refresh_identity
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.round_tools import round_call
from scripts.run_review_agent import api_round_generator


def probe():
    # Use the same synthetic frame builder as the local transport integration test.
    sys.path.insert(0, str(ROOT / 'tests'))
    from test_personal_episode import pair
    bundle, _ = pair()
    assert bundle['frame']['decision']['build'] == 'synthetic'
    bundle['reference_library'].clear()
    bundle['frame']['references'].clear()
    bundle = bind_personal_checkpoint(refresh_identity(bundle))
    question = '我想离开中线。比较现在走、留着尾刀和速推再走，这波各会怎么发展，哪一种来得及送进塔？算不出时间就告诉我下一眼看什么。'
    calls, usage = [], []
    def lookup(name, args):
        value = round_call(bundle, name, args)
        detail = dict(name=name, arguments=args)
        if name == 'compare_wave_plans':
            detail.update(lane=value['lane'], crash_at=value['crash_at'],
                          outcomes=[x['outcome_before_reinforcement'] for x in value['options']])
        calls.append(detail)
        return value
    client = ModelAPI.from_env(timeout=75)
    result = run_reasoning(bundle, api_round_generator(client, usage), round_tool_call=lookup,
                           prefetch_personal_action=True, question=question, max_calls=4, max_repairs=0)
    return dict(scope='synthetic_first_generation_local_tool_backend', question=question,
                model=client.model, status=result['status'], error=result['error'], tools=calls,
                usage=usage, answer=result['answer'], validation=result['validation'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('请为本次实测指定新的输出文件。')
    report = probe()
    atomic_json(args.output, report)
    print(report['status'], [c['name'] for c in report['tools']], len(report['usage']))
