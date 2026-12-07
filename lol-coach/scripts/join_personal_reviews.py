"""Join consecutive, independently sealed segments of one personal course without model calls."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import sleep

from lol_coach.dialogue_session import checked_checkpoint
from lol_coach.file_model_bridge import ROOT, atomic_json, file_sha256
from lol_coach.reasoning_frame import digest
from scripts.run_review_agent import match_sequence_paths, render_map_review


def read(path):
    return json.loads(path.read_bytes())


def join(sequence, prefix, prefix_length, tail, output, *, follow=False):
    paths=match_sequence_paths(sequence)
    selection=read(sequence)
    if not 0 < prefix_length < len(paths):
        raise ValueError('分段位置越过原选点。')
    output=output.resolve()
    private=(ROOT/'data/private/reasoning_sessions').resolve()
    sources=[prefix.resolve(),tail.resolve()]
    if (output.parent!=private or output.exists() or any(p.parent!=private for p in sources)
            or len(set([*sources,output]))!=3):
        raise ValueError('需要三个独立的本机私有会话目录，以及未使用的输出目录。')
    headers=[read(s/'session-header.json') for s in sources]
    if any(h['perspective']!='personal' or h['verified_subject']!=headers[0]['verified_subject'] for h in headers):
        raise ValueError('分段不属于同一名玩家和同一局。')
    if headers[1]['planned_stops']!=len(paths)-prefix_length:
        raise ValueError('后段题数与原选点不符。')
    manifest={**headers[0],'steps':[],'backend':'assembled','planned_stops':len(paths)}
    manifest.pop('run_signature',None)
    manifest['segments']=[dict(session=p.name,header_sha256=file_sha256(p/'session-header.json')) for p in sources]
    output.mkdir()
    atomic_json(output/'session-header.json',manifest)
    prev_id=prev_answer=prev_at=None
    for idx,raw_path in enumerate(paths,1):
        side=int(idx>prefix_length)
        n=idx-prefix_length if side else idx
        source=sources[side]
        chapter=source/f'{n:02}'
        row_path=chapter/'sealed-step.json'
        while not row_path.is_file():
            if not follow or (source/'manifest.json').is_file():
                raise ValueError(f'第 {idx} 停尚未独立封存。')
            sleep(5)
        row=read(row_path)
        bundle,answer=checked_checkpoint(source,n,{**headers[side],'steps':[None]*(n-1)+[row]})
        frame=bundle['frame']
        raw=read(raw_path)['frame']
        plan=frame['task'].get('previous_plan')
        if (any(frame['decision'][field]!=raw['decision'][field]
                for field in ('observer_team_id','player_entity_id','at_seconds','build'))
                or row['source_sha256']!=selection['source_sha256']
                or (idx==1 and plan) or (idx>1 and (not plan or
                    (plan.get('previous_frame_id'),plan.get('previous_answer_sha256'),plan.get('previous_at_seconds'))
                    !=(prev_id,prev_answer,prev_at)))):
            raise ValueError(f'第 {idx} 停与原选点或上一答不符。')
        result=read(chapter/'result.json')
        if result['status']!='completed' or result['validation']['status']!='PASS' or result['answer']!=answer:
            raise ValueError(f'第 {idx} 停结果与封存答卷不符。')
        with TemporaryDirectory(dir=output) as temporary:
            staged=Path(temporary)/'chapter'
            shutil.copytree(chapter,staged,ignore=shutil.ignore_patterns('execution*'))
            if file_sha256(staged/'sealed-step.json')!=file_sha256(row_path):
                raise ValueError('复制期间原封存发生变化。')
            staged.rename(output/f'{idx:02}')
        manifest['steps'].append(row)
        prev_id,prev_answer,prev_at=frame['frame_id'],digest(answer),frame['decision']['at_seconds']
        print(f'已核对第 {idx}/{len(paths)} 停',flush=True)
    (output/'review.md').write_text(render_map_review(manifest['steps'],end_seconds=selection.get('end_seconds')),encoding='utf-8')
    manifest['map_review']='review.md'
    atomic_json(output/'manifest.json',manifest)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('sequence','prefix','tail','output'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--prefix-length',type=int,required=True)
    p.add_argument('--follow',action='store_true')
    join(**vars(p.parse_args()))
