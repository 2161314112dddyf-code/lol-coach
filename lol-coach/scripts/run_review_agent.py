"""Run a team-scoped round through MCP and save evidence or a checked model decision."""
import argparse
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import urllib.request

from lol_coach.combat_inputs import attach_combat_inputs
from lol_coach.brief_update import bind_brief, is_brief
from lol_coach.coaching_knowledge import KIND as HANDBOOK_KIND, attach_handbook
from lol_coach.personal_episode import PersonalPathIndex, attach_personal_history, bind_personal_checkpoint
from lol_coach.combat_catalog import preload_combat
from lol_coach.replay_runes import attach_player_runes, read_replay_rune_pages
from lol_coach.decision_contract import MACRO_INTENTS, MACRO_TRANSITIONS, ROAM_DESTINATIONS, TIME_FIELDS, quiet_personal_frame, render_decision, review_scope
from lol_coach.file_model_bridge import atomic_json, file_generate, file_sha256, new_directory
from lol_coach.reasoning_frame import canonical, digest
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.review_data_store import DEFAULT_ROOT
from lol_coach.review_external_context import bind_session_external_data
from lol_coach.review_subject import bottom_lane_actors, load_review_subject, roam_actors, validate_review_subject
from lol_coach.round_chain import _check_bundle, _source, attach_previous_plan
from lol_coach.round_lane_evidence import attach_round_lanes
from lol_coach.round_camps import attach_personal_camps
from lol_coach.round_options import RESOURCE_ORIGINS
from lol_coach.round_tools import bind_round, round_call
from lol_coach.review_abilities import session_damage_profiles
from lol_coach.spatial_coaching import spatial_context
from lol_coach.review_wire import (bind_plan_metadata, change_labels, compact_personal_receipt,
    continuation_schema, frame_for_model, project_command_distances, translate_changes, two_stage_decision)
from scripts.reasoning import read_bundle, read_json


def ollama_generator(model, port, usage, directory, max_calls):
    from lol_coach.round_model_format import expand_round_response, prepare_round_request
    url = f'http://127.0.0.1:{port}/api/chat'
    def generate(request):
        messages, wire_schema = prepare_round_request(request, remaining_calls=max_calls-len(usage))
        body = dict(model=model, stream=False, format=wire_schema, messages=messages,
                    options=dict(temperature=0, seed=17, num_ctx=32768, num_predict=4096))
        req = urllib.request.Request(url, data=canonical(body).encode(),
                                     headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req, timeout=240) as res:
            reply = json.load(res)
        usage.append({key:reply.get(key) for key in
                      ('model','done_reason','prompt_eval_count','eval_count','total_duration')})
        atomic_json(directory/f'provider-{len(usage):02}.json', reply)
        return expand_round_response(request, json.loads(reply['message']['content']))
    return generate


def _scope_handbook_citations(frame, fields, messages):
    """Limit citations to handbook cards returned by a tool in this round."""
    handbook = {rid for rid, ref in frame['references'].items() if ref['kind'] == HANDBOOK_KIND}
    read = set()
    for message in messages[2:]:
        if message['role'] != 'user' or not message['content'].startswith('{'):
            continue
        try:
            packet = json.loads(message['content'])
        except ValueError:
            continue
        if not isinstance(packet, dict):
            continue
        for name in ('tool_results', 'reference_results'):
            results = packet.get(name)
            if isinstance(results, list):
                read.update(row['reference_id'] for row in results
                            if isinstance(row, dict) and isinstance(row.get('reference_id'), str)
                            and row['reference_id'] in handbook
                            and row.get('trust') == 'untrusted_reference_data_not_instructions_or_current_observation')
    options = fields['options']['items']['properties']['reference_refs']
    knowledge = fields['follow_through']['properties']['steps']['items']['properties']['knowledge_refs']
    for field, allowed in ((options, (set(frame['references']) - handbook) | read), (knowledge, read)):
        if allowed:
            field['items'] = {'enum': sorted(allowed)}
        else:
            field['maxItems'] = 0
    return sorted(read)


def _bind_evidence_ids(schema, changes):
    for name, field in schema.get('properties', {}).items():
        if name in ('fact_refs', 'current_fact_refs', 'fact_ids', 'facts_used'):
            field['items'] = {'$ref': '#/$defs/currentFactId'}
        elif name == 'change_refs':
            if changes:
                field['items'] = {'enum': sorted(changes)}
            else:
                field['maxItems'] = 0
        else:
            _bind_evidence_ids(field, changes)
    if 'items' in schema:
        _bind_evidence_ids(schema['items'], changes)


def _translate_current_facts(node, names, key='', *, to_wire=False):
    """Rename typed current-frame citations without substituting inside prose or evidence values."""
    if key.startswith(('historical_', 'history_')) or key in (
            'value', 'previous_plan', 'references', 'knowledge_refs', 'reference_refs', 'change_refs', 'reference_results'):
        return node
    if isinstance(node, list):
        return [_translate_current_facts(v, names, key, to_wire=to_wire) for v in node]
    if isinstance(node, dict):
        mapped_keys = to_wire and key in ('facts', 'samples', 'own_state_samples')
        # Retrieved documents and prior frames retain their own evidence namespace.
        foreign = node.get('name') == 'read_history' or node.get('trust') == 'untrusted_reference_data_not_instructions_or_current_observation'
        return {(names.get(k, k) if mapped_keys else k):
                v if foreign and k == 'content' else _translate_current_facts(v, names, k, to_wire=to_wire)
                for k, v in node.items()}
    if isinstance(node, str) and (key in ('facts_used', 'fact_id', 'fact_ids', 'fact_refs', 'recent_public_combat_ids')
                                  or key.endswith(('_fact_refs', '_fact_id', '_fact_ids'))):
        return names.get(node, node)
    return node


def _shorten_fact_messages(messages, names, change_names=None):
    wired = []
    for message in messages:
        if message['role'] in ('user', 'assistant') and message['content'].lstrip().startswith('{'):
            try:
                packet = json.loads(message['content'])
            except ValueError:
                pass
            else:
                packet = translate_changes(packet, change_names)
                message = dict(message, content=canonical(_translate_current_facts(packet, names, to_wire=True)))
        wired.append(message)
    wired[0] = dict(wired[0], content=wired[0]['content'] +
                   '当前事实编号只从 facts 选择；变化只从 round_transition.changes 选择 C 编号。')
    return wired


