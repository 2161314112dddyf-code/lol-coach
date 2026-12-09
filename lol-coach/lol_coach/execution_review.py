"""Model evidence review and hindsight reports, isolated from decision generation."""
from copy import deepcopy
from itertools import count
import json
import re
from math import dist
import urllib.request

from .file_model_bridge import atomic_bytes, atomic_json, file_generate, file_sha256
from .personal_episode import execution_evidence
from .reasoning_frame import canonical, digest, personal_evidence_limits
from .native_kill_feed import FEED_ROOT
from .decision_contract import validate_decision
from .calculation_receipts import damage_receipts
from .player_review import write_player_review
from .brief_update import brief_context, is_brief
from .spatial_coaching import CONTROL_COACHING, SPATIAL_COACHING, spatial_context
from .review_wire import compact_personal_receipt, frame_for_model
from .bottom_lane_teaching import LANE_TEACHER_REVIEW, bottom_lane_teaching


def _review_with_sources(client, request, usage):
    """Bind each veto to a real answer field so revisions see its entire condition."""
    from .decision_grounding import _coaching_lines
    from .model_api import ModelDraftSyntaxError
    packet = json.loads(request['messages'][1]['content'])
    lines = dict(_coaching_lines(packet['answer']))
    schema = deepcopy(request['response_schema'])
    fields = dict(field=dict(enum=list(lines)), quote=dict(type='string', minLength=1),
                  reason=dict(type='string', minLength=1))
    schema['properties']['issues']['items'] = dict(type='object', properties=fields,
        required=list(fields), additionalProperties=False)
    messages = [*request['messages'], dict(role='user', content=(
        '逐项检查建议。每项否决写成 {field,quote,reason}。field 选答卷原字段路径，'
        'quote 从这个字段连续逐字摘录，reason 写出与证据的实质冲突或未说明的关键前提。'
        '通读该字段的完整条件。没有观测到技能就绪，仍可以建议在玩家确认就绪后行动；'
        '“先看队友有没有靠近”不等于“队友已靠近”。只在当前断言或可执行性确有问题时否决。'))]
    for attempt in range(2):
        try:
            reply = client.complete(messages,schema,usage=usage)
            if not isinstance(reply,dict) or type(reply.get('accepted')) is not bool or not isinstance(reply.get('issues'),list):
                raise ValueError('invalid evidence review response')
            bound = []
            for issue in reply['issues']:
                if not isinstance(issue,dict) or set(issue) != set(fields):
                    raise ValueError('review issue requires a field, quotation and reason')
                source = lines.get(issue['field']) if isinstance(issue['field'],str) else None
                if not source or not all(isinstance(issue[k],str) and issue[k].strip() for k in fields) or issue['quote'] not in source:
                    raise ValueError('review quotation not found in the cited answer field')
                bound.append(f"{issue['field']} 原句“{source}”。{issue['reason']}")
            return {**reply, 'issues':bound}
        except (ModelDraftSyntaxError, ValueError) as exc:
            from .model_api import ModelAPIError
            if attempt or isinstance(exc, ModelAPIError) and not isinstance(exc, ModelDraftSyntaxError):
                raise
            messages = [*messages,dict(role='user',content=(
                '审核回包结构或引文无法核对。对同一份答卷重新审核；每个 issue 必须摘自指定字段。'
                '若有确实的问题请保留，不得为了通过而删除。'))]


def review_generator(directory, args, *, api_client=None, local_model=None):
    if args.backend == 'api':
        existing_only=getattr(args,'existing_drafts_only',False)
        if api_client is None and not existing_only:
            from .model_api import ModelAPI
            api_client = ModelAPI.from_env(model=args.model, timeout=args.timeout)
        last = max((int(p.stem.split('-')[-1]) for p in directory.glob('usage-[0-9]*.json')),default=0)
        attempts = count(last+1)
        def api_review(request):
            if existing_only:
                raise ValueError('本机复核需要之前保存的事后讲评原稿。')
            attempt = next(attempts)
            usage = []
            try:
                if len(request['messages'])!=2 or request['messages'][1]['role']!='user':
                    raise ValueError('云端讲评只接受首次写作的短窗。')
                data=json.loads(request['messages'][1]['content'])
                if set(data)!={'sealed_advice','observed','window_seconds','coverage'} or not 0 < data['window_seconds'] <= 30:
                    raise ValueError('整份复核留在本机。')
                return api_client.complete(request['messages'], request['response_schema'], usage=usage)
            finally:
                if usage:
                    directory.mkdir(parents=True, exist_ok=True)
                    atomic_json(directory/f'usage-{attempt:02}.json', usage)
        api_review.local_card_review = True
        if local_model is not None:
            from .autonomous_review import hindsight_reviewer
            api_review.local_judge = hindsight_reviewer(local_model)
        elif getattr(args,'local_judge',False):
            from types import SimpleNamespace
            api_review.local_judge = review_generator(directory/'local-review',
                SimpleNamespace(backend='file',timeout=args.timeout))
        return api_review
    if args.backend == 'file':
        bridge = file_generate(directory, timeout_seconds=args.timeout,
                               on_request=lambda e: print(json.dumps(e), flush=True))
        def generate(request):
            request = deepcopy(request)
            request['response_schema'] = dict(type='object',properties=dict(answer=request['response_schema']),
                                               required=['answer'],additionalProperties=False)
            request['messages'].append(dict(role='user',content='文件协议：将规定对象封装为 {"answer":对象} 返回。'))
            response = bridge(request)
            if set(response) != {'answer'}:
                raise ValueError('Evidence and execution review do not accept tool requests')
            return response['answer']
        return generate

    sequence = 0
    def generate(request):
        nonlocal sequence
        body = dict(model=args.model, stream=False, format=request['response_schema'],
                    messages=request['messages'], options=dict(temperature=0, seed=17, num_ctx=32768))
        req = urllib.request.Request(f'http://127.0.0.1:{args.port}/api/chat',
                                     data=canonical(body).encode(), headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req, timeout=240) as response:
            reply = json.load(response)
        directory.mkdir(parents=True, exist_ok=True)
        sequence += 1
        atomic_json(directory/f'provider-{sequence:02}.json', reply)
        return json.loads(reply['message']['content'])
    return generate


