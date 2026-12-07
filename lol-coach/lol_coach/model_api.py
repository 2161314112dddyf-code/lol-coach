"""DeepSeek transport for the review agent's JSON contracts."""
import json
from http.client import HTTPException
import math
import os
import re
import time
import urllib.error
import urllib.request

from .file_model_bridge import MAX_RESPONSE_BYTES
from .reasoning_frame import canonical


ENDPOINT = 'https://api.deepseek.com/chat/completions'
DEFAULT_MODEL = 'deepseek-flash'


class ModelAPIError(ValueError):
    """A diagnostic safe to show in the classroom or store in a run record."""


class ModelDraftSyntaxError(ModelAPIError):
    """Stopped draft rejected as a whole; the runner may regenerate it once."""


def _unwrap_json_fence(text):
    if not text.lstrip().startswith('```'):
        return text
    opening, _, remainder = text.strip().partition('\n')
    body, newline, closing = remainder.rpartition('\n')
    if (newline and opening.rstrip(' \t\r').lower() == '```json' and closing == '```'
            and not re.search(r'(?m)^[ \t]*```', body)):
        return body
    return text


def _draft_shape(content, exc):
    text = content.strip()
    if exc.msg.startswith('Unterminated string') or exc.pos >= len(content.rstrip()):
        return 'incomplete'
    if exc.msg == 'Extra data':
        tail = content[exc.pos:].lstrip()
        if tail.startswith(('{', '[')):
            try:
                json.JSONDecoder().raw_decode(tail)
            except json.JSONDecodeError as tail_error:
                if tail_error.msg.startswith('Unterminated string') or tail_error.pos >= len(tail.rstrip()):
                    return 'incomplete'
            except (ValueError, RecursionError):
                return 'unexpected_wrapper'
            return 'multiple_values'
        return 'trailing_text'
    if text.startswith('{') and text.endswith('}'):
        return 'object_syntax'
    # Confirm that there is a complete object inside stray text. Never use its
    # contents as an answer: it may be an example or one of several tool calls.
    start = text.find('{')
    if start >= 0:
        try:
            json.JSONDecoder().raw_decode(text, start)
        except (ValueError, RecursionError):
            return 'incomplete_or_unknown'
        return 'unexpected_wrapper'
    return 'non_object_text'


def _setting(name):
    value = os.environ.get(name, '').strip()
    if not value and os.name == 'nt':
        # A classroom may have started before the user set their key in another shell.
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
                value = winreg.QueryValueEx(key, name)[0].strip()
        except FileNotFoundError:
            pass
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_LOCAL_FIELDS = {
    'puuid', 'summonername', 'summonerid', 'accountid', 'riotid', 'riotidgamename',
    'riotidtagline', 'gamename', 'tagline', 'displayname', 'playername',
    'matchid', 'replaysha256', 'sourcesha256',
    'apikey', 'authorization', 'accesstoken', 'refreshtoken', 'password',
    'logpath', 'replaypath', 'filepath', 'localpath', 'sourcepath',
}
_LOCAL_PATH = re.compile(r'(?i)(?<![a-z0-9])(?:[a-z]:[\\/]|/(?:home|users|tmp)/|data[\\/]private[\\/])[^\r\n"<>|]*')
_CREDENTIAL = re.compile(r'\bsk-[A-Za-z0-9_-]{12,}')
_EMAIL = re.compile(r'[\w.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', re.ASCII)


def _wire_value(value):
    if isinstance(value, dict):
        return {k: _wire_value(v) for k, v in value.items()
                if k.replace('_', '').casefold() not in _LOCAL_FIELDS}
    if isinstance(value, list):
        return [_wire_value(v) for v in value]
    if isinstance(value, str):
        text = _LOCAL_PATH.sub('[本机文件]', value)
        return _EMAIL.sub('[邮箱]', _CREDENTIAL.sub('[密钥]', text))
    return value


def _wire_messages(messages, schema):
    output = []
    for message in messages:
        role, content = message['role'], message['content']
        if role not in ('system', 'user', 'assistant') or not isinstance(content, str):
            raise ModelAPIError('不支持的模型消息格式。')
        # The agent stores frame, tool and dialogue payloads as serialized JSON.
        if content.lstrip().startswith(('{', '[')):
            try:
                content = canonical(_wire_value(json.loads(content)))
            except json.JSONDecodeError:
                content = _wire_value(content)
        else:
            content = _wire_value(content)
        output.append({'role': role, 'content': content})
    instruction = '只输出满足下列 JSON Schema 的 JSON 对象。字段名、引用编号和类型须保持原样。\n' + canonical(_wire_value(schema))
    if output and output[0]['role'] == 'system':
        output[0]['content'] += '\n' + instruction
    else:
        output.insert(0, {'role':'system', 'content':instruction})
    return output


