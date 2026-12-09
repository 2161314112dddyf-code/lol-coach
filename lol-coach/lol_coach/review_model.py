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
from pathlib import Path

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

    def bind(self, directory=None, private_markers=()):
        """Local inference sends nothing off the machine and has no token bill."""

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


class DeepSeekReviewModel(LocalReviewModel):
    """Independent review through the DeepSeek API instead of a local Ollama model.

    Opt-in with ``--review-model deepseek:<provider model>``. The prompts, schemas and
    result checks are the local reviewer's; only the transport changes. The writer and
    this reviewer may then be the same provider model, so the review is a second,
    fresh-context pass rather than an independent model.
    """

    PREFIX = 'deepseek:'

    def __init__(self, model='deepseek:deepseek-flash', port=11434, timeout=180, *, recover_service=False):
        from .model_api import ModelAPI, _setting
        provider = model.removeprefix(self.PREFIX)
        self.client = ModelAPI(_setting('DEEPSEEK_API_KEY'), provider, timeout)
        self.client.retry_transient = True
        # Same as the local reviewer's think=False: a verdict, not a reasoning transcript. With
        # thinking on, a full-card review can spend max_tokens before it writes the JSON.
        self.client.reasoning_effort = 'none'
        self.model = self.PREFIX + provider
        self.timeout = timeout
        self.model_digest = None
        self.weights_digest = None
        self.thinking_option = False
        self.recover_service = False
        self.service_lock = threading.Lock()
        self.usage = []
        self.usage_log = None

    def bind(self, directory=None, private_markers=()):
        """Record token receipts beside the course and refuse requests carrying local identifiers."""
        self.client.private_source_markers = tuple(m for m in private_markers if m)
        self.usage_log = None if directory is None else Path(directory)/'reviewer-usage.jsonl'

    def _record(self, rows):
        self.usage.extend(rows)
        if self.usage_log is not None and rows:
            with self.service_lock, open(self.usage_log, 'a', encoding='utf-8') as out:
                for row in rows:
                    out.write(json.dumps(dict(row, purpose=row.get('purpose', 'independent_review')),
                                         ensure_ascii=False, sort_keys=True)+'\n')

    def identity(self, *, refresh=False):
        return {'model': self.model, 'provider': 'deepseek-api'}

    def _call(self, path, body=None):
        if path != 'chat':
            raise RuntimeError(f'DeepSeek 审稿不支持本机接口 {path}。')
        from .model_api import ModelAPIError, _unique_object, _unwrap_json_fence, _wire_messages
        schema = body.get('format')
        one_word = schema is None
        if one_word:
            schema = dict(type='object', properties={'vote': {'enum': ['ERROR', 'OK']}},
                          required=['vote'], additionalProperties=False)
        messages = [dict(m) for m in body['messages']]
        usage = []
        last = None
        for _ in range(2):
            try:
                content = _unwrap_json_fence(self.client._content(_wire_messages(messages, schema), usage))
                result = json.loads(content, object_pairs_hook=_unique_object)
                _check_schema(result, schema)
                break
            except (ModelAPIError, ValueError) as exc:
                last = exc
        else:
            self._record(usage)
            raise RuntimeError(f'DeepSeek 独立审稿未交回符合格式的答卷：{last}') from last
        self._record(usage)
        # Real token counts stay in self.usage. The local reviewer's prompt_eval_count guards an
        # Ollama context window that silently truncates; the API has no such window to overflow.
        return {'model': self.model, 'done': True, 'done_reason': 'stop', 'prompt_eval_count': 1,
                'message': {'content': result['vote'] if one_word else canonical(result)}}

    def complete(self, instructions, packet, schema):
        messages = [dict(role='system', content=instructions), dict(role='user', content=canonical(packet))]
        result = self._call('chat', dict(model=self.model, stream=False, format=schema, messages=messages))
        return json.loads(result['message']['content'])


def _check_schema(value, schema):
    """Ollama enforces ``format``; the API only promises a JSON object, so check it here."""
    try:
        import jsonschema
    except ImportError:
        problem = _schema_problem(value, schema, '$')
        if problem:
            raise ValueError(f'审稿答卷不符合格式：{problem}') from None
        return
    try:
        jsonschema.validate(value, schema)
    except jsonschema.ValidationError as exc:
        raise ValueError(f'审稿答卷不符合格式：{exc.message[:160]}') from None


_TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool,
          'integer': int, 'number': (int, float), 'null': type(None)}


def _schema_problem(value, schema, where):
    """Subset of JSON Schema used by the review contracts; other keywords are not checked."""
    if not isinstance(schema, dict):
        return None
    kinds = schema.get('type')
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        ok = any(isinstance(value, _TYPES[k]) and not (k in ('integer', 'number') and isinstance(value, bool))
                 for k in kinds if k in _TYPES)
        if not ok:
            return f'{where} 类型应为 {kinds}'
    if 'enum' in schema and value not in schema['enum']:
        return f'{where} 不在允许值内'
    if 'const' in schema and value != schema['const']:
        return f'{where} 与固定值不符'
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', len(value)):
            return f'{where} 长度不符'
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', len(value)):
            return f'{where} 项数不符'
        for i, item in enumerate(value):
            problem = _schema_problem(item, schema.get('items'), f'{where}[{i}]')
            if problem:
                return problem
    if isinstance(value, dict):
        properties = schema.get('properties', {})
        missing = [k for k in schema.get('required', ()) if k not in value]
        if missing:
            return f'{where} 缺少 {missing}'
        if schema.get('additionalProperties') is False and set(value) - set(properties):
            return f'{where} 含多余字段'
        for key, item in value.items():
            problem = _schema_problem(item, properties.get(key), f'{where}.{key}')
            if problem:
                return problem
    return None


def review_model_for(name, port=11434, timeout=180, *, recover_service=False):
    """Pick the reviewer transport from ``--review-model``."""
    if name.startswith(DeepSeekReviewModel.PREFIX):
        return DeepSeekReviewModel(name, port, timeout)
    return LocalReviewModel(name, port, timeout, recover_service=recover_service)


def bind_reviewer(reviewer, directory, private_markers=()):
    """Bind receipts and privacy markers when the reviewer supports it (test doubles may not)."""
    bind = getattr(reviewer, 'bind', None)
    if bind is not None:
        bind(directory, private_markers)