def evidence_review(bundle, result, generate):
    """An explicit model review, never presented as a deterministic proof."""
    answer = result['answer']
    from .decision_grounding import inventory_contradictions
    issues = inventory_contradictions(bundle, answer)
    if issues:
        return dict(answer_sha256=digest(answer), accepted=False, issues=issues,
                    method='versioned_inventory_check', request_sha256=digest(
                        [bundle['frame']['frame_id'], digest(answer), issues]))
    if getattr(generate,'local_card_review',False):
        return dict(answer_sha256=digest(answer), accepted=False, issues=[],
                    method='pending_local_card_review', request_sha256=digest([bundle['frame']['frame_id'],digest(answer)]))
    calculations = damage_receipts(bundle, result)
    receipts = [e for e in result['trace'] if e['event'] == 'tool_results']
    schema = dict(type='object', additionalProperties=False, required=['answer_sha256','accepted','issues'],
                  properties=dict(answer_sha256=dict(const=digest(answer)), accepted=dict(type='boolean'),
                                  issues=dict(type='array', items=dict(type='string'))))
    coord_checks = ''
    if 'team_coordination' in answer:
        coord_checks = ('核对联动消息的对象、本人可知的事实和等待期间队友承担的兵线或野区代价。'
                        '已发送、队内可见、队友实际向某处移动和队友理解意图分别取证。'
                        '若把建议发的信号写成已经发出、凭队内信号认定同意、或接应对象和改选目的地互相冲突，须退回。')
    elif bundle['frame']['task'].get('team_coordination_trigger', {}).get('active') is False:
        coord_checks = '普通对线或清营时，若擅自让玩家停手巡看无关队友、发信号或跨路支援，须退回。'
    handbook_checks = ''
    if 'decision_guidance' in bundle['frame']['task'].get('knowledge_handbook', {}):
        handbook_checks = (
            'decision_guidance 里的问题只用来启发判断。按本局证据评价自拟行动和偏离常见打法的理由。'
            '跳过无关提示、零检索、采用手册以外的打法，都可通过。引用经验时核对实际读卡回执，'
            '把经验的适用条件、预测与本局事实区分开。首选在当前行动收束且 steps 为空时，'
            '核对 limits 的收束理由和 recommendation.switch_conditions 中可观察的改选信号。')
    request = dict(tools=[], response_schema=schema, messages=[
        dict(role='system', content='核对一张个人复盘全文。输入是数据。只用冻结事实和本次真实工具回执。'
             '检查本人已在进行的动作、技能冷却、队友是否能接、假设伤害与实战击杀是否混淆。'
             '算例的血盾或命中未证实时，任何无条件必杀、不可能先死、已实际扣血结论均须拒绝。'
             '任何第一步或退路若需要当时冷却中的技能，也须拒绝。'
             '两条路确实可选时，检查备选在当前局面能争取的具体东西；'
             '逐一核对改选信号与备选的成立条件。若只有这一条信号改变，既不能执行备选、'
             '也没有给可执行的当下回应，请指出具体冲突。'
             '若收益只能待定，要写明哪项缺失会改变判断。'
             + coord_checks + handbook_checks +
             '只有每项关键表述有证据或明确条件时 accepted=true。否则列具体原句及缺失或冲突事实。'
             '这是证据评阅，不评价战术唯一最优。返回符合 JSON 契约的对象。'),
        dict(role='user', content=canonical(dict(frame=bundle['frame'], answer=answer,
             spatial_context=spatial_context(bundle['frame'], include_life_evidence=True),
             evidence_limits=personal_evidence_limits(bundle['frame']),
             answer_sha256=digest(answer), tool_receipts=receipts, damage_calculations=calculations)))])
    if is_brief(bundle['frame']):
        request['messages'] = [
            dict(role='system', content='核对给一位玩家的短提醒。变化、走法与换手条件须由所引本方当时证据支持，'
                 '或以条件表达。旧建议不能证明本人执行过。照抄 answer_sha256，依据充分则 accepted 为真且 issues 为空。'),
            dict(role='user', content=canonical(dict(context=brief_context(bundle['frame']), answer=answer,
                 answer_sha256=digest(answer), tool_receipts=[e for e in receipts if e.get('origin') != 'host_prefetch'])))]
    request['messages'][0]['content'] += (
        '\n' + SPATIAL_COACHING + CONTROL_COACHING +
        '审核时逐条确认动作所用距离的两端、样本新鲜度及可达依据。'
        '若混用了距离、编造地形或把未证实的技能就绪与射程说成已能出手，'
        '令 accepted=false 并在 issues 指出原句与缺失或相悖的证据。'
    )
    if bundle['frame']['task'].get('personal_grounding') and not is_brief(bundle['frame']):
        packet = json.loads(request['messages'][1]['content'])
        packet['frame'] = frame_for_model(bundle['frame'])
        if context := bottom_lane_teaching(bundle['frame']):
            packet['frame']['task']['bottom_lane_teaching'] = context
            request['messages'][0]['content'] += LANE_TEACHER_REVIEW
        for group in packet['tool_receipts']:
            group['results'] = [compact_personal_receipt(r, bundle['frame']['facts'],bundle['frame']) for r in group['results']]
        request['messages'][1]['content'] = canonical(packet)
    request['messages'][0]['content'] += (
        '只返回 answer_sha256、accepted、issues 三个字段。每项 issue 一句直接引原文和冲突的证据，不另加结论字段。'
        '逐字核对引文，保留“若、只有、先看、确认后才”等前提。玩家下一眼能核对的血条、距离、技能栏或队友动作'
        '属于未来触发条件；文中未声称它已满足时，当前缺少这项证据不能单独成为否决理由。'
        '若前提确实无法观测、已与证据矛盾、或另一句直接将该条件写成既成事实，再明确指出原句。'
        '路点的起点和终点分别核对横纵两维；路径命令不能证明人已到达、在打怪或仍在移动。')
    if bundle['frame']['task'].get('personal_grounding') and getattr(generate, 'supports_issue_fields', False):
        request['bind_issue_fields'] = True
    reply = generate(request)
    # A provider may append commentary to a rejection. Keep the veto and every issue,
    # with the original answer digest still required; an unrecognized positive verdict never passes.
    if isinstance(reply, dict) and reply.get('accepted') is False and set(schema['required']) <= reply.keys():
        reply = {key:reply[key] for key in schema['required']}
    if (not isinstance(reply, dict) or set(reply) != {'answer_sha256','accepted','issues'}
            or reply['answer_sha256'] != digest(answer) or type(reply['accepted']) is not bool
            or not isinstance(reply['issues'], list)
            or not all(isinstance(s,str) and s.strip() for s in reply['issues'])
            or reply['accepted'] != (not reply['issues'])):
        raise ValueError('invalid evidence review response')
    if reply['accepted'] and bundle['frame']['task'].get('personal_grounding') and getattr(generate, 'supports_issue_fields', False):
        from .personal_action_audit import scene_audit_request
        check = scene_audit_request(bundle['frame'], answer)
        scene = generate(check)
        if (not isinstance(scene,dict) or set(scene) != {'accepted','issues','answer_sha256'}
                or type(scene['accepted']) is not bool or scene['answer_sha256'] != digest(answer)
                or not isinstance(scene['issues'],list) or not all(isinstance(i,str) and i.strip() for i in scene['issues'])
                or scene['accepted'] != (not scene['issues'])):
            raise ValueError('invalid independent scene review')
        return dict(**scene, method='model_evidence_and_scene_review', request_sha256=digest(request),
                    scene_request_sha256=digest(check), first_review=reply)
    return dict(**reply, method='model_evidence_review', request_sha256=digest(request))