def _check_export(messages, schema, require_known=False):
    """Catch old full-card audit/retry call sites before serializing an HTTP request."""
    from .scoped_coaching import CORRECT, TEACH, TEXT_SCHEMA, allowed_packet
    system = messages[0]['content'] if messages and messages[0]['role']=='system' else ''
    if system in (CORRECT,TEACH):
        try:
            valid = (len(messages)==2 and messages[1]['role']=='user' and schema==TEXT_SCHEMA
                     and allowed_packet(json.loads(messages[1]['content'],object_pairs_hook=_unique_object),system))
        except (TypeError,ValueError):
            valid=False
        if not valid:
            raise ModelAPIError('逐句请求超出范围，已留在本机。')
        return True
    forbidden={'validation_errors','previous_draft','prior_rejected_draft','current_sections','sealed_answer',
               'current_scene','lesson','only_prose_field','reply_field','masked_draft'}
    if ({'accepted','issues'}<=set(schema.get('required',())) or
        any(word in system for word in ('逐句复盘','逐句课堂','修订给','核对一张个人','核对给一位','第二遍事实核对',
             '独立核对单一','修正原建议','修复 JSON','学生可以先说','修订原','对同一份答卷'))):
        raise ModelAPIError('整张讲义审核与修订留在本机。')
    first=None
    for n,row in enumerate(messages):
        raw=row.get('content','')
        if not raw.startswith('{'):
            continue
        try:
            data=json.loads(raw)
        except ValueError:
            continue
        if n==1:
            first=data
        if (not isinstance(data,dict) or forbidden.intersection(data)
            or row['role']=='assistant' and 'answer' in data
            or 'answer'in data and ('answer_sha256'in data or 'frame'in data)
            or 'draft' in data and 'source' in data
            or 'sealed_advice' in data and set(data)!={'sealed_advice','observed','window_seconds','coverage'}):
            raise ModelAPIError('整张讲义审核与修订留在本机。')
    if require_known:
        initial = isinstance(first,dict) and ('decision_frame' in first or
            {'frame_id','observer_team_id','trigger_fact_ids','facts'}<=first.keys())
        hindsight = (len(messages)==2 and isinstance(first,dict)
                     and set(first)=={'sealed_advice','observed','window_seconds','coverage'}
                     and isinstance(first['sealed_advice'],dict) and 'first_step' in first['sealed_advice']
                     and set(first['sealed_advice'])<={'first_step','reason','switch_if','expected_costs'}
                     and type(first['window_seconds']) in (int,float) and 0<first['window_seconds']<=30)
        demo=system=='用一句中文回答这个虚构练习，并原样返回给出的引用编号。' and len(messages)==2 and (
            messages[1]['content']=='假设你是潘森，队友还在回城。现在能把他算作能马上接你控制的人吗？引用编号 example_recall。')
        if not (initial or hindsight or demo):
            raise ModelAPIError('云端请求未匹配首次决策、短窗讲评或逐句接口。')
    return False


_DRAFT_TOKEN = re.compile(
    r'\s+|"(?:[^"\\]|\\[\s\S])*"|true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|[{}\[\],:，：]'
)
_PUNCTUATION = frozenset('{}[],:，：')


def _draft_tokens(text):
    pos = 0
    while pos < len(text):
        match = _DRAFT_TOKEN.match(text, pos)
        if not match:
            raise ValueError('unrecognized token')
        token = match[0]
        end = match.end()
        if token[0] in '-0123456789tfn' and end < len(text) and (text[end].isalnum() or text[end] == '-'):
            raise ValueError('ambiguous scalar boundary')
        if not token.isspace():
            yield token
        pos = end


def _repair_draft(text, schema):
    """Mask every scalar, including keys, before asking for a punctuation-only edit."""
    if len(text) > 65536 or not text.strip().startswith('{') or not text.strip().endswith('}'):
        return None
    try:
        tokens = list(_draft_tokens(text))
        stack = []
        for token in tokens:
            if token in ('{','['):
                stack.append('}' if token == '{' else ']')
            elif token in ('}',']') and (not stack or stack.pop() != token):
                return None
        if stack:
            return None
        literals, parts = {}, []
        for token in tokens:
            if token not in _PUNCTUATION:
                json.loads(token)
                label = f't{len(literals)}'
                literals[label] = token
                token = json.dumps(label, ensure_ascii=False)
            parts.append(token)
        return ''.join(parts), literals, parts
    except (ValueError, RecursionError):
        return None


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate key')
    return obj


