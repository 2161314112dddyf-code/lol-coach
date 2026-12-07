"""Revise cited sentences without regenerating already-checked game metadata."""
from copy import deepcopy
import json
import re

from .model_api import ModelDraftSyntaxError
from .reasoning_frame import canonical


def _sentences(node, path=()):
    if isinstance(node, str) and re.search('[\u3400-\u9fff]',node):
        yield path, node
    elif isinstance(node, dict):
        for key,value in node.items():
            if key not in ('facts_used','fact_refs','current_fact_refs','references','value'):
                yield from _sentences(value, (*path,key))
    elif isinstance(node,list):
        for index,value in enumerate(node):
            yield from _sentences(value, (*path,index))


def _field_path(parts):
    return '$'+''.join(f'[{part}]' if isinstance(part,int) else '.'+part for part in parts)


def sole_cited_field(answer, errors):
    """Last-budget editing needs one actual sentence and its exact independently quoted location."""
    if len(errors)!=1 or errors[0].get('path')!='evidence':
        return None
    issue=errors[0]['message']
    for parts,sentence in _sentences(answer):
        path=_field_path(parts)
        if issue.startswith(path+' 原句“'+sentence+'”。'):
            return path
    return None


def only_changed_field(prior, candidate, path):
    for parts,old in _sentences(prior):
        if _field_path(parts)!=path:
            continue
        try:
            new=candidate
            for part in parts:
                new=new[part]
        except (KeyError,IndexError,TypeError):
            return False
        if not isinstance(new,str) or not new.strip() or old==new:
            return False
        expected=deepcopy(prior)
        dest=expected
        for part in parts[:-1]:
            dest=dest[part]
        dest[parts[-1]]=new
        return expected==candidate
    return False


def _sentence_for_edit(text):
    text = re.sub(r'(?i)\b(?:0x[\da-f]+|f_[\da-f]{8,}|(?:actual|frame|change)_[\w-]+|[0-9a-f]{24,}|F\d+)\b','',text)
    text = re.sub(r'\[\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*\]','该位置',text)
    return re.sub(r'[（(](?:如|例如)?[ ，、,]*[）)]','',text).strip()


def repair_cited_prose(client, usage, messages, errors, prior, *, final_field=None):
    if not errors or any(error['path'] != 'evidence' for error in errors):
        return None
    table = {}
    for parts, sentence in _sentences(prior):
        path = _field_path(parts)
        table[path] = (f'T{len(table)+1:02}', parts, sentence)
    cited = {}
    for error in errors:
        path,sep,reason = error['message'].partition(' 原句')
        if not sep or path not in table:
            return None
        cited.setdefault(table[path][0],[]).append(reason)
    properties = {name:dict(type='string',minLength=1) for name in cited}
    schema = dict(type='object',properties=properties,required=list(cited),additionalProperties=False)
    source = {name:dict(field=path,text=sentence) for path,(name,_,sentence) in table.items()}
    receipts = [m for m in messages[2:] if m['role']=='user' and m['content'].startswith('{')
                and 'tool_results' in json.loads(m['content'])]
    request = [dict(role='system',content=(
        '你在修订给这名玩家的讲义。逐条对照原句和游戏证据，修正具体错误。保住这句话有价值的判断，'
        '当时事实、根据指令的推测和未来条件要分开。本人给新移动指令就能改向。'
        '只改列明的原字段。若需要相邻句帮助理解，先读它，不改动它。不要额外发明走向、人、地形、技能或盈亏。'
        '如果工具已经给出地标和方位，就告诉玩家朝哪个地标走、到哪一步核对。它不能证明营地还活着或路上安全。'
        '敌人的最后可见位置、此刻能否看见他、他是否已到某入口是三个问题，准确限定还需确认的那一项。'
        '面向学生的句子直接说游戏动作，不报证据编号、内部选项名或原始坐标。'
        '输出 {T编号:修正后的完整原字段}，每个被指出的字段都要处理。编号只用作 JSON 键。'
        '如果确实必须改首选、额外查资料或增删条件结构，输出 {"replan":true} 让宿主重开整段。')),
        messages[1],*receipts,dict(role='user',content=canonical(dict(lesson=source,issues=cited)))]
    replan = dict(type='object',properties={'replan':{'const':True}},required=['replan'],additionalProperties=False)
    if final_field:
        if final_field!=sole_cited_field(prior,errors):
            raise ModelDraftSyntaxError('最后一次仅可修改独立审核逐字定位的一个原句。')
        name,_,old = table[final_field]
        reason = errors[0]['message'][len(final_field+' 原句“'+old+'”。'):]
        request = [dict(role='system',content=(
            '给一位英雄联盟玩家修正原建议中的一个已核实的问题。只使用附带审核意见明示的事实，'
            '保留其余成立条件。用一两句告诉玩家怎么做、还需看什么。未看见、最后出现在哪里和'
            '是否已到特定入口要分别说明。相对方位可以用于选择走法，不能证明可达、野怪存活或路径安全。'
            '不引用技术编号、路径或坐标。只返回此句的完整替换，不新增另一套打法。')),
            dict(role='user',content=canonical(dict(sentence=_sentence_for_edit(old),
                correction=_sentence_for_edit(reason),reply_field=name)))]
    edits = client.complete(request, schema if final_field else {'anyOf':[schema,replan]},usage=usage)
    if edits == {'replan':True}:
        if final_field:
            raise ModelDraftSyntaxError('最后一次逐句修订不能重新规划。')
        return None
    if not isinstance(edits,dict) or not set(cited)<=edits.keys()<=properties.keys():
        raise ModelDraftSyntaxError('逐句修正缺少被指出的字段，或加入了无关字段。')
    patched = deepcopy(prior)
    for name,parts,_ in table.values():
        if name in edits:
            if not isinstance(edits[name],str) or not edits[name].strip():
                raise ModelDraftSyntaxError('修订后的讲解须有正文。')
            parent = patched
            for part in parts[:-1]:
                parent = parent[part]
            parent[parts[-1]] = edits[name]
    return {'answer':patched}
