"""Durable, single-course preparation and exact offline replay of a billed first draft."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from .file_model_bridge import ROOT, atomic_bytes, atomic_json, file_sha256
from .reasoning_frame import digest
from .round_chain import _check_bundle, _source


def read(path):
    return json.loads(path.read_bytes())


def job_directory(path):
    path=Path(path).resolve()
    if path.parent!=(ROOT/'data/private/reasoning_sessions').resolve():
        raise ValueError('只能继续本机原课程的目录。')
    return path


@contextmanager
def locked_job(session):
    with closing(sqlite3.connect(session/'job-lock.sqlite',timeout=1)) as db:
        try:
            db.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            raise ValueError('本局已有写作或复核进程。') from exc
        yield


def prepare_job(session,frames,sequence,settings):
    base=session/'job-inputs'
    base.mkdir()
    entries=[]
    for index,bundle in enumerate(frames,1):
        if bundle['frame']['task'].get('previous_plan'):
            raise ValueError('新课程准备的停点不能带其他课程的建议。')
        path=base/f'{index:02}.json'
        atomic_json(path,bundle)
        entries.append(file_sha256(path))
    descriptor=dict(schema='personal-course-job/v1',session=session.name,bases=entries,
                    sequence=sequence,settings=settings)
    atomic_json(session/'job.json',descriptor)
    return digest(descriptor)


def load_job(path):
    session=job_directory(path)
    header=read(session/'session-header.json')
    job=read(session/'job.json')
    if (job.get('schema')!='personal-course-job/v1' or job['session']!=session.name
            or digest(job)!=header.get('job_sha256') or header.get('revalidation_origin')
            or header.get('backend')!='api' or header.get('perspective')!='personal'):
        raise ValueError('这份准备资料与本局首次写作前的封面不符。')
    subject=header['verified_subject']
    sequence=job['sequence']
    if (not job['bases'] or len(job['bases'])!=header['planned_stops'] or len(job['bases'])!=len(sequence['selections'])
            or (sequence['source_sha256'],sequence['team'],sequence['champion'],str(sequence['match']))!=
               (subject['replay_sha256'],subject['local_team_id'],subject['local_champion'],str(subject['match_id']))):
        raise ValueError('比赛、玩家或停点数与本局封面不符。')
    frames=[]
    for i,expected in enumerate(job['bases'],1):
        path=session/'job-inputs'/f'{i:02}.json'
        if path.resolve()!=path or file_sha256(path)!=expected:
            raise ValueError('准备时冻结的停点文件摘要不符。')
        bundle=read(path)
        frame=_check_bundle(bundle)
        d=frame['decision']
        champion=next((h['champion'] for h in frame['lineup'] if h['entity_id']==d['player_entity_id'] and h['relation']=='ally'),None)
        if (frame['task'].get('previous_plan') or _source(bundle)!=subject['replay_sha256']
                or d['observer_team_id']!=subject['local_team_id'] or champion!=subject['local_champion']
                or d['at_seconds']!=sequence['selections'][i-1]['at']
                or frames and d['at_seconds']<=frames[-1]['frame']['decision']['at_seconds']):
            raise ValueError('停点不是本局按比赛时钟冻结的本人输入。')
        frames.append(bundle)
    return header,job,frames


def snapshot(path,value):
    """The progress view may move forward. Original attempts and sealed receipts are immutable."""
    tmp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    try:
        atomic_json(tmp,value)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def first_teaching_issue(session):
    from .autonomous_review import _lines,erased_teacher_branches
    from .endpoint_range import sealed_forecast_findings
    from .base_approach import sealed_retreat_findings
    from .roster_language import roster_findings
    from .teaching_phase import action_language_findings
    for path in sorted(session.glob('[0-9][0-9]/sealed-step.json')):
        answer=read(path.parent/'answer.json')
        bundle=read(path.parent/'bundle.json')
        lines=_lines(answer)
        issues=action_language_findings(lines)
        issues.update(roster_findings(bundle['frame'],lines))
        issues.update(sealed_forecast_findings(bundle,lines))
        issues.update(sealed_retreat_findings(bundle,lines))
        issues.update(erased_teacher_branches(answer,read(path.parent/'result.json')['trace']))
        if issues:
            return int(path.parent.name),issues
    return None


def verify_revision(session, job):
    origin=job.get('revision')
    if not origin:
        return None
    name=origin['session']
    if Path(name).name!=name or name==session.name:
        raise ValueError('修订来源目录无效。')
    parent=job_directory(session.parent/name)
    frontier=origin['frontier']
    if (type(frontier) is not int or not 1<=frontier<=len(job['bases'])
            or len(origin['prefix_sha256'])!=frontier-1
            or file_sha256(parent/'session-header.json')!=origin['header_sha256']
            or file_sha256(parent/f'{frontier:02}'/'answer.json')!=origin['original_answer_sha256']):
        raise ValueError('修订所据的旧封面、答卷或范围不符。')
    for i,sha in enumerate(origin['prefix_sha256'],1):
        for item in ('bundle.json','answer.json','selected-attempt.json','sealed-step.json'):
            local=session/f'{i:02}'/item
            old=parent/f'{i:02}'/item
            if file_sha256(local)!=file_sha256(old) or item=='sealed-step.json' and file_sha256(local)!=sha:
                raise ValueError('修订前缀与签收原件不一致。')
    for file,sha in origin['original_stages'].items():
        if (Path(file).name!=file or not file.startswith('provider-stage-') or
                any(file_sha256(root/f'{frontier:02}'/file)!=sha for root in (parent,session))):
            raise ValueError('首个重写停点的原始回包与首次写作不符。')
    return dict(inherited_sealed_stops=frontier-1,original_stage_receipts_at_frontier=len(origin['original_stages']),
                first_reassessed_stop=frontier)


def teaching_revision(session):
    """Fork at the earliest failed teaching check; an old answer can never leak into its successors."""
    import shutil
    from tempfile import TemporaryDirectory
    from .round_chain import attach_previous_plan
    session=job_directory(session)
    issue=first_teaching_issue(session)
    if not issue:
        return session
    frontier,findings=issue
    header,job,bases=load_job(session)
    rows=[]
    previous=answer=None
    for i in range(1,frontier+1):
        expected=bases[i-1] if i==1 else attach_previous_plan(bases[i-1],previous,answer,max_chars=300000)
        row,answer=sealed_step(session,i,header,rows,expected)
        previous=expected
        rows.append(row)
    original=session/f'{frontier:02}'
    stages=sorted(original.glob('provider-stage-*.json'))
    if not stages:
        raise ValueError('修订起点没有可复查的原始服务回包。')
    origin=dict(session=session.name,header_sha256=file_sha256(session/'session-header.json'),
                frontier=frontier,findings=findings,original_answer_sha256=file_sha256(original/'answer.json'),
                prefix_sha256=[file_sha256(session/f'{i:02}'/'sealed-step.json') for i in range(1,frontier)],
                original_stages={p.name:file_sha256(p) for p in stages})
    destination=session.with_name(session.name+'-r'+digest(origin)[:10])
    def verified_destination():
        _,child,_=load_job(destination)
        if child.get('revision')!=origin:
            raise ValueError('已有修订与当前原件不符。')
        verify_revision(destination,child)
        return destination
    if destination.exists():
        return verified_destination()
    with TemporaryDirectory(dir=session.parent) as work:
        stage=Path(work)/'course'
        (stage/'job-inputs').mkdir(parents=True)
        for i in range(1,len(bases)+1):
            name=f'{i:02}.json'
            shutil.copyfile(session/'job-inputs'/name,stage/'job-inputs'/name)
        child={**job,'session':destination.name,'revision':origin}
        child_header={**header,'job_sha256':digest(child)}
        atomic_json(stage/'job.json',child)
        atomic_json(stage/'session-header.json',child_header)
        atomic_json(stage/'manifest.json',{**child_header,'steps':rows[:-1]})
        shutil.copyfile(session/'reviewer-qualification.json',stage/'reviewer-qualification.json')
        for i in range(1,frontier+1):
            old=session/f'{i:02}'
            new=stage/old.name
            new.mkdir()
            paths=[old/'bundle.json',*sorted(old.glob('provider-stage-*.json'))]
            if i<frontier:
                chosen=read(old/'selected-attempt.json')
                paths.extend(old/name for name in (*chosen['files'],'selected-attempt.json','sealed-step.json') if name!='step.json')
                paths.extend(old.glob('scoped-receipt-*.json'))
                paths.extend(p for p in (old/'attempts').glob('[0-9]*/**/*') if p.is_file() and p.suffix in ('.json','.md'))
            for path in paths:
                if path.resolve()!=path or not path.is_file() or not path.is_relative_to(old):
                    raise ValueError('修订只能读取原停点内的正式决策资料。')
                target=new/path.relative_to(old)
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,target)
        try:
            stage.rename(destination)
        except FileExistsError:
            pass  # A concurrent recovery published the same immutable fork.
    return verified_destination()


def verified_revision_history(session,job):
    """Verify each inherited prefix back to the run that first froze the game."""
    history=[]
    seen={session.name}
    while origin:=job.get('revision'):
        if origin['session'] in seen:
            raise ValueError('课程修订来源形成循环。')
        history.append(verify_revision(session,job))
        session=job_directory(session.parent/origin['session'])
        seen.add(session.name)
        _,job,_=load_job(session)
    return history


def new_attempt(directory):
    parent=directory/'attempts'
    parent.mkdir(exist_ok=True)
    n=max((int(p.name) for p in parent.iterdir() if p.is_dir() and p.name.isdigit()),default=0)+1
    out=parent/f'{n:02}'
    out.mkdir()
    return out


def rejected_edits(attempt):
    """Give the local editor the exact proposals the same stop's validator rejected."""
    history={}
    for earlier in sorted(attempt.parent.iterdir()):
        path=earlier/'result.json'
        if earlier==attempt or not path.is_file():
            continue
        result=read(path)
        if result['status']=='completed':
            continue
        last=None
        for event in result['trace']:
            if event['event']=='model_response':
                last=event['response'].get('answer')
            if event['event']!='validation' or not last:
                continue
            for error in event['result']['errors']:
                # Both structural errors and the independent reader identify a specific field.
                field=error['message'].partition(' 原句')[0] if error['path']=='evidence' else error['path']
                if not isinstance(field,str) or not field.startswith('$.'):
                    continue
                item=error['message'][:500]
                history[field]=list(dict.fromkeys([*history.get(field,[]),item]))[-3:]
    return history