def _restore_draft(corrected, literals, original):
    json.loads(corrected, object_pairs_hook=_unique_object)
    parts, actual = [], []
    for token in _draft_tokens(corrected):
        if token not in _PUNCTUATION:
            label = json.loads(token)
            if not isinstance(label, str) or label not in literals:
                raise ValueError('unknown placeholder')
            actual.append(json.dumps(label, ensure_ascii=False))
            token = literals[label]
        else:
            actual.append(token)
        parts.append(token)
    # Every existing field and literal must stay within its original nesting.
    separators = {':', ',', '：', '，'}
    if [t for t in actual if t not in separators] != [t for t in original if t not in separators]:
        raise ValueError('changed fields, values or containers')
    return json.loads(''.join(parts), object_pairs_hook=_unique_object)


def _local_punctuation(content,schema):
    """Use parser offsets on masked scalars. Accept only an unchanged tree and scalar sequence."""
    snapshot=_repair_draft(content,schema)
    if snapshot is None:
        return None
    masked,literals,original=snapshot
    fixed=masked.replace('，',',').replace('：',':')
    for _ in range(9):
        try:
            return _restore_draft(fixed,literals,original)
        except json.JSONDecodeError as error:
            pos=error.pos
            if error.msg=="Expecting ',' delimiter" and fixed[pos:pos+1] in ('"','{','['):
                fixed=fixed[:pos]+','+fixed[pos:]
            elif error.msg=="Expecting ':' delimiter" and fixed[pos:pos+1] in ('"','{','['):
                fixed=fixed[:pos]+':'+fixed[pos:]
            elif pos>0 and fixed[pos-1]==',' and fixed[pos:pos+1] in (']','}'):
                fixed=fixed[:pos-1]+fixed[pos:]
            elif fixed[pos:pos+2] in (',]',',}'):
                fixed=fixed[:pos]+fixed[pos+1:]
            else:
                return None
        except (ValueError,RecursionError):
            return None
    return None


