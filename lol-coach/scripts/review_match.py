"""Prepare a personal replay, run the formal agent and open the sealed lesson."""
import argparse
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from lol_coach.file_model_bridge import ROOT
from lol_coach.review_subject import load_review_subject


def finish_job(py,session,sequence,replay):
    from lol_coach.review_job import read
    while True:
        before=len(list(session.glob('[0-9][0-9]/sealed-step.json')))
        attempts=session/f'{before+1:02}'/'attempts'
        earlier=len(list(attempts.glob('*/result.json')))
        result=subprocess.run([*py,'scripts.resume_review_job',session,'--write'],cwd=ROOT)
        if not result.returncode:
            break
        after=len(list(session.glob('[0-9][0-9]/sealed-step.json')))
        if after<=before:
            finished=sorted(attempts.glob('*/result.json'))
            if len(finished)<=earlier or len(finished)>=3 or read(finished[-1])['status']!='invalid_answer':
                return result
    if not (session/'execution-course.json').is_file():
        from lol_coach.hindsight_teaching import writing_issues
        finish=[*py,'scripts.finish_personal_review','--session',session,'--replay',replay,
                '--sequence',sequence,'--workers','2','--model',read(session/'session-header.json')['model']]
        result=subprocess.run(finish,cwd=ROOT)
        receipts=(p.parent/'execution-receipt.json' for p in session.glob('[0-9][0-9]/execution-candidate.json'))
        if result.returncode and any(not p.exists() or writing_issues(read(p).get('answer',{})) for p in receipts):
            result=subprocess.run([*finish,'--existing-drafts-only'],cwd=ROOT)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', type=Path, required=True)
    parser.add_argument('--game-log', type=Path, required=True)
    parser.add_argument('--sequence', type=Path, help='Use an already frozen sequence from this match')
    parser.add_argument('--lane', choices=('top','mid','bot','jungle'), help='Override the starting lane')
    parser.add_argument('--target', default='dragon', help='Resource used in the comparison question')
    parser.add_argument('--prepare-only', action='store_true', help='Freeze decision inputs without model charges')
    restart = parser.add_mutually_exclusive_group()
    restart.add_argument('--resume-from', type=Path, help='Continue a matching interrupted course in a new output folder')
    restart.add_argument('--revalidate-from', type=Path, help='Recheck a pinned original prefix before continuing on updated code')
    restart.add_argument('--resume-job',type=Path,help='Continue this same durable course, including its original paid first drafts')
    parser.add_argument('--source-header-sha256', help='Required with --revalidate-from')
    parser.add_argument('--review-model', default='qwen3:4b-instruct', help='Installed local model for independent review')
    parser.add_argument('--local-judge',action='store_true',help='Use the local file bridge to review full cards and hindsight')
    parser.add_argument('--local-editor',action='store_true',help='Use a separate local editor and reviewer, and require consecutive sealed stops')
    parser.add_argument('--serve', action='store_true', help='Build synchronized narration and open the classroom after the review')
    parser.add_argument('--voice-engine',choices=('neural','system'),default='neural',help='Local classroom narration with --serve')
    args = parser.parse_args()
    if bool(args.revalidate_from) != bool(args.source_header_sha256):
        parser.error('--revalidate-from 和 --source-header-sha256 需一起使用。')
    replay, log = args.replay.resolve(), args.game_log.resolve()
    subject = load_review_subject(replay, log)
    role = next((hero['assigned_role'] for hero in subject['roster'] if
                 (hero['champion'], hero['team_id']) == (subject['local_champion'], subject['local_team_id'])), None)
    lane = args.lane or {'JUNGLE':'jungle', 'TOP':'top', 'MIDDLE':'mid', 'MID':'mid',
                         'BOTTOM':'bot', 'ADC':'bot', 'SUPPORT':'bot', 'UTILITY':'bot'}.get(role)
    if lane is None:
        parser.error('日志中没有可辨认的本人分路，请用 --lane 指定。')
    run = 'personal-' + uuid4().hex[:12]
    private = ROOT/'data/private'
    sequence = args.sequence.resolve() if args.sequence else private/'reasoning'/run/'sequence.json'
    session = private/'reasoning_sessions'/run
    if args.resume_job:
        from lol_coach.review_job import job_directory,load_job
        session=job_directory(args.resume_job)
        header,job,_=load_job(session)
        if (header['verified_subject']!=subject or not args.sequence or args.local_editor or args.local_judge):
            parser.error('继续原课程须提供相同本人的回放、日志和冻结序列。')
        run=session.name
    py = [sys.executable, '-X', 'utf8', '-m']
    if not args.sequence:
        subprocess.run([*py, 'scripts.prepare_personal_match', '--replay', replay, '--game-log', log,
                        '--event-checkpoints', '--output', sequence.parent], cwd=ROOT, check=True)
    from scripts.run_review_agent import match_sequence_paths, read_json
    frozen = read_json(sequence)
    if args.resume_job and frozen!=job['sequence']:
        parser.error('提供的序列与这份课程开局时冻结的资料不同。')
    if (frozen['source_sha256'] != subject['replay_sha256'] or frozen['match'] != subject['match_id']
            or frozen['team'] != subject['local_team_id'] or frozen['champion'] != subject['local_champion']):
        parser.error('冻结序列与指定的对局或玩家不符。')
    stops = match_sequence_paths(sequence)
    print(f'已核对 {subject["local_champion"]} 本人视角的 {len(stops)} 个停点。\n{sequence}', flush=True)
    if args.prepare_only:
        return 0
    if args.resume_job:
        from lol_coach.review_job import teaching_revision
        while (revision:=teaching_revision(session))!=session:
            print(f'原课程出现教学错误，从首个有问题的停点建立修订：{revision}',flush=True)
            session=revision
        run=session.name
    print(f'决策、审核与事后核对将保存到 {session}', flush=True)
    fresh=not (args.local_judge or args.local_editor or args.resume_from or args.revalidate_from)
    command=[*py, 'scripts.run_review_agent', '--sequence', sequence, '--subject-replay', replay,
                             '--game-log', log, '--lane', lane, '--target', args.target, '--help-seconds', '5',
                             '--backend','api','--catalog-history','--personal-actions','--progress',
                             '--review-model',args.review_model,'--max-calls','9',
                             '--timeout','600' if args.local_editor or args.local_judge else '180',
                             *(['--local-editor'] if args.local_editor else []),
                             '--output', session, *(['--local-judge'] if args.local_judge or args.local_editor else []),
                             *(['--resume-from', args.resume_from] if args.resume_from else []),
                             *(['--revalidate-from', args.revalidate_from, '--source-header-sha256',args.source_header_sha256]
                               if args.revalidate_from else []), *(['--durable-job'] if fresh else [])]
    if args.resume_job:
        result=finish_job(py,session,sequence,replay)
    else:
        result=subprocess.run(command,cwd=ROOT)
        if result.returncode and fresh and (session/'session-header.json').is_file() and (session/'job.json').is_file():
            result=finish_job(py,session,sequence,replay)
    if result.returncode:
        print(f'课程未完成，请查看已保存的逐题结果。\n{session}', file=sys.stderr)
        if not (args.serve and (session/'manifest.json').is_file() and
                any(s['status']=='completed' for s in read_json(session/'manifest.json')['steps'])):
            return result.returncode
        print('课堂将打开已通过的停点，页首显示可看数量。',file=sys.stderr)
    if not result.returncode:
        release=([*py,'scripts.audit_fresh_course',session,sequence,'--require','autonomous-course',
                  '--output',session/'release-audit.json'] if fresh else
                 [*py,'scripts.audit_course_run',session,'--require-course'])
        verified=subprocess.run(release,cwd=ROOT)
        if verified.returncode:
            print(f'整局复验未通过，逐停记录保存在 {session}',file=sys.stderr)
            return verified.returncode
    if args.serve:
        narration=[]
        if not result.returncode:
            target=private/(run+'-audio')
            if target.exists():
                from lol_coach import classroom_narration, classroom_view
                from lol_coach.file_model_bridge import file_sha256
                bound=classroom_narration.track(target,args.voice_engine,classroom_view.session_summary(session),
                                                 file_sha256(session/'manifest.json'),session)
                if not bound or read_json(target/'course-binding.json').get('edition')!='complete_review':
                    print(f'已有音轨与当前整局讲评或所选音色不符，原件在 {target}。',file=sys.stderr)
                    return 2
            else:
                voice_env=private/'local_voice'/'env'
                voice_python=next((p for p in (voice_env/'Scripts/python.exe',voice_env/'bin/python')
                                   if p.is_file()),Path(sys.executable)) if args.voice_engine=='neural' else Path(sys.executable)
                render=subprocess.run([voice_python,'-X','utf8','-m','scripts.render_classroom_audio',
                                       session,target,'--with-review','--engine',args.voice_engine,
                                       '--clip-cache',private/'local_voice'/'course-clips.sqlite'],cwd=ROOT)
                if render.returncode:
                    print(f'文字课已保存在 {session}。本次语音生成失败。',file=sys.stderr)
                    return render.returncode
            narration=['--narration',target]
        served = subprocess.run([*py,'scripts.run_classroom',session,'--replay',replay,'--port','0',
                                 *narration,'--open-browser','--model-api'],cwd=ROOT)
        return served.returncode or result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