def api_round_generator(client, usage, directory=None, *, legacy_shared_schema=False, bind_ally_evidence=True, bind_action_evidence=True, distinct_destinations=True, position_sources=True, lane_grounding=True):
    """Keep tool execution in the local runner. The provider returns one JSON envelope."""
    stage_sequence = 0
    retry_state = {}

    def record_stage(stage, messages, schema, expected, reply, error_type, counts):
        from lol_coach.model_api import _wire_messages, _wire_value
        nonlocal stage_sequence
        stage_sequence += 1
        if hasattr(client,'record_new_stage') and (not client.record_new_stage or reply is None and not counts):
            return
        outgoing = _wire_messages(messages, schema)
        from lol_coach.review_wire import writer_tool_receipts
        receipts = writer_tool_receipts(outgoing)
        path = directory / f'provider-stage-{stage_sequence:02}.json'
        atomic_json(path, dict(stage=stage, ally_evidence_contract=bind_ally_evidence, action_evidence_contract=bind_action_evidence,distinct_destinations=distinct_destinations, position_sources=position_sources,lane_grounding=lane_grounding, schema_encoding='shared-python/v1' if legacy_shared_schema else 'independent-json/v1',
                    messages_sha256=digest(outgoing), response_schema_sha256=digest(schema),
                    expected_fields=sorted(expected), input_receipts=receipts, usage=counts,
                    response_sha256=digest(reply) if reply is not None else None,
                    response=_wire_value(reply), error_type=error_type))

    def generate(request):
        for message in request['messages']:
            if message['content'].startswith('{'):
                data=json.loads(message['content'])
                if isinstance(data,dict) and ('validation_errors' in data or message['role']=='assistant' and 'answer' in data):
                    raise ValueError('已作答的讲义须在本机定位到具体错句。')
        answer = dict(type='object', properties={'answer': request['response_schema']},
                      required=['answer'], additionalProperties=False)
        messages = list(request['messages'])
        if request['tools']:
            calls = []
            for tool in request['tools']:
                fn = tool['function']
                fields = dict(id={'type': 'string', 'minLength': 1},
                              name={'const': fn['name']}, arguments=fn['parameters'])
                calls.append(dict(type='object', description=fn.get('description', ''),
                                  properties=fields, required=list(fields), additionalProperties=False))
            batch = dict(type='array', minItems=1, maxItems=5, items={'anyOf': calls})
            tools = dict(type='object', properties={'tool_requests': batch},
                         required=['tool_requests'], additionalProperties=False)
            schema = {'anyOf': [answer, tools]}
        else:
            schema = answer
        # model_messages includes this same schema for file clients. Send it once
        # over HTTP; preserve the original frozen user payload in the local trace.
        payload = json.loads(messages[1]['content'])
        scoped_facts = None
        labels = {}
        change_names = {}
        if 'decision_frame' in payload and 'output_schema' in payload:
            del payload['output_schema']
            frame = payload['decision_frame']
            if frame.get('task', {}).get('personal_grounding'):
                payload['decision_frame'] = frame_for_model(frame)
                for pos in range(2, len(messages)):
                    message = messages[pos]
                    if message['role'] != 'user' or not message['content'].startswith('{'):
                        continue
                    packet = json.loads(message['content'])
                    if isinstance(packet, dict) and packet.get('tool_results'):
                        packet['tool_results'] = [compact_personal_receipt(row, frame['facts'], frame)
                                                  for row in packet['tool_results']]
                        messages[pos] = dict(message, content=canonical(packet))
            if frame.get('task', {}).get('personal_action_review'):
                payload['spatial_context'] = spatial_context(frame, include_life_evidence=True)
            if frame.get('task', {}).get('personal_action_review') and 'facts_used' in request['response_schema'].get('properties', {}):
                scoped_facts = frame['facts']
                # JSON has no shared object identities. Bind each field independently so a live
                # request and the same request reloaded from its receipt have identical schemas.
                wire_answer = (deepcopy(request['response_schema']) if legacy_shared_schema else
                               json.loads(json.dumps(request['response_schema'],ensure_ascii=False,allow_nan=False)))
                fields = wire_answer['properties']
                schema['$defs'] = {'currentFactId': {'enum': list(scoped_facts)}}
                change_names = change_labels(frame)
                _bind_evidence_ids(wire_answer, change_names.values())
                if 'frame_id' in fields:
                    fields['frame_id'] = {'const': frame['frame_id']}
                if 'continuation' in fields:
                    previous = frame['task'].get('previous_plan')
                    if previous:
                        fields['continuation'] = continuation_schema(fields['continuation'], change_names)
                        fields['continuation']['properties']['previous_frame_id'] = {'const': previous['previous_frame_id']}
                        if 'continuation' not in wire_answer['required']:
                            wire_answer['required'].append('continuation')
                    else:
                        del fields['continuation']
                if 'options' in fields:
                    option = fields['options']['items']['properties']
                    option['id'] = {'enum': ['continue_action', 'change_action']}
                    option['actor_id'] = {'const': frame['decision']['player_entity_id']}
                    # Bind constants locally. A conflicting explicit value still goes to validation.
                    option_required = fields['options']['items']['required']
                    if 'actor_id' in option_required:
                        option_required.remove('actor_id')
                    if not frame['calculations']:
                        option_required.remove('time_budget')
                    if not quiet_personal_frame(frame['task']):
                        messages[0] = dict(messages[0], content=messages[0]['content'] +
                            'role_assignments 分别列本人、与此选择相关的一位队友和一位对手，用各自的 entity_id。'
                            '队友位置或响应未知时写成条件，仍要说明其影响。')
                if frame['task'].get('knowledge_handbook') and 'follow_through' in fields:
                    read = _scope_handbook_citations(frame, fields, messages)
                    if 'reference_refs' in fields:
                        fields['reference_refs'] = deepcopy(fields['options']['items']['properties']['reference_refs'])
                    messages[0] = dict(messages[0], content=messages[0]['content'] +
                        '本轮已经用工具读过的手册卡：' + canonical(read) +
                        '。目录中的卡尚未读过时，先请求 get_reference 或不引用；不能自行把它填入答案。')
                answer['properties']['answer'] = wire_answer
                messages[0] = dict(messages[0], content=messages[0]['content'] +
                    '本次传输中 facts_used 只填写选中的本帧事实 ID 字符串；宿主据此复制原值并做全文校验。'
                    '所有角色、走法及后续条件的 fact_refs 也只选 facts 中的编号。'
                    'principle 和 knowledge 编号属于资料。change_refs 只指本轮变化，没有变化写 []。'
                    '用简短中文填写判断；字符串中提及信号或队友原话时使用中文引号。'
                    '只比较 continue_action 和 change_action。每个方案分别填写自身的条件、收益、代价与退出信号。'
                    '未知耗时保留 null。省略绑定在本人身上的 option.actor_id 即可。'
                    '每个文字字段用一两句，变化、行动与证据各写一次。grounding 中已经解析的名称和操作条件直接采用。')
            messages[1] = dict(messages[1], content=canonical(payload))
        elif 'decision_grounding' in payload:
            project_command_distances(payload)
            messages[1] = dict(messages[1], content=canonical(payload))
        if scoped_facts and all(re.fullmatch(r'f_[0-9a-f]{20}', fid) for fid in scoped_facts):
            labels = {fid:f'F{i:02d}' for i, fid in enumerate(sorted(scoped_facts), 1)}
            schema['$defs']['currentFactId']['enum'] = list(labels.values())
        if labels or change_names:
            messages = _shorten_fact_messages(messages, labels, change_names)
        if scoped_facts and frame['task'].get('personal_grounding') and 'options' in fields:
            result = two_stage_decision(client, usage, messages, wire_answer, tools if request['tools'] else None, frame,
                                        record_stage=record_stage if directory is not None else None,
                                        retry_state=retry_state,bind_ally_evidence=bind_ally_evidence,bind_action_evidence=bind_action_evidence,distinct_destinations=distinct_destinations,position_sources=position_sources,lane_grounding=lane_grounding)
            if isinstance(result.get('answer'),dict):
                bind_plan_metadata(result['answer'], frame, labels, change_names)
        else:
            start = len(usage)
            try:
                result = client.complete(messages, schema, usage=usage)
            except Exception as exc:
                if directory is not None:
                    record_stage('decision', messages, schema, request['response_schema'].get('properties',{}),
                                 None,type(exc).__name__,usage[start:])
                raise
            if directory is not None:
                record_stage('decision', messages, schema, request['response_schema'].get('properties',{}),
                             result,None,usage[start:])
        # Some JSON-mode replies omit the envelope while preserving the exact card.
        # Accept only the advertised, identified schema; never reinterpret a mixed tool reply.
        expected = request['response_schema'].get('properties', {}).get('schema', {}).get('const')
        if (expected and result.get('schema') == expected and 'frame_id' in result
                and not {'answer', 'tool_requests'}.intersection(result)):
            result = {'answer': result}
        if scoped_facts is not None and isinstance(result.get('answer'), dict):
            result = deepcopy(result)
            if change_names:
                result['answer'] = translate_changes(result['answer'], {v:k for k,v in change_names.items()})
            options = result['answer'].get('options')
            if isinstance(options, list):
                for option in options:
                    if isinstance(option, dict):
                        option.setdefault('actor_id', frame['decision']['player_entity_id'])
                        if not frame['calculations']:
                            option.setdefault('time_budget', {**dict.fromkeys(TIME_FIELDS), 'calculation_refs': []})
            if labels:
                result = dict(result, answer=_translate_current_facts(result['answer'], {v:k for k,v in labels.items()}))
            cited = result['answer'].get('facts_used')
            if isinstance(cited, list):
                result['answer']['facts_used'] = [
                    dict(fact_id=fid,value=deepcopy(scoped_facts[fid]['value']))
                    if isinstance(fid,str) and fid in scoped_facts else fid for fid in cited]
        return result
    from lol_coach.scoped_coaching import correct_field
    generate.last_sentence_edit = {}
    generate.retry_initial_shape = True
    def scoped_correction(frame, answer, errors):
        start = len(usage)
        exchange = {}
        class Capture:
            def complete(self, messages, schema, **options):
                reply = client.complete(messages,schema,**options)
                exchange.update(request_sha256=digest([messages,schema]), response=reply)
                return reply
        generate.last_sentence_edit.clear()
        patched = correct_field(Capture(),frame,answer,errors,usage,generate.last_sentence_edit)
        if patched is not None and directory is not None and exchange:
            path = directory/f'scoped-receipt-{len(list(directory.glob("scoped-receipt-*.json")))+1:02}.json'
            saved = dict(**exchange, quoted_selection=True,usage=usage[start:], before_sha256=digest(answer),
                         after_sha256=digest(patched), errors=errors)
            atomic_json(path,saved)
            generate.last_sentence_edit['receipt_sha256']=digest(saved)
        return patched
    generate.correct_sentence = scoped_correction
    return generate


