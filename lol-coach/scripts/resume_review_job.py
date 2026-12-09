"""Resume the same personal course from immutable pre-decision inputs and original replies."""
import argparse
import asyncio
from pathlib import Path

from lol_coach import review_job
from lol_coach.review_model import bind_reviewer, review_model_for
from scripts.run_review_agent import run_frozen


async def resume(session, *, write, timeout):
    session=review_job.job_directory(session)
    with review_job.locked_job(session):
        header,job,frames=review_job.load_job(session)
        settings=job['settings']
        args=argparse.Namespace(**settings, perspective='personal',backend='api',model=header['model'],
                personal_actions=True,durable_job=True,job_mode='write' if write else 'repair',
                baseline=False,subject_replay=None,lane_replay=None,decisions_only=True,
                progress=True,timeout=timeout)
        subject=header['verified_subject']
        reviewer=review_model_for(args.review_model,args.port,timeout,recover_service=True)
        bind_reviewer(reviewer,session,(subject['replay_sha256'],str(subject['match_id']),
                                        'r3dlog.txt','xwechat_files','WeGameApps'))
        writer=None
        if write and any(not (session/f'{i:02}'/'sealed-step.json').is_file() for i in range(1,len(frames)+1)):
            from lol_coach.model_api import ModelAPI
            writer=ModelAPI.from_env(model=args.model,timeout=timeout)
            writer.reasoning_effort='low'
            writer.repair_json=writer.retry_transient=True
            writer.private_source_markers=(subject['replay_sha256'],str(subject['match_id']),
                                            'r3dlog.txt','xwechat_files','WeGameApps')
        return await run_frozen(args,frames,job['sequence'],subject,session,writer,reviewer,job_header=header)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--repair',action='store_true',help='Recheck available originals entirely on the host')
    mode.add_argument('--write',action='store_true',help='Replay existing replies first and write missing first-draft stages')
    parser.add_argument('--timeout',type=float,default=180)
    args=parser.parse_args()
    try:
        return asyncio.run(resume(args.session,write=args.write,timeout=args.timeout))
    except (ValueError,OSError) as exc:
        parser.exit(2,f'本局续跑未完成：{exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