class RetryEditor:
    def __init__(self, model, findings, directory):
        self.model=model
        self.findings=findings
        self.directory=directory
        self.calls=0

    def complete(self,instructions,packet,schema):
        previous={}
        for key,target in packet['fields'].items():
            field='$'+''.join(f'[{part}]' if isinstance(part,int) else '.'+part for part in target['path'])
            if field in self.findings:
                previous[key]=self.findings[field]
        if previous:
            packet={**packet,'本题先前被退回的表述及原因':previous}
            instructions+=' 这些是同一题先前退回的意见。依据本次引用的证据修正，保留老师的原意和仍有效的条件。'
        reply=self.model.complete(instructions,packet,schema)
        self.calls+=1
        atomic_json(self.directory/f'editor-call-{self.calls:02}.json',dict(editor=self.model.identity(),
                    request_sha256=digest([instructions,packet,schema]),response_sha256=digest(reply),response=reply))
        return reply


def retry_editor(primary,findings,attempt,port,timeout):
    from .review_model import LocalReviewModel
    editor=primary
    if int(attempt.name)>=3 and primary.model!='qwen3:8b' and not primary.model.startswith('deepseek:'):
        alternate=LocalReviewModel('qwen3:8b',port,timeout,recover_service=True)
        try:
            alternate.identity()
        except RuntimeError:
            pass
        else:
            editor=alternate
    return RetryEditor(editor,findings,attempt)