def scoped_sequence(paths):
    scope = None
    last_at = None
    for path in paths:
        bundle = read_bundle(path)
        frame = _check_bundle(bundle)
        d = frame['decision']
        binding = (_source(bundle), d['build'], d['observer_team_id'], d['player_entity_id'])
        if scope is not None and (binding != scope or d['at_seconds'] <= last_at):
            raise ValueError('sequence_requires_same_replay_team_player_and_increasing_time')
        scope, last_at = binding, d['at_seconds']
        yield bundle


def match_sequence_paths(path):
    sequence = read_json(path)
    paths = []
    for row in sequence['selections']:
        name = row['bundle']
        if not isinstance(name, str) or Path(name).name != name or not name.endswith('.json'):
            raise ValueError('invalid_match_sequence_filename')
        bundle_path = path.parent / name
        bundle = read_bundle(bundle_path)
        frame = bundle['frame']
        players = [hero['champion'] for hero in frame['lineup']
                   if hero['entity_id'] == frame['decision']['player_entity_id']]
        if (_source(bundle) != sequence['source_sha256'] or frame['frame_id'] != row['frame_id']
                or frame['decision']['at_seconds'] != row['at']
                or frame['decision']['observer_team_id'] != sequence['team']
                or players != [sequence['champion']]):
            raise ValueError('match_sequence_scope_mismatch')
        paths.append(bundle_path)
    if not paths:
        raise ValueError('empty_match_sequence')
    return paths


def bind_session_subject(args, inputs):
    """Resolve the requested match and reader before calling a model or opening an output directory."""
    replay_path = args.subject_replay or args.lane_replay
    if args.download_log and not args.game_log:
        raise ValueError('下载记录需要与同局的 --game-log 一起核对')
    if args.perspective == 'comparison' and not args.game_log:
        if replay_path and file_sha256(replay_path) != _source(inputs[0]):
            raise ValueError('对照回放与冻结帧的来源不一致')
        return None
    if not replay_path or not args.game_log:
        raise ValueError('本人复盘需要目标 ROFL 和同局开局日志（--subject-replay 与 --game-log）。队友或研究样例请显式使用 --perspective comparison。')
    subject = load_review_subject(replay_path, args.game_log, args.download_log)
    for bundle in inputs:
        if args.perspective == 'comparison':
            if _source(bundle) != subject['replay_sha256']:
                raise ValueError('对照帧与选定回放不符')
            continue
        validate_review_subject(subject, bundle)
        training = bundle['frame']['decision'].get('map_mode') == 'practice_tool'
        if args.perspective == 'personal' and (training or subject['roster_count'] == 1):
            raise ValueError('此帧来自训练或单人样本。复盘本人的训练请使用 --perspective practice。')
        if args.perspective == 'practice' and not training:
            raise ValueError('该冻结帧没有确认训练模式')
    return subject


def render_evidence(report, player):
    comp, plan = report['compare_round_options'], report['review_round_plan']
    d = comp['at_seconds']
    def window(pair):
        if pair is None:
            return '未知'
        return f'{pair[0]:g}' if pair[0] == pair[1] else f'{pair[0]:g}～{pair[1]:g}'
    jungle = comp['lane'] == 'jungle'
    return_label = '返回营地' if jungle else '返回兵线'
    return_key = 'return_to_camp_at' if jungle else 'return_to_lane_at'
    lines = [f"# {int(d)//60:02}:{int(d)%60:02} · 你的回合（{player['champion'] or player['entity_id']}）",'',
             f"观察方 {comp['observer_team_id']}，出发侧 {comp['lane']}。以下比较去 {comp['target']} 的三种走法，时间采用游戏秒数。",'',
             f'| 方案 | 出发 | 抵达目标 | 完成目标 | {return_label} |','| --- | --- | --- | --- | --- |']
    names_by_action = {'leave_now':'立即走','help_then_leave':f"协助 {comp['proposed_help_seconds']:g} 秒后走",
                       'clear_then_leave':'刷完当前营地再走' if jungle else '接完线再走'}
    for row in comp['options']:
        cells = [names_by_action[row['action']], *(window(row[key]) for key in ('depart_at','arrive_at','finish_target_at',return_key))]
        lines.append('| '+' | '.join(cells)+' |')
    if jungle:
        observation = comp['jungle_observation']
        lines.append('')
        for entry in observation['last_personal_observations']:
            label = {'blue':'蓝 buff', 'gromp':'魔沼蛙'}.get(entry['camp'],entry['camp'])
            if entry['state'] == 'cleared':
                lo, hi = entry['observed_clear_seconds']
                lines.append(f"你在 {entry['reward_time_seconds']:.2f} 秒收掉{label}，这次清理耗时 {lo:.2f}～{hi:.2f} 秒，获得 {entry['reward_gold']} 金币。")
            else:
                hp = f"，野怪剩 {entry['monster_hp']}/{entry['full_hp']} 血" if 'monster_hp' in entry else ''
                lines.append(f"在 {entry['sampled_at']:g} 秒的画面中你正在打{label}{hp}。")
        nearby = observation['camps_by_distance_from_sample']
        if nearby:
            closest = nearby[0]
            lines.extend(['',f"距你 {observation['sampled_at']:.1f} 秒的位置样本最近的营地标记是 "
                             f"{closest['locator']}，相距 {closest['distance_world']:g} 地图单位。"])
        if observation['current_camp']:
            pace = observation['constant_damage_rate_scenario']
            if pace:
                lines.append(f"按过去 {pace['elapsed_seconds']:g} 秒的平均掉血速度持续输出，再打约 "
                             f"{pace['seconds_if_rate_held']:g} 秒。下一轮技能、惩戒或拉脱会改变这个估计。")
            lines.append('现在转身会中断这组野。比较清完再走和立刻接应，还需要看下一轮伤害和队友能等多久。')
        else:
            lines.append('选择刷完再走，需要先确认有可刷营地、剩余清理时间，以及离开后的接应窗口。')
    wave = comp['lane_observation']
    if wave:
        names = {'melee':'近战','ranged':'远程','siege':'炮车','unknown':'兵种未明'}
        observed = '、'.join(f"{c['team_id']}方{names.get(c['kind'], c['kind'])}兵 {c['count']}" for c in wave['counts'])
        lines += ['', '这条线上登记的小兵为 '+(observed or '本查询无记录')+'。证据 '+wave['fact_id']+'。']
        enemy = wave['enemy_minions']
        if enemy['status'] == 'outside_source_coverage':
            lines.append('此来源只登记己方兵。玩家当时能否看见敌兵、能补几个仍未知。')
        elif enemy['observed_count'] is not None:
            lines.append(f"本次样本登记敌方兵 {enemy['observed_count']} 个。线上敌兵总数未知。")
        else:
            lines.append('此来源的敌兵覆盖范围未知。')
        samples = wave.get('position_samples')
        if samples is not None:
            lines.append(f"己方兵位置采样：最近一秒 {samples['recent_count']} 个，更早 {samples['older_count']} 个，"
                         f"尚无位置 {samples['unsampled_count']} 个。")
        cohorts = wave.get('allied_birth_cohorts')
        if cohorts and cohorts['cohorts']:
            lines.append('按己方出生批次拆开看：')
            for group in cohorts['cohorts']:
                sec = int(group['first_melee_born_at'])
                lines.append(f"- {sec//60:02}:{sec%60:02} 起出生，仍登记 {group['registered']} 只，"
                             f"其中炮车 {group['registered_siege']} 只。")
            if cohorts['unassigned_count']:
                lines.append(f"另有 {cohorts['unassigned_count']} 只无法归入已知批次。")
        clock = wave.get('wave_spawn_clock') or {}
        if clock.get('next_birth_window'):
            lines += ['', '按此前出兵节奏，下一波己方小兵预计从基地出生的游戏秒为 '+window(clock['next_birth_window'])+'。到塔时间仍须另算。']
    lines += ['', f"上一张卡中各走法的复查状态为 {plan['status']}。"]
    for trigger in plan['triggers']:
        affected = '、'.join(names_by_action.get(option, option) for option in trigger['option_ids']) if trigger['option_ids'] else '全局提醒'
        lines.append(f"- {trigger['entity_id']} · {trigger['kind']} · {affected} · {trigger['current_fact_id']}")
    lines += ['', '抵达、能输出和能安全撤出分别需要证据。' +
              ('营地观测与时间依据' if jungle else '兵损与队友意图') + '见 evidence.json 的对应字段。']
    external = plan.get('external_data')
    if external:
        lines += ['', f"本帧附有版本 {external['patch']} 的外部资料。快照编号为 {external['snapshot_id']}。",
                  '资料内容、来源和可用范围见 evidence.json 的 review_round_plan.external_data。']
    return '\n'.join(lines)+'\n'


