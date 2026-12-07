"""Apply a local editor's proposed changes to one rejected, same-frame draft."""
from copy import deepcopy
from .file_model_bridge import FileModelBridge
from .reasoning_frame import canonical, digest


def local_editor(directory, timeout):
    bridge = None

    def edit(frame, answer, errors, trace):
        nonlocal bridge
        if bridge is None:
            bridge = FileModelBridge(directory, timeout_seconds=timeout)
        receipts = [e['results'] for e in trace if e['event']=='tool_results']
        payload = dict(frame=frame, rejected_answer=answer, answer_sha256=digest(answer),
                       issues=errors, tool_receipts=receipts)
        request = dict(messages=[dict(role='system', content=(
            '在本机编辑这次审核退回的答卷。按当时己方证据和真实回执修正原句及相关冲突。'
            '保留正确内容。不访问后续、旧课或网络。逐项给出从根开始的路径数组、替换值与理由。'
            '由另一位评阅者重新审核。')),dict(role='user',content=canonical(payload))],tools=[],
            response_schema={'type':'object','properties':{'answer_sha256':{'const':digest(answer)},
            'edits':{'type':'array','minItems':1,'items':{'type':'object','required':['path','value','reason']}}},
            'required':['answer_sha256','edits']})
        return apply_frame_edits(frame, answer, bridge(request).get('answer',{}))
    return edit


def apply_frame_edits(frame, answer, revision):
    revised = apply_edits(answer, revision)
    if isinstance(revised.get('facts_used'),list):
        from .review_wire import _citations
        existing = {r.get('fact_id') for r in revised['facts_used'] if isinstance(r,dict)}
        for fid in _citations({k:v for k,v in revised.items() if k!='facts_used'}):
            if fid in frame['facts'] and fid not in existing:
                revised['facts_used'].append(dict(fact_id=fid,value=deepcopy(frame['facts'][fid]['value'])))
                existing.add(fid)
    return revised


def apply_edits(answer, revision):
    if set(revision) != {'answer_sha256','edits'} or revision['answer_sha256'] != digest(answer):
        raise ValueError('修订与被退回的答卷不一致。')
    edits = revision['edits']
    if not isinstance(edits,list) or not 1 <= len(edits) <= 64:
        raise ValueError('需要逐项列出修订字段。')
    card = deepcopy(answer)
    changed = set()
    for edit in edits:
        if not isinstance(edit,dict) or set(edit) != {'path','value','reason'} or not isinstance(edit['reason'],str) or not edit['reason'].strip():
            raise ValueError('修订缺少字段、替换值或理由。')
        path = edit['path']
        if (not isinstance(path,list) or not path or not all(type(k) in (str,int) for k in path)
                or not isinstance(path[0],str) or path[0] in ('frame_id','schema','facts_used')
                or any(type(k) is int and k<0 for k in path)
                or any(tuple(path[:n]) in changed for n in range(1,len(path)+1))
                or any(other[:len(path)] == tuple(path) for other in changed)):
            raise ValueError('修订路径无效或重叠。')
        target = card
        try:
            for key in path[:-1]:
                target = target[key]
            if not isinstance(target,(list,dict)):
                raise ValueError('修订路径没有对应字段。')
            target[path[-1]] = deepcopy(edit['value'])
        except (TypeError,KeyError,IndexError):
            raise ValueError('修订路径没有对应字段。') from None
        changed.add(tuple(path))
    if card == answer:
        raise ValueError('修订没有改变答卷。')
    return card
