"""Check named participants in observations against the roster of this specific replay."""
from functools import lru_cache
import json
from pathlib import Path
import re


PATCH = '16.22.1'
SOURCE = f'https://ddragon.leagueoflegends.com/cdn/{PATCH}/data/zh_CN/champion.json'
PROFILE = Path(__file__).with_name('profiles') / 'champion_names_zh_16_22.json'


def normalize_names(payload, evidence):
    if (payload.get('version') != PATCH or payload.get('type') != 'champion'
            or evidence.get('http_status') != 200 or evidence.get('requested_url') != SOURCE
            or not re.fullmatch('[0-9a-f]{64}', evidence.get('sha256') or '')):
        raise ValueError('英雄名称来源或版本不符。')
    names={}
    for name, row in sorted(payload['data'].items()):
        if row.get('id') != name or not all(isinstance(row.get(k),str) and row[k].strip() for k in ('name','title')):
            raise ValueError('名称目录缺少英雄标识或国服名称。')
        names[name]=[row['name'],row['title']]
    if not names:
        raise ValueError('英雄名称目录为空。')
    return dict(version=PATCH,source=SOURCE,sha256=evidence['sha256'],names=names)


@lru_cache(maxsize=1)
def _registered():
    catalog=json.loads(PROFILE.read_bytes())['names']
    owners={}
    for champion, names in catalog.items():
        for alias in (champion,*names):
            if len(alias)>=2:
                owners.setdefault(alias.casefold(),set()).add(champion)
    unique={a:next(iter(ids)) for a,ids in owners.items() if len(ids)==1}
    words='|'.join(map(re.escape,sorted(unique,key=len,reverse=True)))
    mentioned=re.compile(r'(?<![A-Za-z0-9_])('+words+r')(?![A-Za-z0-9_])',re.I)
    return unique,mentioned


_ACTION=re.compile(r'^(?:也|还|仍|都|正|当前|本帧|已经|刚刚|刚)?(?:在|位于|出现在)(?:本人|你的|我方|己方|河道|上路|中路|下路|野区|塔下|东|西|南|北|身旁|附近)'
                   r'|^(?:已经|刚刚|刚|本帧)(?:露头|现身|死亡|阵亡|交出|释放|击杀|发出)')
_EXAMPLE=re.compile(r'比如|例如|假设|假如|换成|打比方|举例|对比|类似|像是|如果|要是|一旦|若|有可能|可能是|未确认|不是|排除')


def roster_findings(frame, lines):
    if (not str(frame.get('decision',{}).get('build','')).startswith('16.22.')
            or len(frame.get('lineup',[]))!=10):
        return {}
    roster={h['champion'].casefold() for h in frame['lineup']}
    if len(roster)!=10:
        return {}
    owners,pattern=_registered()
    issues={}
    for entry in lines.values():
        for clause in re.split(r'[。；;！？!?\n]',entry['text']):
            if _EXAMPLE.search(clause):
                continue
            for mention in pattern.finditer(clause):
                tail=clause[mention.end():].lstrip()
                if owners[mention[1].casefold()].casefold() not in roster and _ACTION.match(tail):
                    issues[entry['field']]=f'本局十人名单里没有{mention[1]}。请从这次行动或位置样点核对是谁，查不到就保留未知。'
                    break
    return issues