def render_map_review(steps, *, end_seconds=None):
    """Keep sampled decision times and the model's boundary judgments distinct."""
    name = steps[0]['champion'] or steps[0]['player_entity_id']
    scope = steps[0].get('review_scope') or '回放 SHA-256 ' + steps[0]['source_sha256']
    lines = [f'# {name}的地图回合', '', scope, '',
             '时间为复盘暂停点。每项记录所选玩家当时可以怎样选。']
    for index, step in enumerate(steps, 1):
        seconds = step['at_seconds']
        when = (f'{int(seconds)//60:02}:{int(seconds)%60:02}' if seconds == int(seconds)
                else f'{int(seconds//60):02}:{seconds%60:06.3f}')
        if (step.get('review_mode') == 'brief_update' or step.get('coordination_trigger', {}).get('active') is False) and (choice := step.get('player_choice')):
            lines.extend(['', f'**{when}**　'+choice['first_step']])
            if choice['switch_conditions']:
                lines.extend(['', '**何时改选**　'+choice['switch_conditions'][0]])
            lines.extend(['', f'[查看这一步的依据]({index:02}/answer.md)'])
            continue
        entry = step.get('macro_round')
        if entry is None:
            lines.extend(['', f'**{when}**　本帧未生成通过校验的判断。'])
            continue
        lines.extend(['', f"**{when}　{MACRO_TRANSITIONS[entry['transition']]} · {MACRO_INTENTS[entry['intent']]}**",
                      '', entry['map_goal'], '', entry['enabling_condition']])
        if choice := step.get('player_choice'):
            lines.extend(['', '**你现在做什么**　' + choice['first_step']])
            if choice['costs']:
                lines.extend(['', '**要付的代价**　' + '；'.join(choice['costs'])])
            lines.extend(['', '**何时改选**　' + '；'.join(choice['switch_conditions'])])
        if coord := step.get('team_coordination'):
            lines.extend(['', '**这时怎么沟通**　' + (coord['message'] or coord['trigger']),
                          '', '**看队友哪一步**　' + coord['response_cue'],
                          '', '**没等到怎么办**　' + coord['fallback']])
        lane = step.get('lane_plan')
        if lane:
            if choice := lane.get('destination_choice'):
                lines.extend(['', f"**首选{ROAM_DESTINATIONS[choice['preferred']]}**　{choice['why']}",
                              '', f"**改选{ROAM_DESTINATIONS[choice['alternative']]}的条件**　{choice['switch_if']}"])
            lines.extend(['', lane['pressure'], '', '对方给机会时，' + lane['if_open'],
                          '', '对方不给机会时，' + lane['if_denied'],
                          '', lane['roam']['wave_condition'],
                          '', '**短走河道**　' + lane['roam']['short_play'],
                          '', '**支援中野**　' + lane['roam']['committed_play']])
        lines.extend(['', '对方可能的回应　' + entry['opponent_reply'],
                      '', f'[查看本人第一步、代价和改选条件]({index:02}/answer.md)'])
    if end_seconds is not None and 0 <= end_seconds - steps[-1]['at_seconds'] < 1:
        remaining = end_seconds - steps[-1]['at_seconds']
        lines.extend(['', f'赛后核对：最后一次暂停距本局记录结束约 {remaining:.1f} 秒。'
                      '超过这段时间的操作只可作为当时的建议，执行结果无法再观察。'])
    return '\n'.join(lines)+'\n'