def install(path, data):
    if path.exists():
        if path.resolve()!=path or path.read_bytes()!=data:
            raise ValueError(f'封存文件不一致，无法继续：{path.name}')
    else:
        atomic_bytes(path,data)


def select_attempt(directory, attempt, row):
    """Pick a successful attempt once. A crash while copying it can be replayed."""
    if row['status']!='completed' or attempt.parent!=directory/'attempts':
        raise ValueError('只能封存本题已经通过的尝试。')
    names=['answer.json','answer.md','claim-review.json','claim-reviews.json','damage-receipts.json',
           'lesson-question.json','result.json','step.json']
    names.extend(p.name for pattern in ('decision-audit-*.json','decision-edit-*.json')
                 for p in sorted(attempt.glob(pattern)))
    if read(attempt/'step.json')!=row:
        raise ValueError('本次封存的步骤记录不符。')
    atomic_json(directory/'selected-attempt.json',dict(attempt=attempt.name,
                files={name:file_sha256(attempt/name) for name in names}))


def finish_selection(directory, header, steps, expected):
    selected=read(directory/'selected-attempt.json')
    name=selected['attempt']
    if not isinstance(name,str) or not name.isascii() or not name.isdigit():
        raise ValueError('封存来源无效。')
    attempt=directory/'attempts'/name
    for filename,checksum in selected['files'].items():
        if Path(filename).name!=filename or filename in ('.','..'):
            raise ValueError('封存资料路径无效。')
        path=attempt/filename
        if path.resolve()!=path or file_sha256(path)!=checksum:
            raise ValueError('选中的原始尝试已改变。')
        if filename!='step.json':
            install(directory/filename,path.read_bytes())
    row=read(attempt/'step.json')
    _check_seal(directory,header,steps,expected,row)
    install(directory/'sealed-step.json',(attempt/'step.json').read_bytes())
    return row


