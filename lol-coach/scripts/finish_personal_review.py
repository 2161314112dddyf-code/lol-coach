"""Generate or resume post-decision lessons for a sealed range of a personal match."""
import argparse
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from lol_coach.dialogue_session import load_checkpoint
from lol_coach.execution_review import finish_execution_review, observed_review
from lol_coach.hero_sight import reviewed_heroes
from lol_coach.model_api import ModelAPI
from lol_coach.personal_episode import PersonalPathIndex, personal_contact_index
from lol_coach.replay_pings import build_ping_index
from scripts.export_vision_channels import export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--output',type=Path,help='Copy the sealed pre-decision session into a new private course directory.')
    parser.add_argument('--replay',type=Path,required=True)
    parser.add_argument('--sequence',type=Path,required=True,help='Original complete match sequence')
    parser.add_argument('--model',default='deepseek-flash')
    parser.add_argument('--backend',choices=('local','api'),help='Default to the review policy of the sealed session')
    parser.add_argument('--local-judge',action='store_true',help='Use the local file bridge for independent full-draft review')
    parser.add_argument('--timeout',type=float,default=180)
    parser.add_argument('--workers',type=int,choices=range(1,5),default=1,help='Concurrent independent hindsight windows after sealing every decision')
    parser.add_argument('--existing-drafts-only',action='store_true',help='Recheck stored provider drafts locally, without making another provider request')
    args = parser.parse_args()
    session = args.session.resolve()
    manifest = json.loads((session/'manifest.json').read_bytes())
    policy = manifest.get('review_policy')
    args.backend = args.backend or ('api' if policy else 'local')
    if args.existing_drafts_only and (not policy or args.backend!='api'):
        parser.error('--existing-drafts-only 仅用于具有本机独立审稿策略的课程。')
    local_model = None
    if policy:
        from lol_coach.autonomous_review import POLICY, qualified_controls
        from lol_coach.review_model import review_model_for
        if args.backend!='api' or args.local_judge or policy.get('method')!=POLICY:
            raise ValueError('自动签收的课程须沿用封存时的自动审稿策略。')
        local_model = review_model_for(policy['model'], timeout=args.timeout,recover_service=True)
        if policy!={'method':POLICY,**local_model.identity()} or not qualified_controls(manifest.get('reviewer_controls'),policy):
            raise ValueError('本机模型或启动自检与封存课程不符。')
    source = json.loads(args.sequence.read_bytes())
    raw = args.replay.read_bytes()
    if source['source_sha256'] != hashlib.sha256(raw).hexdigest():
        raise ValueError('source sequence and replay differ')
    clocks = [r['at'] for r in source['selections']]
    steps = manifest['steps']
    if not steps or len(set(clocks))!=len(clocks) or sorted(clocks)!=clocks:
        raise ValueError('invalid sequence')
    first = clocks.index(steps[0]['at_seconds'])
    stop = first+len(steps)
    if [s['at_seconds'] for s in steps] != clocks[first:stop]:
        raise ValueError('session must correspond to consecutive original stops')
    for n, step in enumerate(steps,1):
        bundle,answer = load_checkpoint(session,n)
        if (step['status']!='completed' or step['source_sha256']!=source['source_sha256']
                or step['champion']!=source['champion'] or bundle['frame']['decision']['observer_team_id']!=source['team']):
            raise ValueError('incomplete or inconsistent sealed session')
    if args.output is not None:
        target = args.output.resolve()
        if target.exists() or session in target.parents:
            raise ValueError('use a new output directory outside the source session')
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            stage=Path(temp)/'course'
            shutil.copytree(session,stage,ignore=shutil.ignore_patterns('execution*','player-review.md','player-review.lessons.json'))
            stage.rename(target)
        session=target
    actor = bundle['frame']['decision']['player_entity_id']
    index = PersonalPathIndex.from_replay(raw)
    contacts = personal_contact_index(index,export(raw),actor,source['team']) if reviewed_heroes(index.source) else None
    client = None
    factory = lambda directory: observed_review
    if args.backend=='api':
        if not args.existing_drafts_only:
            client = ModelAPI.from_env(model=args.model,timeout=args.timeout)
            client.repair_json = True
            client.reasoning_effort = 'low'
            client.retry_transient = True
            client.private_source_markers = (source['source_sha256'],str(source['match']),args.replay.name,
                                             'r3dlog.txt','xwechat_files','WeGameApps')
        factory = None
    if local_model is not None:
        from lol_coach.review_model import bind_reviewer
        bind_reviewer(local_model,session,(source['source_sha256'],str(source['match']),args.replay.name,
                                           'r3dlog.txt','xwechat_files','WeGameApps'))
    from lol_coach.review_job import locked_job
    with locked_job(session) if manifest.get('job_sha256') else nullcontext():
        finish_execution_review(session,index,args,generator_factory=factory,ping_index=build_ping_index(raw),contact_index=contacts,
                                api_client=client,following_at=clocks[stop] if stop<len(clocks) else None,workers=args.workers,
                                local_model=local_model)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