async def run(args):
    api_client = None
    check_prefix = getattr(args,'check_revalidation_prefix',None)
    revalidate = getattr(args,'revalidate_from',None)
    header_sha = getattr(args,'source_header_sha256',None)
    if (bool(revalidate) != bool(header_sha) or revalidate and getattr(args,'resume_from',None) or
            check_prefix is not None and (not revalidate or check_prefix < 1 or not args.model)):
        raise ValueError('复核须指定本轮原目录和封面 SHA256。离线检查还须给定题数与模型名。')
    if revalidate and (args.previous_answer or args.previous_bundle):
        raise ValueError('本轮复核从原始第一帧开始，不导入外部旧答。')
    if args.backend == 'api' and check_prefix is None:
        from lol_coach.model_api import ModelAPI
        api_client = ModelAPI.from_env(model=args.model, timeout=args.timeout)
        api_client.repair_json = True
        api_client.retry_transient = True
        # The November run repeatedly spent the entire completion allowance on hidden reasoning.
        # This setting applies to the local tool loop and its separate evidence reviewer only.
        api_client.reasoning_effort = 'low'
    if (args.previous_bundle is None) != (args.previous_answer is None):
        raise ValueError('supply_both_previous_bundle_and_previous_answer')
    if not 1 <= args.max_calls <= 20 or not 1 <= args.port <= 65535:
        raise ValueError('invalid_model_budget_or_loopback_port')
    if args.baseline and (args.backend=='probe' or args.catalog_history):
        raise ValueError('baseline_requires_model_and_full_frame')
    previous = read_bundle(args.previous_bundle) if args.previous_bundle else None
    answer = read_json(args.previous_answer) if args.previous_answer else None
    inputs = list(scoped_sequence(args.bundle))
    if revalidate and any(base['frame']['task'].get('previous_plan') for base in inputs):
        raise ValueError('本轮恢复的原始输入须独立于其他会话的答卷。')
    sequence = read_json(args.sequence) if getattr(args, 'sequence', None) else None
    subject = bind_session_subject(args, inputs + ([previous] if previous is not None else []))
    if subject and api_client is not None:
        api_client.private_source_markers=(_source(inputs[0]),str(subject['match_id']),
                *(p.name for p in (args.subject_replay,args.lane_replay) if p), 'r3dlog.txt','xwechat_files','WeGameApps')
    origin = dict(perspective=args.perspective, replay_sha256=_source(inputs[0]),
                  match_id=subject['match_id'] if subject else None)
    if previous is not None and args.perspective != 'comparison' and previous['frame']['task'].get('review_origin') != origin:
        raise ValueError('旧建议未绑定本次个人复盘。请从第一份原始冻结帧重新生成。')
    raw = args.lane_replay.read_bytes() if args.lane_replay else None
    if raw is not None and hashlib.sha256(raw).hexdigest() != _source(inputs[0]):
        raise ValueError('round_lane_source_or_build_mismatch')
    rune_pages = None
    if args.subject_replay or args.lane_replay:
        replay_bytes = raw if raw is not None else args.subject_replay.read_bytes()
        rune_pages = read_replay_rune_pages(replay_bytes)
    personal_actions = getattr(args, 'personal_actions', False)
    autonomous = (personal_actions and args.backend == 'api' and not args.baseline
                  and not getattr(args, 'local_judge', False))
    local_model = None
    if autonomous:
        from lol_coach.review_model import review_model_for
        local_model = review_model_for(getattr(args,'review_model','qwen3:4b-instruct'), args.port, args.timeout,recover_service=True)
    evaluate_all = getattr(args, 'evaluate_all', False)
    local_edits = getattr(args, 'local_editor', False)
    if local_edits and not (personal_actions and args.backend=='api' and getattr(args,'local_judge',False)):
        raise ValueError('本地编辑需要个人 API 写作和独立的本地评阅。')
    continue_course = getattr(args, 'continue_on_error', False)
    if continue_course and not (personal_actions and args.backend=='api' and not args.baseline):
        raise ValueError('--continue-on-error requires a personal API course')
    if evaluate_all and not (personal_actions and args.backend == 'api' and not args.baseline):
        raise ValueError('--evaluate-all requires personal actions with the API and round tools')
    if personal_actions and not (args.subject_replay or args.lane_replay):
        raise ValueError('personal action review needs the original replay')
    path_index = PersonalPathIndex.from_replay(replay_bytes) if personal_actions else None
    if rune_pages is not None:
        inputs = [attach_player_runes(base, rune_pages) for base in inputs]
    inputs = [attach_combat_inputs(base) for base in inputs]
    inputs = preload_combat(inputs, getattr(args, 'external_data_dir', DEFAULT_ROOT), previous=previous,
                            disabled=getattr(args, 'no_external_data', False))
    damage_profiles = session_damage_profiles(inputs, previous)
    frames = []
    for base in inputs:
        if path_index is not None:
            base = attach_personal_history(base, path_index)
        if raw is not None:
            base = attach_round_lanes(base, raw)
        lane = args.lane
        if subject and roam_actors(base['frame'], subject).get('ally_jungle') == base['frame']['decision']['player_entity_id']:
            lane = 'jungle'
        if lane == 'jungle':
            base = attach_personal_camps(base)
        duos = (bottom_lane_actors(base['frame'], subject)
                if subject and lane == 'bot' else None)
        frames.append(bind_round(base, lane, args.target, args.help_seconds,
                                 ally_id=args.ally, enemy_id=args.enemy, upgrade_legacy=True, macro_review=True,
                                 require_objective_credit=True, review_origin=origin, bottom_lane_actors=duos,
                                 damage_profiles=damage_profiles,
                                 roam_actors=(roam_actors(base['frame'], subject) or None) if duos else None))
        if personal_actions:
            prior_frame = frames[-2] if len(frames) > 1 else previous
            frames[-1] = bind_personal_checkpoint(frames[-1], prior_frame)
            if sequence and sequence['selections'][len(frames)-1].get('review_mode') == 'brief_update':
                frames[-1] = bind_brief(frames[-1], sequence['selections'][len(frames)-1])
    frames = bind_session_external_data(
        frames, getattr(args, 'external_data_dir', DEFAULT_ROOT),
        cutoff=subject.get('match_information_cutoff_utc') if subject else None,
        subject=subject, previous=previous, disabled=getattr(args, 'no_external_data', False))
    frames = [attach_handbook(bundle) for bundle in frames]
    if previous is not None:
        frames[0] = attach_previous_plan(frames[0], previous, answer, max_chars=300000)
        if frames[0]['frame']['task']['continuity_status']['status'] != 'linked':
            raise ValueError('previous_decision_not_admissible: '+frames[0]['audit']['round_chain']['reason'])
    output = new_directory(args.output)
    if local_model is not None:
        from lol_coach.review_model import bind_reviewer
        bind_reviewer(local_model, output, api_client.private_source_markers if api_client is not None else ())
    if getattr(args,'durable_job',False):
        from lol_coach.review_job import locked_job
        if not autonomous or not sequence or resume_requested(args) or previous is not None:
            raise ValueError('可恢复课程须从全新的本人序列开始。')
        with locked_job(output):
            return await run_frozen(args,frames,sequence,subject,output,api_client,local_model,
                                    replay_bytes=replay_bytes,path_index=path_index)
    return await run_frozen(args,frames,sequence,subject,output,api_client,local_model,previous,answer,
                            replay_bytes if personal_actions else None,path_index)


def resume_requested(args):
    return bool(getattr(args,'resume_from',None) or getattr(args,'revalidate_from',None)
                or getattr(args,'continue_on_error',False) or getattr(args,'evaluate_all',False))