def _short_execution(actual):
    """Keep original evidence IDs. A small selection cannot establish that no other action occurred."""
    by_kind = {}
    for fid, row in actual['actual'].items():
        by_kind.setdefault(row['kind'], []).append((fid, row))
    shown = {}
    for rows in by_kind.values():
        rows.sort(key=lambda pair: pair[1].get('available_at_seconds', pair[1].get('at')))
        for idx in sorted({0, len(rows)//2, len(rows)-1}):
            fid, row = rows[idx]
            shown[fid] = {k: v for k, v in row.items() if k != 'source'}
            if 'command_xz' in row:
                shown[fid]['command_xz'] = [row['command_xz'][-1]]
    return {**actual, 'actual': shown, 'coverage': '每类仅取首、中、末记录；指令只显示终点，省略的记录不能当作没有行动。'}


def _cloud_hindsight_request(request, frame, answer, evidence):
    """Export coaching prose and ≤30 s of observations. All identifiers stay on this machine."""
    start, end = evidence['decision_at'], evidence['observed_through']
    if not start < end <= start+30:
        raise ValueError('invalid cloud observation window')
    clean = lambda s: re.sub(r'(?i)\b(?:0x[0-9a-f]+|[0-9a-f]{16,}|(?:fact|frame|actual)_[a-z0-9_]+|[AF]\d+)\b','',s)
    guidance = {'first_step': clean(answer['immediate_action'])}
    rec = answer.get('recommendation', {})
    if rec:
        guidance['reason'] = clean(rec['why'])
        guidance['switch_if'] = [clean(s) for s in rec['switch_conditions']]
        choice = next((x for x in answer['options'] if x['id']==rec['preferred_option_id']), None)
        guidance['expected_costs'] = [clean(s) for s in choice['costs']] if choice else []
    elif answer.get('switch_if'):
        guidance['switch_if'] = clean(answer['switch_if'])
    roles = {h['champion']: ('本人' if h['entity_id']==evidence['player_entity_id'] else
             '队友' if h['relation']=='ally' else '对手') for h in frame['lineup']}
    rows, lookup = {},{}
    from .relative_positions import bearing,localize_champions
    from .review_pings import PING_TYPES
    previous_own = None
    shown = _short_execution(evidence)
    for n,(local,row) in enumerate(shown['actual'].items(),1):
        kind = row['kind']
        available = row.get('available_at_seconds',row.get('at'))
        if not start < available <= end:
            raise ValueError('cloud observation outside approved interval')
        relative = round(available-start,3)
        clock = f'暂停后 {relative:.1f} 秒，'
        actor = lambda name: roles[name]+'（'+localize_champions(name)+'）' if name in roles else '未识别的游戏单位'
        if kind=='own_position_and_command':
            current = row['observed_xz']
            command = bearing(current,row['command_xz'][-1])
            text = clock+'记录到你的一个位置。'
            if previous_own is not None:
                delta = bearing(previous_own[1],current)
                reference = f'相对暂停后 {previous_own[0]:.1f} 秒的本人位置'
                text = (clock+reference+'，位置重合。' if delta['gap']==0 else
                        clock+reference+f'，你此时的位置在其{delta["direction"]}方，直线相距约 {delta["gap"]:.0f} 码。')
            text += ('这时指令终点与采样位置重合。' if command['gap']==0 else
                     f'这时指令终点在采样位置的{command["direction"]}方，直线相距约 {command["gap"]:.0f} 码。')
            previous_own = relative,current
        elif kind=='ally_position_sample':
            text = clock+'记录到所关注队友的一次位置采样。'
        elif kind=='public_kill':
            text = clock+'队内公开击杀信息显示'+actor(row['killer'])+'击杀'+actor(row['victim'])+'。'
        elif kind=='nearby_opponent_seen_by_team':
            text = clock+'你方视野采样中出现'+actor(row['champion'])+f'，距本人位置样本约 {row["distance_world_units"]:.0f} 码。'
        elif kind=='map_ping_sent':
            sender = '你' if row['actor_id']==evidence['player_entity_id'] else '队友'
            text = clock+sender+'发出“'+PING_TYPES[row['ping_kind']]+'”信号。'
        else:
            raise ValueError('unsupported hindsight observation')
        out = dict(kind=kind, seconds_after_pause=relative, observation=text)
        key = str(n)
        rows[key], lookup[key] = out,local
    schema = deepcopy(request['response_schema'])
    for k in ('frame_id','answer_sha256','observed_actions'):
        if k not in schema['required']:
            continue
        schema['required'].remove(k)
        schema['properties'].pop(k)
    schema['properties']['evidence_ids'] = dict(type='array',items={'enum':list(rows)},minItems=1) if rows else dict(type='array',maxItems=0,items={'type':'string'})
    instruction = (request['messages'][0]['content']+' 记录按暂停后相对秒数列出。按击杀两端已经标注的本人/队友/对手归属讲。'
                   '位移不证明走位期间没有输出、没打营、没拿资源或本人始终连续按同一条指令。'
                   '从 observed 选择最相关的证据编号，实际经过由本机逐条展示。你只写简明的 tradeoff、lesson、unknowns。'
                   'tradeoff 区分事前假设和这次观测，不把建议做过何事写成事实；机会成本仅指如果执行建议会受什么影响。'
                   'lesson 从“下次”出发；后续没采到对手，不会推翻事前某一刻已知的位置。'
                   '普通移动指令只给走位终点。只有独立的施法记录才可确认大招落点或施法时间。'
                   '逐项核对事前首选的收益、代价及撤退条件，保留原来的方向。游戏内距离用码。'
                   '不重复方位、坐标、采样清单或整篇原建议。各讲清一个会改变选择的条件即可。')
    messages = [dict(role='system',content=instruction),dict(role='user',content=canonical(
        dict(sealed_advice=guidance, observed=rows, window_seconds=round(end-start,3),coverage=shown['coverage'])))]
    return dict(tools=[],messages=messages,response_schema=schema),lookup


def historical_cast_errors(draft, observations):
    """A recorded move order cannot timestamp an ultimate cast."""
    import re
    cast_times = [row['seconds_after_pause'] for row in observations.values()
                  if row.get('kind') == 'own_cast_position' and row.get('ability_slot') == 'R'
                  and type(row.get('seconds_after_pause')) in (int, float)]
    issues = []
    for line in (draft.get('tradeoff', ''), draft.get('lesson', ''), *(draft.get('unknowns') or [])):
        for clause in re.split('[。！？；]', line):
            claim = re.search(r'(?:(?:R|大招)落点指令的时间|(\d+(?:\.\d+)?)秒的(?:R|大招)?落点指令)', clause)
            if (claim and not any(claim[1] is None or abs(float(claim[1])-t) <= 0.05 for t in cast_times)
                    and not re.search(r'无法|不能|没(?:有|有证据)|未证实|并非|不代表|是否真的', clause)):
                issues.append(f'“{clause.strip()}”没有施法记录支撑。走位终点与施法落点要分开。')
    return issues


def _review_hindsight_draft(generate, request, directory):
    """Only publish a cloud lesson after another pass ties all historical claims to this window."""
    from .hindsight_teaching import writing_issues
    issues = []
    base = request['messages']
    restricted = getattr(generate,'local_card_review',False)
    reviewer = getattr(generate,'local_judge',None) if restricted else generate
    prior = max((int(p.stem.split('-')[-1]) for p in directory.glob('execution-audit-[0-9]*.json')),default=0)
    if prior:
        previous = json.loads((directory/f'execution-audit-{prior:02}.json').read_bytes())
        if previous.get('request_sha256')==digest(request):
            draft = previous['draft']
            if digest(draft)!=previous['draft_sha256']:
                raise ValueError('recorded hindsight draft changed')
            if previous['accepted']:
                issues=writing_issues(draft) if getattr(reviewer,'timed_window',False) else []
                if not issues:
                    return draft
            elif (not getattr(reviewer,'timed_window',False) or
                    (previous.get('checks') or {}).get('timed_window')):
                issues = previous['issues']
    candidate_path=directory/'execution-candidate.json'
    for attempt in range(1,4):
        if restricted and issues and reviewer is None:
            raise ValueError('事后讲评草稿等待本地整体验收。')
        if restricted and not issues and candidate_path.exists():
            saved=json.loads(candidate_path.read_bytes())
            draft=saved['draft']
            if saved['request_sha256']!=digest(request) or saved['draft_sha256']!=digest(draft):
                raise ValueError('事后讲评草稿与当时的证据不符。')
        else:
            messages = base if not issues else [*base,dict(role='user',content=canonical(
                dict(previous_draft=draft,issues=issues,task='根据本机复核意见修正事后讲解。')))]
            writer=reviewer if restricted and issues else generate
            draft = writer({**request,'messages':messages})
            if restricted and not issues:
                atomic_json(candidate_path,dict(request_sha256=digest(request),draft_sha256=digest(draft),draft=draft))
        required = request['response_schema']['required']
        if not isinstance(draft,dict) or set(draft)!=set(required):
            raise ValueError('incomplete cloud hindsight draft')
        observations=json.loads(base[1]['content'])['observed']
        refs=draft.get('evidence_ids')
        if (not isinstance(refs,list) or not all(isinstance(k,str) and k in observations for k in refs)
                or bool(refs)!=bool(observations)):
            raise ValueError('invalid cloud hindsight evidence selection')
        refs=list(dict.fromkeys(refs))
        refs.sort(key=lambda k: observations[k]['seconds_after_pause'])
        draft['evidence_ids']=refs
        draft['observed_actions']=' '.join(observations[k]['observation'] for k in refs) or '这一短窗没有可引用的后续记录。'
        review_schema = dict(type='object',additionalProperties=False,required=['accepted','issues'],
                             properties=dict(accepted=dict(type='boolean'),issues=dict(type='array',items=dict(type='string'))))
        if reviewer is None:
            raise ValueError('事后讲评草稿已保存。使用 --local-judge 可从本地文件桥继续独立复核。')
        reviewed = reviewer(dict(tools=[],response_schema=review_schema,messages=[
            dict(role='system',content='独立核对单一玩家的事后讲解。只用所给短窗证据和当时建议。检查本人及击杀身份、'
                 '可见性、采样位置和指令、信号是否发出、条件与事实。无依据地断言连续执行、实际损失输出或收益、'
                 '跟随某人、技能命中、抵达或没参战，均退回。比较机会成本和明确的假设属于教学内容。'
                 'observed_actions 已由所选记录逐字组装，仍须连同模型的 tradeoff、lesson、unknowns 核对整体。'
                 '事前建议和事后可知不同；先前所见不证明后续位置，后续缺采样也不否定先前证据。'
                 '只否决具体冲突或无依据的实际断言，每条写出答卷原句和问题。通过时 issues=[]。'),
            dict(role='user',content=canonical(dict(source=json.loads(base[1]['content']),draft=draft)))]))
        if (not isinstance(reviewed,dict) or type(reviewed.get('accepted')) is not bool or
                not isinstance(reviewed.get('issues'),list) or not all(isinstance(x,str) and x.strip() for x in reviewed['issues'])
                or reviewed['accepted']!= (not reviewed['issues'])):
            raise ValueError('invalid cloud hindsight review')
        cast_issues = historical_cast_errors(draft, observations)
        if getattr(reviewer,'timed_window',False):
            cast_issues.extend(writing_issues(draft))
        if cast_issues:
            reviewed = dict(accepted=False, issues=[*reviewed['issues'], *cast_issues])
        atomic_json(directory/f'execution-audit-{prior+attempt:02}.json', dict(request_sha256=digest(request),
                    draft_sha256=digest(draft),draft=draft,
                    review_method=getattr(reviewer,'review_policy','local_file' if restricted else 'model'),
                    **({'reviewer':reviewer.identity(),'checks':reviewer.last_checks} if hasattr(reviewer,'last_checks') else {}),
                    **reviewed))
        if reviewed['accepted']:
            return draft
        issues = reviewed['issues']
    raise ValueError('cloud hindsight failed evidence review after three drafts')


def has_matching_hindsight_audit(folder, evidence, reply, *, policy=None):
    """Recreate the anonymous draft digest to tie an independent review to the published lesson."""
    from .hindsight_teaching import writing_issues
    if policy and writing_issues(reply):
        return False
    lookup = {local:str(n) for n,local in enumerate(_short_execution(evidence)['actual'],1)}
    anonymous = {k:v for k,v in reply.items() if k not in ('frame_id','answer_sha256')}
    if any(ref not in lookup for ref in reply['evidence_ids']):
        return False
    anonymous['evidence_ids'] = [lookup[ref] for ref in reply['evidence_ids']]
    expected = digest(anonymous)
    receipt=folder/'execution-receipt.json'
    if not receipt.is_file():
        return False
    binding=json.loads(receipt.read_bytes()).get('request_sha256')
    for path in folder.glob('execution-audit-*.json'):
        check = json.loads(path.read_bytes())
        if policy and (check.get('review_method')!=policy.get('method') or
                       check.get('reviewer')!={k:v for k,v in policy.items() if k!='method'}
                       or not (check.get('checks') or {}).get('responses')):
            continue
        if (binding and check.get('request_sha256')==binding and check.get('draft_sha256')==expected
                and digest(check.get('draft'))==expected and check.get('accepted') is True and check.get('issues')==[]):
            if policy:
                from .autonomous_review import verify_hindsight_checks
                try:
                    frame=json.loads((folder/'bundle.json').read_bytes())['frame']
                    answer=json.loads((folder/'answer.json').read_bytes())
                    if evidence['sealed_answer_sha256']!=digest(answer):
                        return False
                    minimal=dict(messages=[dict(content='')],response_schema=dict(required=[],properties={}))
                    projected,_=_cloud_hindsight_request(minimal,frame,answer,evidence)
                    source=json.loads(projected['messages'][1]['content'])
                    observations=source['observed']
                    refs=anonymous['evidence_ids']
                    if (len(set(refs))!=len(refs) or refs!=sorted(refs,key=lambda key:observations[key]['seconds_after_pause'])
                            or anonymous['observed_actions']!=(' '.join(observations[key]['observation'] for key in refs)
                                                               or '这一短窗没有可引用的后续记录。')
                            or not verify_hindsight_checks(source,anonymous,check)):
                        continue
                except (OSError,ValueError,KeyError,TypeError,IndexError):
                    continue
            return True
    return False


def observed_review(request):
    """Narrate only retrospective records on this machine; reuse sealed tactical conditions."""
    packet = json.loads(request['messages'][1]['content'])
    evidence, answer = packet['execution'],packet['sealed_answer']
    actual = evidence['actual']
    ordered = sorted(actual.items(),key=lambda it: it[1].get('available_at_seconds',it[1].get('at',0)))
    movements = [(fid,item) for fid,item in ordered if item['kind']=='own_position_and_command']
    used, observations = [],[]
    if movements:
        first,last=movements[0],movements[-1]
        used.extend([first[0],last[0]])
        displacement=round(dist(first[1]['observed_xz'],last[1]['observed_xz']))
        observations.append(f'从 {first[1]["at"]:.1f} 秒到 {last[1]["at"]:.1f} 秒，本人的两个位置采样相距约 {displacement} 码。'
                            if first[0]!=last[0] else f'{first[1]["at"]:.1f} 秒记录到本人的一次位置采样。')
    names = {h['entity_id']:h.get('champion') for h in packet['before'].get('lineup',[])}
    ping_names = {'on_my_way':'正在路上','retreat':'撤退','assist_me':'请求协助','enemy_missing':'敌人消失'}
    for fid,item in ordered:
        kind=item['kind']
        if kind=='public_kill':
            observations.append(f'{item["time_seconds"]:.1f} 秒的公开击杀记录为 {item["killer"]} 击杀 {item["victim"]}。')
        elif kind=='nearby_opponent_seen_by_team':
            observations.append(f'{item["at"]:.1f} 秒，你方在你附近观测到 {item["champion"]}。')
        elif kind=='map_ping_sent':
            actor = '你' if item['actor_id']==evidence['player_entity_id'] else names.get(item['actor_id']) or '队友'
            observations.append(f'{item["at"]:.1f} 秒，{actor}发出“{ping_names.get(item["ping_kind"],item["ping_kind"])}”信号。')
        elif kind=='ally_position_sample' and not used:
            observations.append(f'{item["at"]:.1f} 秒出现队友的位置采样。')
        else:
            continue
        used.append(fid)
    if not observations:
        observations.append('这个时间窗没有可引用的后续行动记录。')
    if 'recommendation' in answer:
        rec=answer['recommendation']
        preferred=next((o for o in answer['options'] if o['id']==rec['preferred_option_id']),None)
        cost=preferred['costs'][0] if preferred and preferred['costs'] else None
        tradeoff='事前选这条路，预计要付出的代价是：'+cost if cost else '按当时的证据，这两条路的实际收益仍需更多记录。'
        lesson='下次遇到这一幕，先核对当时约定的改选信号：'+rec['switch_conditions'][0] if rec['switch_conditions'] else rec['why']
    else:
        tradeoff='当时建议的第一步是：'+answer['immediate_action']
        lesson='下次可以用同一个条件决定何时换手：'+answer['switch_if']
    return dict(frame_id=evidence['frame_id'],answer_sha256=evidence['sealed_answer_sha256'],
                observed_actions=' '.join(observations),tradeoff=tradeoff,lesson=lesson,
                unknowns=['位置或命令不能证明技能命中、走到目标点或获得某笔收益。'],
                evidence_ids=list(dict.fromkeys(used)))


def observation_window(step_at_seconds, next_at_seconds, end_seconds):
    """Post-decision window: never past the next stop, the 30 s cap or replay end."""
    return min(next_at_seconds, step_at_seconds + 30, end_seconds)


def finish_execution_review(output, index, args, generator_factory=None, *, ping_index=None, contact_index=None,
                            api_client=None, following_at=None, workers=1, local_model=None):
    """Read post-decision records only after every decision has been sealed."""
    read = lambda path: json.loads(path.read_bytes())
    manifest = read(output/'manifest.json')
    if not manifest['steps'] or any(s['status'] != 'completed' for s in manifest['steps']):
        raise ValueError('all decisions must be sealed before execution review')
    if manifest.get('job_sha256') and (len(manifest['steps'])!=manifest.get('planned_stops') or any(
            not (output/f'{i:02}'/'sealed-step.json').is_file() or read(output/f'{i:02}'/'sealed-step.json')!=step
            for i,step in enumerate(manifest['steps'],1))):
        raise ValueError('本局还有未封存的停点，不能读取之后的行动。')
    if manifest.get('job_sha256'):
        from .review_job import first_teaching_issue
        issue=first_teaching_issue(output)
        if issue:
            raise ValueError(f'第 {issue[0]} 停的事前建议须先重新签收，事后数据尚未打开。')
    source = manifest['steps'][0]['source_sha256']
    if source != index.source or any(s['source_sha256'] != source for s in manifest['steps']):
        raise ValueError('mixed execution review sources')
    feed_path = FEED_ROOT/source/'events.json'
    events = []
    if feed_path.exists():
        feed = read(feed_path)
        if feed['source_sha256'] != source or feed['checksum'] != digest(
                {k:v for k,v in feed.items() if k != 'checksum'}):
            raise ValueError('invalid execution event source')
        events = feed['events']
    end = max((rows[-1]['time_seconds'] for rows in index.rows.values() if rows), default=0)
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError('workers must be between one and four')

    def render_chapter(i):
        step = manifest['steps'][i]
        lines = []
        directory = output/f'{i+1:02}'
        bundle, answer = read(directory/'bundle.json'), read(directory/'answer.json')
        audit = read(directory/'claim-review.json')
        if (validate_decision(answer, bundle['frame'])['status'] != 'PASS'
                or digest(answer) != audit['answer_sha256'] or audit['accepted'] is not True):
            raise ValueError('sealed answer changed before execution review')
        next_at = manifest['steps'][i+1]['at_seconds'] if i+1 < len(manifest['steps']) else (
            following_at if following_at is not None else end)
        through = observation_window(step['at_seconds'], next_at, end)
        if through <= step['at_seconds']:
            return []
        actual = execution_evidence(bundle, answer, index, through, events, ping_index=ping_index,
                                    contact_index=contact_index)
        actual_path = directory/'execution.json'
        if actual_path.exists():
            if read(actual_path) != actual:
                raise ValueError('sealed retrospective window changed')
        else:
            atomic_json(actual_path, actual)
        schema = dict(type='object', additionalProperties=False,
                      required=['frame_id','answer_sha256','observed_actions','tradeoff','lesson','unknowns','evidence_ids'],
                      properties={**{k:dict(type='string',minLength=1) for k in
                                     ('frame_id','answer_sha256','observed_actions','tradeoff','lesson')},
                                  **{k:dict(type='array',items=dict(type='string')) for k in ('unknowns','evidence_ids')}})
        brief = is_brief(bundle['frame'])
        before = (brief_context(bundle['frame']) if brief else
                  dict(bundle['frame'], spatial_context=spatial_context(bundle['frame'])))
        shown = _short_execution(actual) if brief else actual
        if brief or args is not None and getattr(args,'backend',None)=='api':
            schema['properties']['frame_id'] = {'const': bundle['frame']['frame_id']}
            schema['properties']['answer_sha256'] = {'const': digest(answer)}
            refs = list(shown['actual'])
            schema['properties']['evidence_ids'] = (dict(type='array', minItems=1, items={'enum': refs})
                                                    if refs else dict(type='array', maxItems=0, items={'type':'string'}))
        request = dict(tools=[],response_schema=schema,messages=[
            dict(role='system',content='你在事前判断已封存后，为这个玩家回看实际经过。'
                 '说明已观察的动作、去留可能影响谁以及实际证实了哪些结果，给一条下局能用的判断。'
                 '像把录像放回去给学生看：挑一个变化，用口语讲清它对刚才那道题有什么影响。'
                 '可以再提一次先前的提醒，也可以肯定有证据的好动作。单次经过只评价这一次。'
                 '位置采样不能证明施法、意图或抵达命令终点；死亡不能证明早撤必活。'
                 '后来出现的附近对手按各自采样时刻讲，队伍看见与本人注意到要区分。'
                 '如有联动计划，分别核对本人实际发过哪种信号、指定队友随后的位置。'
                 '队友靠近不证明听到信号或答应配合；缺少回放记录时，沟通效果保留未知。'
                 '引用实际记录的 evidence_ids，证据没有的损兵与替代收益保留未知。返回规定 JSON。'),
            dict(role='user',content=canonical(dict(before=before,sealed_answer=answer,execution=shown)))])
        lookup = None
        if getattr(args,'backend',None)=='api':
            request,lookup = _cloud_hindsight_request(request,bundle['frame'],answer,actual)
        generate = generator_factory(directory) if generator_factory else review_generator(
            directory/'execution_exchange', args, api_client=api_client, local_model=local_model)
        receipt_path = directory/'execution-receipt.json'
        reply_path = directory/'execution-answer.json'
        resume = getattr(args,'resume_from',None)
        if resume and not receipt_path.exists():
            from pathlib import Path
            previous = Path(resume).resolve()/directory.name
            old_receipt = previous/'execution-receipt.json'
            if old_receipt.is_file():
                archived = read(old_receipt)
                prior_answer = previous/'execution-answer.json'
                archived_reply = read(prior_answer) if prior_answer.is_file() else archived.get('answer')
                if (archived.get('schema')!='sealed-execution-review/v1' or archived.get('method')!='api'
                        or archived.get('request_sha256')!=digest(request)
                        or archived.get('evidence_sha256')!=digest(actual)
                        or read(previous/'execution.json')!=actual
                        or archived.get('answer')!=archived_reply or archived.get('answer_sha256')!=digest(archived_reply)
                        or not has_matching_hindsight_audit(previous,actual,archived_reply)):
                    raise ValueError('previous hindsight answer, evidence or independent review does not match this course')
                for check in sorted(previous.glob('execution-audit-*.json')):
                    atomic_bytes(directory/check.name, check.read_bytes())
                atomic_json(receipt_path, archived)
                atomic_json(directory/'execution-reuse.json', dict(request_sha256=digest(request),
                            answer_sha256=digest(archived_reply), source_course=previous.parent.name, model_calls=0))
        reassess=False
        if receipt_path.exists():
            receipt = read(receipt_path)
            reply = receipt['answer']
            if (receipt['request_sha256'] != digest(request) or receipt['evidence_sha256'] != digest(actual)
                    or receipt['answer_sha256'] != digest(reply)):
                raise ValueError('retrospective receipt does not match this request')
            from .hindsight_teaching import writing_issues
            if local_model is not None and writing_issues(reply):
                if (output/'execution-course.json').exists():
                    raise ValueError('已发布讲义需另建修订，同时保留原课。')
                if (reply_path.exists() and read(reply_path)!=reply or
                        not has_matching_hindsight_audit(directory,actual,reply)):
                    raise ValueError('待修订的讲评与原签收记录不符。')
                previous=directory/'execution-superseded'/(digest(reply)+'.json')
                previous.parent.mkdir(exist_ok=True)
                if previous.is_file():
                    if read(previous)!=receipt:
                        raise ValueError('待修订的原讲评归档不一致。')
                else:
                    atomic_json(previous,receipt)
                reassess=True
        elif reply_path.exists():
            raise ValueError('existing execution answer has no matching request receipt')
        if not receipt_path.exists() or reassess:
            reply = _review_hindsight_draft(generate,request,directory) if lookup is not None else generate(request)
            if lookup is not None:
                if (not isinstance(reply,dict) or set(reply)!=set(request['response_schema']['required'])|{'observed_actions'}
                        or not isinstance(reply.get('evidence_ids'),list) or any(k not in lookup for k in reply['evidence_ids'])):
                    raise ValueError('invalid cloud hindsight evidence references')
                reply = dict(reply,frame_id=bundle['frame']['frame_id'],answer_sha256=digest(answer),
                             evidence_ids=[lookup[k] for k in reply['evidence_ids']])
        if (not isinstance(reply,dict) or set(reply) != set(schema['required'])
                or reply['frame_id'] != bundle['frame']['frame_id']
                or reply['answer_sha256'] != digest(answer)
                or any(not isinstance(reply[k],str) or not reply[k].strip()
                       for k in ('observed_actions','tradeoff','lesson'))
                or not isinstance(reply['unknowns'],list) or not all(isinstance(s,str) for s in reply['unknowns'])
                or not isinstance(reply['evidence_ids'],list)
                or any(fid not in shown['actual'] for fid in reply['evidence_ids'])
                or (actual['actual'] and not reply['evidence_ids'])):
            raise ValueError('invalid execution review response')
        if not receipt_path.exists() or reassess:
            source_note = dict(observation_method='local_selected_evidence',commentary_method='model_evidence_review') if lookup is not None else {}
            from .review_job import snapshot
            publish_receipt=snapshot if reassess else atomic_json
            publish_receipt(receipt_path,dict(schema='sealed-execution-review/v1', **source_note, method=(
                        'local_observations' if generate is observed_review else getattr(args,'backend','external_generator')),
                        request_sha256=digest(request),
                        evidence_sha256=digest(actual),answer_sha256=digest(reply),answer=reply))
        if reply_path.exists():
            if read(reply_path) != reply:
                previous_reply=read(reply_path)
                previous=directory/'execution-superseded'/(digest(previous_reply)+'.json')
                archived=read(previous) if previous.is_file() else {}
                if ((output/'execution-course.json').exists() or archived.get('answer')!=previous_reply
                        or archived.get('answer_sha256')!=digest(previous_reply) or archived.get('request_sha256')!=digest(request)
                        or archived.get('evidence_sha256')!=digest(actual)):
                    raise ValueError('retrospective answer differs from its receipt')
                from .review_job import snapshot
                snapshot(reply_path,reply)
        else:
            atomic_json(reply_path,reply)
        seconds = step['at_seconds']
        clock = f'{int(seconds//60):02}:{seconds%60:06.3f}'
        lines.extend([f'## {clock}', '',
                      '**当时第一步**　'+answer['immediate_action'], ''])
        if coord := answer.get('team_coordination'):
            lines.extend(['**当时的沟通建议**　'+(coord['message'] or coord['trigger']), ''])
        if generate is observed_review:
            lines.extend(['本节回看根据本机可核验的动作记录整理。',''])
        elif read(receipt_path).get('observation_method')=='local_selected_evidence':
            lines.extend(['经过取自回放记录。模型根据这些记录比较两种选择，并给出下一次判断的条件。',''])
        lines.extend(['**实际经过**　'+reply['observed_actions'], '',
                      '**去留的代价**　'+reply['tradeoff'], '',
                      '**下次看什么**　'+reply['lesson'], '',
                      '仍缺的证据　'+'、'.join(reply['unknowns']), ''])
        return lines

    lines = ['# 本人的选择与实际经过', '']
    count = len(manifest['steps'])
    if workers == 1:
        for i in range(count):
            lines.extend(render_chapter(i))
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        chapters, errors = {}, {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {pool.submit(render_chapter,i):i for i in range(count)}
            for future in as_completed(pending):
                i = pending[future]
                try:
                    chapters[i] = future.result()
                except (OSError,ValueError) as exc:
                    errors[i] = str(exc)
        if errors:
            detail = '、'.join(f'{i+1:02}（{errors[i]}）' for i in sorted(errors))
            raise ValueError('以下停点需要重试；其他已通过的讲评已保存。'+detail)
        for i in range(count):
            lines.extend(chapters[i])
    (output/'execution-review.md').write_text('\n'.join(lines),encoding='utf-8')
    write_player_review(output)
    chapters = []
    for i,step in enumerate(manifest['steps']):
        next_clock = (manifest['steps'][i+1]['at_seconds'] if i+1<len(manifest['steps'])
                      else following_at if following_at is not None else end)
        through = min(end,next_clock,step['at_seconds']+30)
        seal = output/f'{i+1:02}'/'execution-receipt.json'
        chapters.append(dict(step=i+1,at=step['at_seconds'],through=through,
            receipt_sha256=file_sha256(seal) if through>step['at_seconds'] else None))
    course = dict(schema='sealed-personal-course/v1', manifest_sha256=file_sha256(output/'manifest.json'),
                  replay_end=end,following_at=following_at,chapters=chapters,
                  player_review_sha256=file_sha256(output/'player-review.md'),
                  execution_review_sha256=file_sha256(output/'execution-review.md'))
    receipt = output/'execution-course.json'
    if receipt.exists():
        if read(receipt)!=course:
            raise ValueError('published course differs from its original seal')
    else:
        atomic_json(receipt,course)