class ModelAPI:
    def __init__(self, key, model, timeout=90):
        if not key:
            raise ModelAPIError('尚未配置 DEEPSEEK_API_KEY，请在本机设置 DeepSeek 密钥。')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', model):
            raise ModelAPIError('DeepSeek 模型名无效。')
        if not math.isfinite(timeout) or timeout <= 0:
            raise ModelAPIError('模型请求超时必须是正数。')
        self._key = key
        self.model = model
        self.timeout = timeout
        self.reasoning_effort = None
        self.repair_json = False
        self.retry_transient = False
        self.private_source_markers = ()
        self.review_account = True

    @classmethod
    def from_env(cls, *, model=None, timeout=90):
        client=cls(_setting('DEEPSEEK_API_KEY'), model or _setting('DEEPSEEK_MODEL') or DEFAULT_MODEL, timeout)
        client.review_account=True
        return client

    def complete(self, messages, schema, *, usage=None):
        scoped = _check_export(messages, schema, self.review_account)
        content = _unwrap_json_fence(self._content(_wire_messages(messages, schema), usage))
        try:
            result = json.loads(content, object_pairs_hook=_unique_object)
        except json.JSONDecodeError as exc:
            shape = _draft_shape(content, exc)
            if self.review_account and self.repair_json and shape=='object_syntax':
                restored=_local_punctuation(content,schema)
                if isinstance(restored,dict):
                    canonical(restored)
                    return restored
            draft = _repair_draft(content, schema) if self.repair_json and not (scoped or self.review_account) and shape == 'object_syntax' else None
            if draft is None:
                regenerate = self.repair_json and not scoped and shape in ('object_syntax', 'unexpected_wrapper', 'multiple_values', 'trailing_text')
                error = ModelDraftSyntaxError if regenerate else ModelAPIError
                raise error(f'DeepSeek 回答的 JSON 语法无效（类型 {shape}，位置 {exc.pos}，全文 {len(content)} 字符）。') from None
            masked, literals, original = draft
            correction = [
                dict(role='system', content='修复 JSON 对象的标点。每个带编号的字符串都是不可更改的占位符，'
                     '包括字段名、数字和布尔值。照原有顺序保留每个占位符、每个对象和数组，'
                     '只调整错误的冒号和逗号。直接返回修复的对象，不加外层或说明。'),
                dict(role='user', content=canonical(dict(masked_draft=masked))),
            ]
            corrected = _unwrap_json_fence(self._content(correction, usage, repair=True))
            try:
                result = _restore_draft(corrected, literals, original)
            except (ValueError, RecursionError):
                raise ModelAPIError('DeepSeek 的一次 JSON 格式纠正未能保留原答卷。') from None
        except (ValueError, RecursionError):
            error = ModelDraftSyntaxError if self.repair_json else ModelAPIError
            raise error('DeepSeek 回答含有无效或重复的字段。') from None
        if not isinstance(result, dict):
            raise ModelAPIError('DeepSeek 回答必须为 JSON 对象。')
        try:
            canonical(result)
        except (ValueError, RecursionError):
            raise ModelAPIError('DeepSeek 回答含有无效的 JSON 值。') from None
        return result

    def _content(self, messages, usage, *, repair=False, retry_without_thinking=False):
        body = dict(model=self.model, messages=messages, stream=False,
                    response_format={'type':'json_object'}, max_tokens=16384)
        if self.reasoning_effort is not None:
            body['reasoning_effort'] = 'none' if repair or retry_without_thinking else self.reasoning_effort
        raw = canonical(body).encode('utf-8')
        if self._key.encode() in raw:
            raise ModelAPIError('模型输入中包含 API 密钥，请从问题或数据中移除。')
        if any(marker.encode('utf-8') in raw for marker in self.private_source_markers if marker):
            raise ModelAPIError('模型输入仍含本机对局标识，请检查脱敏数据。')
        req = urllib.request.Request(ENDPOINT, data=raw, headers={
            'Authorization':'Bearer ' + self._key, 'Content-Type':'application/json', 'Accept':'application/json'})
        for attempt in range(2 if self.retry_transient else 1):
            try:
                with urllib.request.build_opener(_NoRedirect()).open(req, timeout=self.timeout) as response:
                    data = response.read(MAX_RESPONSE_BYTES + 1)
                break
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()
                hints = {400:'请检查模型名及请求参数。',401:'请检查 DeepSeek 密钥。',402:'请检查 DeepSeek 余额。',
                         403:'请检查账号访问权限。',429:'触发限流，请稍后重试。'}
                if not self.retry_transient or attempt or status not in (429,500,502,503,504):
                    raise ModelAPIError(f'DeepSeek HTTP {status}。'+hints.get(status,'请检查服务状态。')) from None
                failure = f'HTTP {status}'
            except (OSError,HTTPException) as exc:
                failure = type(exc).__name__
                if not self.retry_transient or attempt:
                    raise ModelAPIError(f'DeepSeek 连接未完成（{failure}）。') from None
            if usage is not None:
                usage.append(dict(provider='deepseek', purpose='transient_transport_retry', reason=failure))
            time.sleep(2)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ModelAPIError('DeepSeek 返回超过允许大小。')
        try:
            packet = json.loads(data)
            choice = packet['choices'][0]
            if usage is not None:
                counts = packet.get('usage') or {}
                receipt = {k:v for k,v in counts.items() if k in (
                    'prompt_tokens','completion_tokens','total_tokens','prompt_cache_hit_tokens',
                    'prompt_cache_miss_tokens') and type(v) is int and v >= 0}
                reasoning = (counts.get('completion_tokens_details') or {}).get('reasoning_tokens')
                if type(reasoning) is int and reasoning >= 0:
                    receipt['reasoning_tokens'] = reasoning
                if repair:
                    receipt['purpose'] = 'json_syntax_repair'
                elif retry_without_thinking:
                    receipt['purpose'] = 'truncated_reasoning_retry'
                usage.append(dict(provider='deepseek',model=packet.get('model') or self.model,**receipt))
            if choice.get('finish_reason') != 'stop':
                reason = choice.get('finish_reason')
                if reason == 'length' and self.reasoning_effort == 'low' and not repair and not retry_without_thinking:
                    return self._content(messages, usage, retry_without_thinking=True)
                known = reason if reason in ('length','content_filter','insufficient_system_resource') else 'unknown'
                raise ModelAPIError(f'DeepSeek 未返回完整回答（finish_reason={known}）。')
            content = choice['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise ModelAPIError('DeepSeek 返回空的 JSON 文本。')
            return content
        except ModelAPIError:
            raise
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise ModelAPIError('DeepSeek 回包缺少有效的 JSON 回答。') from None