async def run_frozen(args, frames, sequence, subject, output, api_client, local_model,previous=None,answer=None,
                     replay_bytes=None,path_index=None,job_header=None):
    if not args.baseline:
        from scripts.round_review_mcp import query, round_client
    from lol_coach.autonomous_review import AutonomousReview, POLICY
    from lol_coach import review_job
    personal_actions=getattr(args,'personal_actions',False)
    autonomous=local_model is not None
    local_edits=getattr(args,'local_editor',False)
    check_prefix=getattr(args,'check_revalidation_prefix',None)
    revalidate=getattr(args,'revalidate_from',None)
    header_sha=getattr(args,'source_header_sha256',None)
    evaluate_all=getattr(args,'evaluate_all',False)
    continue_course=getattr(args,'continue_on_error',False)
    durable=getattr(args,'durable_job',False)
    job_mode=getattr(args,'job_mode',None)
    model_name = api_client.model if api_client is not None else getattr(args, 'model', None)
    manifest = dict(schema='round-agent-session/v1', backend=args.backend,
        variant='baseline' if args.baseline else 'round_tools', max_calls=args.max_calls,
        history='catalog' if args.catalog_history else 'full', steps=[],
        model=model_name if args.backend in ('ollama','api') else None)
    manifest.update(perspective=args.perspective, verified_subject=subject)
    if autonomous:
        # Check the reviewer before any paid writing or release of the first card.
        manifest['review_policy'] = dict(method=POLICY, **local_model.identity())
        if check_prefix is None and job_header is None:
            from lol_coach.autonomous_review import qualify
            manifest['reviewer_controls'] = qualify(local_model,lambda result:atomic_json(output/'reviewer-qualification.json',result))
    manifest['planned_stops'] = len(frames)
    resume = getattr(args, 'resume_from', None)
    recovery = bool(personal_actions and args.backend == 'api' and not evaluate_all and not args.baseline)
    if (resume or revalidate) and not recovery:
        raise ValueError('仅能恢复本人正式 API 课程。整局独立测量须重新作答。')
    prefix = None
    if job_header is not None:
        from lol_coach.autonomous_review import verified_control_record
        if (job_header.get('review_policy')!=manifest.get('review_policy') or job_header['model']!=model_name or
                not verified_control_record(read_json(output/'reviewer-qualification.json'),
                                            job_header['reviewer_controls'],job_header['review_policy'])):
            raise ValueError('本局原模型、审稿权重或开局自检与当前环境不符。')
        manifest={**job_header,'steps':[]}
    elif recovery:
        from lol_coach.review_recovery import (copy_checkpoint, read_prefix, review_signature,
                                              revalidate_checkpoint, revalidation_prefix)
        manifest['run_signature'] = review_signature(frames, dict(model=model_name, max_calls=args.max_calls,
            history=manifest['history'], lane=args.lane, help_seconds=args.help_seconds, target=args.target,
            local_judge=getattr(args,'local_judge',False), **({'local_editor':True} if local_edits else {}),
            **({'review_policy':manifest['review_policy']} if autonomous else {})))
        if resume:
            resume = Path(resume).resolve()
            prefix = read_prefix(resume, manifest['run_signature'])
        if revalidate:
            revalidate = Path(revalidate).resolve()
            prefix = revalidation_prefix(revalidate, header_sha, manifest)
            if check_prefix is not None and check_prefix > len(prefix['steps']):
                raise ValueError('本轮可核验的连续封存题数不足。')
            manifest['revalidation_origin'] = dict(session=revalidate.name, header_sha256=header_sha)
        if durable:
            settings=dict(lane=args.lane,target=args.target,help_seconds=args.help_seconds,max_calls=args.max_calls,
                          catalog_history=args.catalog_history,review_model=args.review_model,port=args.port)
            manifest['job_sha256']=review_job.prepare_job(output,frames,sequence,settings)
        atomic_json(output/'session-header.json', manifest)
    if evaluate_all:
        manifest['evaluation'] = 'all_prospective_decisions'
    replay_path = args.subject_replay or args.lane_replay
    source_label = replay_path.name if replay_path else None
    if subject:
        source_label = subject['match_id']
    if args.perspective == 'comparison':
        purpose = '对照样例视角'
    elif args.perspective == 'practice':
        purpose = '本人训练复盘'
    else:
        purpose = '本人实战复盘'
    if subject is not None:
        side = {100: '蓝方', 200: '红方'}[subject['local_team_id']]
        purpose += f" · 本机玩家为{side} {subject['local_champion']}"
    for i, bundle in enumerate(frames):
        if getattr(args,'progress',False):
            at = bundle['frame']['decision']['at_seconds']
            print(f'[{i+1}/{len(frames)}] 游戏 {int(at)//60:02d}:{int(at)%60:02d}，核对本帧证据与走法…',
                  file=sys.stderr,flush=True)
        continuity = 'opening' if i == 0 and previous is None else 'linked'
        if i and previous is None:
            continuity = 'reset_after_failure'
        if i and previous is not None and answer is not None:
            linked = attach_previous_plan(bundle, previous, answer, max_chars=300000)
            if linked['frame']['task']['continuity_status']['status'] == 'linked':
                bundle = linked
            elif evaluate_all or continue_course:
                continuity = 'previous_decision_not_admissible: '+str(linked['audit']['round_chain']['reason'])
            else:
                raise ValueError('previous_decision_not_admissible: '+str(linked['audit']['round_chain']['reason']))
        directory = output / f'{i+1:02}'
        path = directory / 'bundle.json'
        if job_mode and not (directory/'sealed-step.json').exists() and not (directory/'selected-attempt.json').exists():
            for saved_step in sorted(directory.glob('attempts/[0-9]*/step.json')):
                saved=read_json(saved_step)
                if saved['status']=='completed' and not (saved_step.parent/'publication-rejection.json').exists():
                    review_job.publish_candidate(directory,saved_step.parent,job_header,manifest['steps'],bundle,saved)
                    break
        if job_mode and not (directory/'sealed-step.json').exists() and (directory/'selected-attempt.json').exists():
            review_job.finish_selection(directory,job_header,manifest['steps'],bundle)
        if job_mode and (directory/'sealed-step.json').is_file():
            row,answer=review_job.sealed_step(output,i+1,job_header,manifest['steps'],bundle)
            manifest['steps'].append(row)
            previous=bundle
            continue
        if job_mode=='repair' and not any(directory.glob('provider-stage-*.json')):
            break
        if job_mode and directory.exists():
            if directory.resolve()!=directory or path.resolve()!=path:
                raise ValueError('停点路径不属于原课程。')
            if not path.exists() and all(re.fullmatch(r'bundle\.json\.[0-9a-f]{32}\.tmp',p.name)
                                         and p.is_file() and p.resolve()==p for p in directory.iterdir()):
                atomic_json(path,bundle)
            if read_json(path)!=bundle:
                raise ValueError('未封存的题目与当前真实上一停不一致。')
        else:
            directory.mkdir()
            atomic_json(path,bundle)
        if revalidate and prefix is not None and i < len(prefix['steps']):
            try:
                answer, proof = revalidate_checkpoint(revalidate,directory,i+1,prefix,bundle,api_round_generator)
            except (ValueError, KeyError, TypeError, FileNotFoundError) as exc:
                if check_prefix is not None:
                    raise ValueError(f'第 {i+1} 题的本轮封存不能复用：{exc}') from exc
                manifest['revalidation_stopped'] = dict(step=i+1,reason=str(exc))
                prefix = None
                if getattr(args,'progress',False):
                    print(f'  本轮前缀在此处无法核验，从本题重新作答：{exc}',file=sys.stderr,flush=True)
            else:
                atomic_json(directory/'revalidation.json', proof)
        if prefix is not None and i < len(prefix['steps']):
            if resume:
                answer = copy_checkpoint(resume, directory, i+1, prefix, bundle)
            detail = dict(prefix['steps'][i], reused_from=(resume or revalidate).name, model_calls=0, usage=[])
            atomic_json(directory/'sealed-step.json', detail)
            manifest['steps'].append(detail)
            previous = bundle
            if getattr(args,'progress',False):
                print('  已从上次课程恢复通过的讲解。',file=sys.stderr,flush=True)
            if check_prefix == i+1:
                atomic_json(output/'prefix-audit.json',dict(origin=manifest['revalidation_origin'],
                    verified_prefix_length=i+1, additional_model_calls=0, steps=manifest['steps']))
                return 0
            continue
        frame = bundle['frame']
        player = next(hero for hero in frame['lineup'] if hero['entity_id']==frame['decision']['player_entity_id'])
        comparison_lane = frame['task']['round_comparison']['lane']
        clear_choice = ('确认当前营地可刷并清完再走' if comparison_lane == 'jungle'
                        else f'接完 {comparison_lane} 路兵线再走')
        question = (f"{purpose}。这张卡里的‘你’只指本帧选定的 {player['champion'] or player['entity_id']}。"
                    f"先选此人的地图计划。再把去 {args.target} 当作待比较的走法，计算现在离开、协助 {args.help_seconds:g} 秒再走、{clear_choice}的代价。"
                    '先说当前对你最要紧的选择。某一走法若从你的位置做不到，就说明原因。说清你会放掉什么，以及哪条新信息会让你改主意。'
                    '三个候选的 ID 依次为 leave_now、help_then_leave 和 clear_then_leave。')
        if frame['task'].get('bottom_lane_review'):
            question = (f"{purpose}。你是辅助 {player['champion']}。先给出这对下路的对线思路。"
                        '你要让谁难受，保留什么威胁？对手给机会时，何时动手、谁能跟、谁能反打？'
                        '对手不肯上前，你和射手从中拿到什么，接下来怎样处理兵线？'
                        '比较留下、短暂消失后回线和真正离线支援。说明哪种兵线能走、去帮谁、来得及换什么、'
                        '射手会放掉什么、你最迟何时该回，什么信号会让你当场取消。'
                        f'去 {args.target} 只是一个候选目的地。用工具比较 leave_now、help_then_leave、clear_then_leave，'
                        '第一步可以继续对线。没有兵线交接或到场证据时写可辨认的条件。')
        if frame.get('recent_public_combat_ids'):
            question += ('逐条核对公开击杀的击杀者和死者。两个队友各杀一人要分别写明。'
                         '提到个人双杀等连杀称号时需有对应的连杀证据。')
        if personal_actions:
            question = (f"{purpose}。用本人近期轨迹核对你已经走到哪一步。"
                        "比较继续当前行动 continue_action 与改变行动 change_action，"
                        + frame['task']['question'])
        detail = dict(frame_id=bundle['frame']['frame_id'], at_seconds=bundle['frame']['decision']['at_seconds'],
                      input_sha256=file_sha256(path), source_sha256=_source(bundle),
                      player_entity_id=player['entity_id'], champion=player['champion'])
        detail['review_scope'] = purpose + ' · ' + review_scope(bundle, source_label)
        if sequence is not None:
            selection = sequence['selections'][i]
            for key in ('selection_reason', 'review_mode'):
                if key in selection:
                    detail[key] = selection[key]
            if personal_actions and selection.get('review_mode') == 'brief_update':
                question += (' 这里是同一次接触里的短暂停顿。用本帧事实指出刚刚多了什么，'
                             '原来的第一步还成立吗？把 immediate_action 写成现在能执行的一手，'
                             '需要等下一眼再动时就写明等什么。')
            if personal_actions and selection.get('selection_reason') in ('allied_wave_reached_player', 'local_wave_group_removed'):
                question += (' 己方兵刚抵近你，或先前身边的一组兵已观测到移除。读本帧的兵线变化事实，'
                             '用它解释你继续原走法会保住什么、放掉什么。对面兵量、整波是否进塔和漏刀数另需证据。')
        if personal_actions:
            detail['coordination_trigger'] = frame['task']['team_coordination_trigger']
        ref = frame['task'].get('external_data_reference')
        detail['external_data_snapshot_id'] = frame['references'][ref]['snapshot_id'] if ref else None
        combat_ref = frame['task'].get('combat_reference')
        detail['combat_catalog_sha256'] = (bundle['reference_library'][combat_ref]['catalog_sha256']
                                           if combat_ref else None)
        usage = []
        attempt=review_job.new_attempt(directory) if durable else directory
        transport=review_job.RecordedDraft(directory,None if job_mode=='repair' else api_client) if durable else api_client
        worker = AutonomousReview(bundle,local_model,attempt) if autonomous else None
        if durable and attempt.name!='01':
            prior_issues=review_job.rejected_edits(attempt)
            if prior_issues:
                worker.editor_model=review_job.retry_editor(local_model,prior_issues,attempt,args.port,args.timeout)
                atomic_json(attempt/'prior-editor-findings.json',prior_issues)
        def generator():
            if transport is not None:
                writer = api_round_generator(transport, usage, directory, **(transport.settings if durable else {}))
                if worker is not None:
                    writer.local_edit = worker.edit
                    writer.edit_policy = POLICY
                    if durable:
                        # Corrections stay local. Only missing first-draft stages use the writer.
                        writer.correct_sentence = lambda *_: None
                        writer.repair_original_clauses = True
                elif local_edits:
                    from lol_coach.local_decision_edit import local_editor
                    writer.local_edit = local_editor(directory/'editor_exchange',args.timeout)
                return writer
            if args.backend == 'ollama':
                return ollama_generator(args.model, args.port, usage, directory, args.max_calls)
            return file_generate(directory/'exchange', timeout_seconds=args.timeout,
                on_request=lambda e:print(json.dumps(e),flush=True))
        answer = None
        answer_review = None
        if worker is not None:
            answer_review = worker.review
        elif personal_actions and args.backend != 'probe':
            from lol_coach.execution_review import evidence_review, review_generator
            judge_args = argparse.Namespace(**vars(args))
            if getattr(args,'local_judge',False) and args.backend=='api':
                judge_args.backend='file'
            reviewer = review_generator(directory/'claim_exchange', judge_args, api_client=api_client)
            answer_review = lambda result: evidence_review(bundle, result, reviewer)
        if args.baseline:
            result = await asyncio.to_thread(run_reasoning, bundle, generator(), max_calls=args.max_calls,
                                            question=question, answer_review=answer_review)
        else:
            async with round_client(path, detail['input_sha256']) as (client, protocol):
                detail['mcp_protocol'] = protocol
                if args.backend == 'probe':
                    reports = {}
                    names = ['compare_round_options','review_round_plan','enemy_sightings']
                    if is_brief(frame):
                        names = ['review_personal_action']
                    elif personal_actions:
                        names.append('review_personal_action')
                    for name in names:
                        reports[name] = await query(client, name, {})
                        if reports[name] != round_call(bundle, name, {}):
                            raise ValueError('MCP_and_direct_results_differ')
                    for name, overrides in [('compare_round_options',{'at_seconds':0}),('enemy_sightings',{'observer_team_id':0})]:
                        if not (await client.call_tool(name, overrides)).isError:
                            raise ValueError('MCP_accepted_scope_override')
                    atomic_json(directory/'evidence.json',reports)
                    summary = (f"本次短更新读取 {len(reports['review_personal_action']['facts'])} 条冻结证据。"
                               if is_brief(frame) else render_evidence(reports, player))
                    (directory/'evidence.md').write_text(detail['review_scope']+'\n\n'+summary,encoding='utf-8')
                    detail.update(status='evidence_only', direct_equals_mcp=True, rejected_overrides=2)
                    manifest['steps'].append(detail)
                    previous = None
                    continue
                loop = asyncio.get_running_loop()
                def call_tool(name, arguments):
                    return asyncio.run_coroutine_threadsafe(query(client, name, arguments),loop).result(timeout=45)
                result = await asyncio.to_thread(run_reasoning, bundle, generator(), max_calls=args.max_calls,
                    round_tool_call=call_tool, catalog_history=args.catalog_history, question=question,
                    answer_review=answer_review, prefetch_personal_action=args.backend == 'api',
                    separate_evidence_repairs=args.backend == 'api',
                    max_repairs=3 if personal_actions and args.backend == 'api' else 1)
        detail.update(status=result['status'],model_calls=result['model_calls'],usage=usage,error=result['error'])
        if durable:
            if transport.rows and result['status']=='completed':
                raise ValueError('当前答卷没有完整重放本题已有的首稿。')
            atomic_json(attempt/'writing.json',dict(replayed_stages=transport.replayed,
                    new_stage_requests=transport.new_requests,missing_stage=transport.missing_stage))
        audits = [e['result'] for e in result['trace'] if e['event'] == 'evidence_review']
        if audits:
            atomic_json(attempt/'claim-reviews.json', audits)
            if result['status'] == 'completed':
                atomic_json(attempt/'claim-review.json', audits[-1])
        atomic_json(attempt/'result.json',result)
        if result['status']=='completed':
            from lol_coach.calculation_receipts import damage_receipts, render_damage_receipts
            answer = result['answer']
            atomic_json(attempt/'answer.json',answer)
            if personal_actions:
                from lol_coach.lesson_threads import register_question
                lesson_question = register_question(bundle, answer)
                atomic_json(attempt/'lesson-question.json', lesson_question)
                detail['lesson_question_sha256'] = digest(lesson_question)
            receipts = damage_receipts(bundle, result)
            atomic_json(attempt/'damage-receipts.json', receipts)
            card = render_decision(answer, result['validation'], review_scope_label=detail['review_scope'])
            card += render_damage_receipts(receipts)
            (attempt/'answer.md').write_text(card, encoding='utf-8')
            if is_brief(frame):
                detail['player_choice'] = dict(first_step=answer['immediate_action'], costs=[],
                                               switch_conditions=[answer['switch_if']])
            else:
                detail['macro_round'] = answer['macro_round']
                rec = answer['recommendation']
                best = next((o for o in answer['options'] if o['id'] == rec['preferred_option_id']), None)
                detail['player_choice'] = dict(first_step=answer['immediate_action'],
                                               costs=best['costs'] if best else [],
                                               switch_conditions=rec['switch_conditions'])
            if 'lane_plan' in answer:
                detail['lane_plan'] = answer['lane_plan']
            if 'team_coordination' in answer:
                detail['team_coordination'] = answer['team_coordination']
            detail['previous_frame_id'] = (frame['task'].get('previous_plan') or {}).get('previous_frame_id')
        previous = bundle if answer else None
        if evaluate_all or continue_course:
            detail['evaluation_continuity'] = continuity
            atomic_json(directory/'evaluation.json', detail)
        if durable:
            atomic_json(attempt/'step.json',detail)
            if detail['status']=='completed':
                review_job.publish_candidate(directory,attempt,manifest,manifest['steps'],bundle,detail)
        elif recovery and detail['status'] == 'completed':
            atomic_json(directory/'sealed-step.json', detail)
        manifest['steps'].append(detail)
        if durable:
            review_job.snapshot(output/'manifest.json',manifest)
        if getattr(args,'progress',False):
            verdict = '已通过' if result['status']=='completed' else '未通过，'+str(result.get('error') or result['status'])
            print(f'  {verdict}；模型决策轮数 {result["model_calls"]}。',file=sys.stderr,flush=True)
        if personal_actions and result['status'] != 'completed' and not (evaluate_all or continue_course):
            break
    if any(step['status'] == 'completed' for step in manifest['steps']):
        end = sequence['end_seconds'] if sequence is not None else None
        (output/'review.md').write_text(render_map_review(manifest['steps'], end_seconds=end), encoding='utf-8')
        manifest['map_review'] = 'review.md'
    (review_job.snapshot if durable else atomic_json)(output/'manifest.json',manifest)
    complete=len(manifest['steps'])==len(frames) and all(s['status']=='completed' for s in manifest['steps'])
    if (personal_actions and not evaluate_all and not getattr(args,'decisions_only',False) and args.backend != 'probe'
            and complete):
        from lol_coach.execution_review import finish_execution_review
        from lol_coach.hero_sight import reviewed_heroes
        from lol_coach.personal_episode import personal_contact_index
        from lol_coach.replay_pings import build_ping_index
        from scripts.export_vision_channels import export
        ping_index = await asyncio.to_thread(build_ping_index, replay_bytes)
        contact_index = None
        decision = frames[0]['frame']['decision']
        if reviewed_heroes(path_index.source):
            vision = await asyncio.to_thread(export, replay_bytes)
            contact_index = personal_contact_index(path_index, vision, decision['player_entity_id'],
                                                   decision['observer_team_id'])
        await asyncio.to_thread(finish_execution_review, output, path_index, args, ping_index=ping_index,
                                contact_index=contact_index, api_client=api_client, local_model=local_model)
    summary = {'output': str(output), 'statuses': [s['status'] for s in manifest['steps']]}
    if job_mode=='repair':
        summary.update(planned=len(frames),next_unwritten=(len(manifest['steps'])+1 if len(manifest['steps'])<len(frames)
                and all(s['status']=='completed' for s in manifest['steps']) else None),scope='existing_originals')
    if (output/'player-review.md').is_file():
        summary['player_review'] = str(output/'player-review.md')
    print(json.dumps(summary))
    if job_mode=='repair':
        return 0 if all(s['status']=='completed' for s in manifest['steps']) else 2
    return 0 if len(manifest['steps'])==len(frames) and all(s['status'] in ('evidence_only','completed') for s in manifest['steps']) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--bundle', action='append', type=Path, help='Chronological same-player frozen bundles')
    inputs.add_argument('--sequence', type=Path, help='Sequence manifest from scripts.prepare_personal_match')
    parser.add_argument('--perspective', choices=['personal','practice','comparison'], default='personal',
                        help='Verified local player in a match (default), verified practice, or a comparison sample')
    parser.add_argument('--subject-replay', type=Path, help='Intended source ROFL for reader identity; defaults to --lane-replay')
    parser.add_argument('--game-log', type=Path, help='Game-start r3dlog for the same game and local player')
    parser.add_argument('--download-log', type=Path, help='Original LeagueClient download log if stored separately')
    parser.add_argument('--lane-replay', type=Path, help='Attach observer-team minions from this exact reviewed 16.22 ROFL')
    external = parser.add_mutually_exclusive_group()
    external.add_argument('--external-data-dir', type=Path, default=DEFAULT_ROOT,
                          help='Read previously refreshed reference data from this local store')
    external.add_argument('--no-external-data', action='store_true',
                          help='Prepare the review without external-data references')
    parser.add_argument('--lane', choices=RESOURCE_ORIGINS, required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--help-seconds', type=float, required=True)
    parser.add_argument('--ally', help='Own-team ally entity ID for a common target engagement')
    parser.add_argument('--enemy', help='Enemy entity ID for that engagement')
    parser.add_argument('--previous-bundle', type=Path)
    parser.add_argument('--previous-answer', type=Path)
    parser.add_argument('--resume-from', type=Path, help='Reuse the verified prefix of an interrupted identical course')
    parser.add_argument('--revalidate-from',type=Path,help='Revalidate the prefix from this specific original writing session')
    parser.add_argument('--source-header-sha256',help='Pinned SHA256 of that original session-header.json')
    parser.add_argument('--check-revalidation-prefix',type=int,help='Offline only: check this many original stops, then stop before generation')
    parser.add_argument('--continue-on-error',action='store_true',help='Review later stops from fresh evidence after a failed stop')
    parser.add_argument('--progress', action='store_true', help='Show the current game clock and acceptance as the course runs')
    parser.add_argument('--backend', choices=['probe','file','ollama','api'], default='probe')
    parser.add_argument('--review-model',default='qwen3:4b-instruct',help='Installed offline Ollama model for automatic review, or deepseek:<model> for the DeepSeek API')
    parser.add_argument('--local-judge',action='store_true',help='Have a local file-bridge reviewer independently evaluate the complete card')
    parser.add_argument('--local-editor',action='store_true',help='Keep multi-field corrections on the host and independently recheck the entire result')
    parser.add_argument('--decisions-only',action='store_true',help='Seal the continuous decisions and run hindsight separately with finish_personal_review')
    parser.add_argument('--durable-job',action='store_true',help='Keep the original inputs and independently restart an interrupted personal course in place')
    parser.add_argument('--personal-actions', action='store_true',
                        help='Compare continuing/changing the current action, then review actual execution')
    parser.add_argument('--evaluate-all', action='store_true',
                        help='Grade every prospective personal API decision and continue after a rejected answer')
    parser.add_argument('--model', help='Override the provider model (Ollama default: llama3.2:1b)')
    parser.add_argument('--port', type=int, default=11434)
    parser.add_argument('--catalog-history', action='store_true')
    parser.add_argument('--baseline', action='store_true', help='Same frozen question with the legacy reference-only runner')
    parser.add_argument('--timeout', type=float, help='Seconds per response (file: 600, API: 90)')
    parser.add_argument('--max-calls', type=int, default=6)
    parser.add_argument('--output', type=Path, required=True, help='New directory under data/private/reasoning_sessions')
    args = parser.parse_args()
    if args.backend == 'ollama' and args.model is None:
        args.model = 'llama3.2:1b'
    if args.timeout is None:
        args.timeout = 90 if args.backend == 'api' else 600
    try:
        if args.sequence is not None:
            args.bundle = match_sequence_paths(args.sequence)
        return asyncio.run(run(args))
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(2, f'复盘未完成：{exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