def sealed_step(session,index,header,steps,expected):
    directory=session/f'{index:02}'
    row=read(directory/'sealed-step.json')
    return row,_check_seal(directory,header,steps,expected,row)


def _check_seal(directory,header,steps,expected,row,*,attempt=None):
    from .dialogue_session import checked_checkpoint
    from .review_recovery import _verify_author, _verify_tools
    from scripts.run_review_agent import api_round_generator
    bundle,answer=checked_checkpoint(directory.parent,len(steps)+1,{**header,'steps':[*steps,row]},attempt=attempt)
    if bundle!=expected or row.get('reused_from') or not row.get('mcp_protocol'):
        raise ValueError('已封存停点与本局真实上一停建议或工具记录不符。')
    result=read((attempt or directory)/'result.json')
    _verify_tools(bundle,result)
    _verify_author(directory,row,result,bundle['frame'],api_round_generator,verify_inputs=True,edit_directory=attempt)
    return answer


def publish_candidate(directory,attempt,header,steps,expected,row):
    try:
        _check_seal(directory,header,steps,expected,row,attempt=attempt)
    except (ValueError,KeyError,OSError) as exc:
        atomic_json(attempt/'publication-rejection.json',dict(reason=str(exc)))
        raise
    select_attempt(directory,attempt,row)
    return finish_selection(directory,header,steps,expected)


class RecordedDraft:
    """Replay original responses first. A writer may finish a missing original stage."""
    def __init__(self, directory, writer=None):
        paths=sorted(directory.glob('provider-stage-*.json'))
        if any(p.resolve()!=p or p.name!=f'provider-stage-{i:02}.json' for i,p in enumerate(paths,1)):
            raise ValueError('首稿记录路径或阶段顺序不符。')
        self.rows=[read(p) for p in paths]
        self.writer=writer
        self.replayed=0
        self.new_requests=0
        self.missing_stage=False
        self.record_new_stage=False
        flags={'bind_ally_evidence':'ally_evidence_contract','bind_action_evidence':'action_evidence_contract',
               'distinct_destinations':'distinct_destinations','position_sources':'position_sources','lane_grounding':'lane_grounding'}
        self.settings={}
        for name,key in flags.items() if self.rows else ():
            values={r.get(key,False) for r in self.rows}
            if len(values)!=1 or type(next(iter(values))) is not bool:
                raise ValueError('首稿中混有不同版本的写作规则。')
            self.settings[name]=values.pop()

    def complete(self,messages,schema,*,usage):
        from .model_api import _wire_messages
        from .review_wire import writer_tool_receipts
        self.record_new_stage=False
        if not self.rows:
            if self.writer is None:
                self.missing_stage=True
                raise ValueError('这道题的下一段首稿还未收到。')
            self.record_new_stage=True
            self.new_requests+=1
            return self.writer.complete(messages,schema,usage=usage)
        row=self.rows[0]
        outgoing=_wire_messages(messages,schema)
        failed_shape=row.get('error_type')=='ModelDraftSyntaxError' and row['response'] is None
        if (row['messages_sha256']!=digest(outgoing) or row['response_schema_sha256']!=digest(schema)
                or row.get('input_receipts')!=writer_tool_receipts(outgoing)
                or not row.get('usage') or any(x.get('provider')!='deepseek' or not x.get('completion_tokens') for x in row['usage'])
                or not (failed_shape and row['response_sha256'] is None or
                        row['response'] is not None and not row.get('error_type') and digest(row['response'])==row['response_sha256'])):
            raise ValueError('实际首稿、计量、MCP 回执或原始问题在重放时不匹配。')
        self.rows.pop(0)
        self.replayed+=1
        usage.extend(row['usage'])
        if failed_shape:
            from .model_api import ModelDraftSyntaxError
            raise ModelDraftSyntaxError('原始模型回包无法按约定格式读取。')
        return row['response']
