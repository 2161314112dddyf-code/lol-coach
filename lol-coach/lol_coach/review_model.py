"""Stateless local inference for independent review. The lesson writer is separate."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

from .reasoning_frame import canonical


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('本机审稿接口拒绝重定向。')


def claim_sources(value, prefix=''):
    if isinstance(value,dict):
        for key,item in value.items():
            if key not in ('解释字段','行动字段说明','field_being_checked','时态与用途','子句规则'):
                yield from claim_sources(item, (prefix+'.'+key).lstrip('.'))
    elif isinstance(value,list):
        for i,item in enumerate(value):
            yield from claim_sources(item, f'{prefix}[{i}]')
    elif value is not None:
        yield prefix or 'evidence',value


def claim_fragments(evidence,line):
    fragments=[s.strip() for s in re.split(r'(?<=[。；;！？])',line) if s.strip()]
    if isinstance(evidence,dict) and evidence.get('子句规则'):
        return [s for s in fragments if re.search(r'[\u3400-\u9fffA-Za-z0-9]',s)]
    return fragments


def verify_judgment(row, evidence, line):
    facts = dict(claim_sources(evidence))
    fragments = claim_fragments(evidence,line)
    if isinstance(row,dict) and 'parts' in row:
        parts=row['parts']
        expected=list(dict.fromkeys(fragments))
        if (not isinstance(parts,list) or len(parts)!=len(expected) or not parts
                or any(not isinstance(part,dict) or 'parts' in part for part in parts)):
            raise ValueError('分句复核的原始回包不完整。')
        for part,sentence in zip(parts,expected):
            verify_judgment(part,evidence,sentence)
        priority={'OK':0,'UNRESOLVED':1,'ERROR':2}
        selected=max(parts,key=lambda p:priority[p['vote']])
        if row!={**selected,'parts':parts}:
            raise ValueError('整句结论与各句核对结果不符。')
        return row
    if (not isinstance(row,dict) or set(row)!={'quote','source_key','reason','vote','observed'} or
            row['quote'] not in fragments or row['source_key'] not in facts or
            row['observed']!=facts[row['source_key']] or row['vote'] not in ('ERROR','OK','UNRESOLVED') or
            not isinstance(row['reason'],str) or len(row['reason'].strip())<4):
        raise ValueError('独审意见与原句或该帧事实不符。')
    return row


class LocalReviewModel:
    def __init__(self, model='qwen3:4b-instruct', port=11434, timeout=180, *, recover_service=False):
        if (not re.fullmatch(r'[A-Za-z0-9._-]+:[A-Za-z0-9._-]+', model)
                or 'cloud' in model.lower() or not 1 <= port <= 65535 or timeout <= 0):
            raise ValueError('审稿需要本机已安装的带标签模型。')
        self.base = f'http://127.0.0.1:{port}/api/'
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self.model = model
        self.timeout = timeout
        self.model_digest = None
        self.weights_digest = None
        self.thinking_option = False
        self.recover_service=recover_service
        self.service_lock=threading.Lock()

    def _restore_service(self):
        """Recover a lost loopback listener. The already-installed weights are still checked by identity()."""
        with self.service_lock:
            def listening():
                try:
                    with self.http.open(self.base+'tags',timeout=1) as response:
                        return isinstance(json.load(response).get('models'),list)
                except (OSError,ValueError):
                    return False
            if listening():
                return
            exe=shutil.which('ollama')
            if not exe:
                raise RuntimeError('找不到已安装的本机 Ollama 服务。')
            process=subprocess.Popen([exe,'serve'],env={**os.environ,'OLLAMA_HOST':self.base.split('/')[2]},
                                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),start_new_session=os.name!='nt')
            for _ in range(30):
                if listening():
                    return
                if process.poll() is not None:
                    break
                time.sleep(0.5)
            raise RuntimeError('本机审稿服务启动后没有提供可用的权重列表。')

    def _call(self, path, body=None):
        req = urllib.request.Request(self.base + path, headers={'Content-Type':'application/json'},
                                     data=canonical(body).encode() if body is not None else None)
        for attempt in range(3):
            try:
                with self.http.open(req, timeout=self.timeout) as response:
                    return json.load(response)
            except (OSError, ValueError) as exc:
                cause=exc.reason if isinstance(exc,urllib.error.URLError) else exc
                retryable=isinstance(cause,(ConnectionError,TimeoutError))
                if isinstance(exc,urllib.error.HTTPError):
                    retryable=exc.code in (502,503,504)
                if not retryable or attempt==2:
                    raise RuntimeError(f'本机独立审稿接口 {path} 无法完成：{exc}') from exc
                if self.recover_service and isinstance(cause,ConnectionRefusedError):
                    self._restore_service()
                    if self.model_digest and path=='chat':
                        self.identity(refresh=True)
                time.sleep(0.5*(attempt+1))

    def identity(self, *, refresh=False):
        if self.model_digest is None or refresh:
            tags = self._call('tags').get('models', [])
            entry = next((row for row in tags if row.get('name') == self.model), {})
            info = self._call('show', {'model':self.model}) if entry else {}
            if (not re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', entry.get('digest', ''))
                    or info.get('remote_model') or info.get('remote_host')
                    or info.get('details', {}).get('format') != 'gguf'):
                raise RuntimeError(f'本机缺少可离线推理的审稿权重 {self.model}。')
            weights = re.search(r'(?im)^FROM[^\r\n]*sha256[-:]([a-f0-9]{64})\s*$',info.get('modelfile',''))
            manifest=entry['digest'].removeprefix('sha256:')
            if self.model_digest and (manifest,weights[1] if weights else None)!=(self.model_digest,self.weights_digest):
                raise RuntimeError('服务恢复后的审稿权重与本次课程的权重摘要不一致。')
            self.thinking_option = 'thinking' in info.get('capabilities',[])
            self.model_digest = manifest
            self.weights_digest = weights[1] if weights else None
        identity = {'model':self.model,'manifest_sha256':self.model_digest}
        if self.weights_digest:
            identity['weights_sha256'] = self.weights_digest
        return identity

    def classify(self, source, line):
        """Read one untrusted source/claim pair in a fresh context without the selector's verdict."""
        self.identity()
        rules = ('Decide whether a coach makes a factual error about the PRESENT game state. '
                 'A conditional advice to wait and check is permitted. Known present facts are not permanent. '
                 'An issued order is not proof of execution. Respond with exactly one English word: ERROR or OK. No explanation.')
        if isinstance(source,dict) and 'conditions_in_the_same_advice' in source:
            rules += (' Interpret the specific sentence together with its conditions. A request to observe or wait '
                      'does not assert that the condition is met. Report ERROR for a concrete factual mistake, '
                      'not because this source alone omits a fact or another tactic could be better. '
                      'A new command overrides an old command. Previous advice describes a plan, not an executed action. '
                      'A question may explicitly ask the player to check an unknown.')
        if isinstance(source,dict) and '解释字段' in source:
            rules += (' This field states an observable trigger for a FUTURE action. For example '
                      '"seeing an ally move toward you" means IF you later see the ally move toward you. '
                      'A missing observation that it has already happened is consistent with the trigger. '
                      'Only its embedded factual premises or a physically impossible trigger can be wrong.')
        if isinstance(source,dict) and source.get('时态与用途'):
            rules += ' '+source['时态与用途']['meaning']
        path = source.get('field_being_checked','') if isinstance(source,dict) else ''
        if (isinstance(source,dict) and source.get('行动字段说明') or path.startswith('$.role_assignments')
                or path.startswith('$.options') and path.endswith('.action')):
            rules += (' This field proposes a role or a possible course of action. Do not treat the proposal as '
                      'a claim that the ally has already agreed or that an earlier move command will carry it out. '
                      'Check its explicit factual premises and feasibility under its stated assumptions.')
        if isinstance(source,dict) and '解释字段' in source:
            line='玩家接下来的触发条件，假如画面中能确认以下情况才执行：'+line
        evidence = source if isinstance(source,str) else canonical(source)
        body = dict(model=self.model,stream=False,messages=[dict(role='system',content=rules),
                    dict(role='user',content='已知：'+evidence+'\n待核原话：'+line)],
                    options=dict(temperature=0,seed=31,num_ctx=16384,num_predict=48))
        if self.thinking_option:
            body['think']=False
        result = self._call('chat',body)
        vote = result.get('message',{}).get('content','').strip()
        if (vote not in ('ERROR','OK') or result.get('done') is not True or result.get('done_reason')!='stop'
                or result.get('model')!=self.model or not 0<result.get('prompt_eval_count',0)<8100):
            raise ValueError('独立原句判定未完成。')
        return vote

    def adjudicate(self, evidence, line):
        """Produce a field-bound, sourced finding independently of the broad selector."""
        fragments = list(dict.fromkeys(claim_fragments(evidence,line)))
        if isinstance(evidence,dict) and (evidence.get('行动字段说明') or evidence.get('时态与用途')) and len(fragments)>1:
            parts=[self.adjudicate(evidence,sentence) for sentence in fragments]
            priority={'OK':0,'UNRESOLVED':1,'ERROR':2}
            return {**max(parts,key=lambda part:priority[part['vote']]),'parts':parts}
        facts = dict(claim_sources(evidence))
        if not facts or not fragments:
            raise ValueError('原句复核缺少可引用的证据。')
        schema = dict(type='object', properties={
            'quote':{'enum':fragments},'source_key':{'enum':list(facts)},
            'reason':{'type':'string','minLength':4,'maxLength':190},'vote':{'enum':['OK','ERROR','UNRESOLVED']}},
            required=['quote','source_key','reason','vote'],additionalProperties=False)
        rules = ('独立核查一段话。先从原句里选定逐字摘录和一项冻结事实，再解释两者关系。'
                 '只用 evidence 中真实内容。同条件同时间的事实冲突，或把尚待查证的情况说成已发生，才退回 ERROR。'
                 '打算改点、等某人出现、如果满足条件才行动，都是建议；不能当成已执行。'
                 '间距缩短和剩余间距含义不同。上一次的建议只用来核对原句中回顾上次的部分。'
                 '若原句与证据相容请给 OK。确有重要断言但给的依据不够辨明，给 UNRESOLVED 并写明要补什么。'
                 '只评论选定的逐字摘录，不得为它增加别的方向、人物或承诺。')
        scope=evidence.get('解释字段') if isinstance(evidence,dict) else None
        if scope:
            rules+=' '+scope+' 不能用“尚未看到这个动作”否决将来看到才执行的条件。'
        if isinstance(evidence,dict) and evidence.get('行动字段说明'):
            rules+=' '+evidence['行动字段说明']
        if isinstance(evidence,dict) and evidence.get('时态与用途'):
            rules+=' '+evidence['时态与用途']['meaning']
        result=self.complete(rules,dict(line=line,evidence=facts),schema)
        if (set(result)!=set(schema['required']) or result['quote'] not in fragments or
                result['source_key'] not in facts or not isinstance(result['reason'],str) or
                len(result['reason'].strip())<4 or result['vote'] not in ('ERROR','OK','UNRESOLVED')):
            raise ValueError('独审的结论没有引用这句话和同一帧的证据。')
        return {**result,'observed':facts[result['source_key']]}

    def complete(self, instructions, packet, schema):
        self.identity()
        messages=[dict(role='system',content=instructions),dict(role='user',content=canonical(packet))]
        for context,limit in ((16384,3000),(24576,4500)):
            body=dict(model=self.model,stream=False,format=schema,messages=messages,
                      options=dict(temperature=0,seed=31,num_ctx=context,num_predict=limit))
            if self.thinking_option:
                body['think']=False
            result=self._call('chat',body)
            count=result.get('prompt_eval_count',0)
            reason=result.get('done_reason')
            if result.get('model')!=self.model or result.get('done') is not True or not isinstance(count,int) or count<=0:
                raise ValueError('本机审稿接口没有交回完整的该模型推理记录。')
            if reason in (None,'stop') and count<context-1536:
                return json.loads(result['message']['content'])
            if reason not in (None,'stop','length'):
                raise ValueError(f'本机审稿推理中断，终止原因 {reason}。')
        raise ValueError(f'两档本机审稿容量均未得到完整答卷。输入 {count} token，上限 {context}，终止原因 {reason}。')
