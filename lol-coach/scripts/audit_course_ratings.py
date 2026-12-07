"""Check independent readings against the saved first and final drafts of each stop."""
import argparse
from collections import Counter
import json
from pathlib import Path

from lol_coach.reasoning_frame import digest


def audit(session, ratings):
    manifest = json.loads((session/'manifest.json').read_bytes())
    counts = {name:Counter() for name in ('first','last','accepted_last')}
    for i,step in enumerate(manifest['steps'],1):
        directory = session/f'{i:02}'
        review = json.loads((ratings/f'{i:02}.json').read_bytes())
        bundle = json.loads((directory/'bundle.json').read_bytes())
        result = json.loads((directory/'result.json').read_bytes())
        if (review['run']!=session.name or review['step']!=i or review['frame_id']!=step['frame_id']
                or review['status']!=step['status'] or result['status']!=step['status']):
            raise ValueError(f'{i} 的读稿记录与本次运行不符。')
        drafts = [(e['call'],e['response']['answer']) for e in result['trace'] if e['event']=='model_response'
                  and isinstance(e['response'].get('answer'),dict)]
        if not drafts:
            if review['answers'] or step['status']=='completed':
                raise ValueError(f'{i} 缺少已评级的原始答卷。')
            counts['first']['no_draft']+=1
            counts['last']['no_draft']+=1
            continue
        for key,(call,answer) in [('first',drafts[0]),('last',drafts[-1])]:
            record = review['answers'][key]
            if (digest(answer)!=record['sha'] or call!=record['call'] or record['judgment'] not in ('error','pass','uncertain')
                    or record['quote'] not in json.dumps(answer,ensure_ascii=False)
                    or any(fid not in bundle['frame']['facts'] for fid in record['facts'])):
                raise ValueError(f'{i} 的 {key} 读稿不能对应到正文及冻结事实。')
            counts[key][record['judgment']]+=1
            if key=='last' and step['status']=='completed':
                counts['accepted_last'][record['judgment']]+=1
    return {key:dict(val) for key,val in counts.items()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session',type=Path)
    parser.add_argument('ratings',type=Path)
    args=parser.parse_args()
    print(json.dumps(audit(args.session,args.ratings),ensure_ascii=False,indent=2))
