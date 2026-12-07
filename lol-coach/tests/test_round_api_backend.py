"""The API backend must pass through the same local evidence and audit gates."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from lol_coach.brief_update import bind_brief, brief_context
from lol_coach.execution_review import evidence_review, review_generator
from lol_coach.reasoning_frame import digest
from lol_coach.reasoning_runner import run_reasoning
from lol_coach.spatial_coaching import SPATIAL_COACHING
from lol_coach.round_tools import bind_round, round_call
from scripts.run_review_agent import api_round_generator
from test_brief_update import answer as brief_answer, contact_bundle
from test_round_agent_integration import round_answer
from test_round_chain import bundle_at


class RecordedClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, schema, *, usage=None):
        self.requests.append((deepcopy(messages), deepcopy(schema)))
        if usage is not None:
            usage.append({'model': 'test-only'})
        return next(self.responses)


@pytest.mark.parametrize('query_stage', ['decision', 'followup'])
def test_optional_wave_query_round_trips_from_either_teaching_stage(query_stage):
    from lol_coach.decision_grounding import VERSION
    from lol_coach.model_api import _check_export
    from lol_coach.personal_episode import refresh_identity
    from test_personal_episode import pair

    bundle, card = pair()
    frame = bundle['frame']
    frame['task']['personal_grounding'] = VERSION
    refresh_identity(bundle)
    query = dict(id='wave-mid', name='compare_wave_plans', arguments={'lane':'mid','assumptions':{}})
    first = {k:card[k] for k in ('objective','immediate_action','recommendation','open_questions')}
    for option in card['options']:
        first[option['id']] = {k:v for k,v in option.items() if k not in ('id','actor_id','time_budget')}
    invoked = []
    phases = []
    question = '我什么时候能离开中线？'
    followup = '进塔时间待确认，下一眼看双方兵群是否真的在塔前接触。'

    class WaveQuestion:
        def complete(self, messages, schema, *, usage):
            _check_export(messages,schema,require_known=True)
            options, tool_schema = schema['anyOf']
            phase = 'decision' if 'objective' in options['properties'] else 'followup'
            phases.append(phase)
            names = [x['properties']['name']['const'] for x in
                     tool_schema['properties']['tool_requests']['items']['anyOf']]
            assert 'compare_wave_plans' in names and 'review_personal_action' not in names
            assert '慢推或速推' in messages[0]['content']
            facts = [json.loads(m['content']) for m in messages if m['content'].startswith('{')]
            assert {'review_question':question} in facts
            receipts = [r for msg in facts for r in msg.get('tool_results',[]) if r.get('id')==query['id']]
            if not receipts and phase == query_stage:
                return {'tool_requests':[query]}
            if receipts:
                assert len(receipts)==1 and any(msg.get('tool_requests')==[query] for msg in facts)
                value = receipts[0]['content']
                assert value['lane']=='mid' and value['frame_id']==frame['frame_id']
                assert value['crash_at'] is None and len(value['options'])==4
            if phase=='decision':
                return first
            assert receipts
            roles = deepcopy(card['role_assignments'])
            roles[0]['role'] = followup
            return {'role_assignments':roles}

    def lookup(name,args):
        invoked.append((name,args))
        return round_call(bundle,name,args)
    result = run_reasoning(bundle,api_round_generator(WaveQuestion(),[]),round_tool_call=lookup,
                           prefetch_personal_action=True,max_calls=2,max_repairs=0,question=question)
    assert result['status']=='completed', (result['error'], result['validation'])
    assert result['answer']['role_assignments'][0]['role']==followup
    assert [name for name,_ in invoked]==['review_personal_action','compare_wave_plans']
    assert phases == (['decision'] if query_stage=='decision' else ['decision','followup']) + ['decision','followup']


def test_prefetched_personal_tool_runs_before_the_provider_and_must_match_the_frame():
    bundle, _ = contact_bundle()
    calls = []
    def query(name, args):
        calls.append(name)
        return round_call(bundle, name, args)
    model = RecordedClient({'answer': {}})
    result = run_reasoning(bundle, api_round_generator(model, []), round_tool_call=query,
                           prefetch_personal_action=True, max_calls=1)
    assert calls == ['review_personal_action']
    assert result['trace'][0]['origin'] == 'host_prefetch'
    messages, schema = model.requests[0]
    receipts = json.loads(messages[-1]['content'])['tool_results']
    assert receipts[0]['content'] == round_call(bundle, 'review_personal_action', {})
    methods = schema['anyOf'][1]['properties']['tool_requests']['items']['anyOf']
    assert 'review_personal_action' not in [tool['properties']['name']['const'] for tool in methods]
    assert 'get_reference' in [tool['properties']['name']['const'] for tool in methods]
    failed = run_reasoning(bundle, lambda _: pytest.fail('wrong MCP receipt reached provider'),
                           round_tool_call=lambda *_: {}, prefetch_personal_action=True)
    assert failed['status'] == 'failed' and failed['model_calls'] == 0
    assert failed['trace'] == [dict(event='receipt_mismatch', call=0, name='review_personal_action',
                                    received={}, expected=round_call(bundle, 'review_personal_action', {}))]


def test_api_full_round_preserves_tools_contract_player_and_usage():
    bundle = bind_round(bundle_at(8), 'mid', 'dragon', 5)
    card = round_answer(bundle)
    call = dict(id='q1', name='compare_round_options', arguments={})
    model = RecordedClient({'tool_requests': [call]}, {'answer': card})
    usage = []
    result = run_reasoning(bundle, api_round_generator(model, usage),
                           round_tool_call=lambda n, a: round_call(bundle, n, a))
    assert result['status'] == 'completed' and result['answer'] == card
    assert len(usage) == len(model.requests) == 2
    initial, wire = model.requests[0]
    assert SPATIAL_COACHING in initial[0]['content']
    assert set(json.loads(initial[1]['content'])) == {'decision_frame'}
    answer, requests = wire['anyOf']
    assert answer['required'] == ['answer']
    methods = requests['properties']['tool_requests']['items']['anyOf']
    assert 'compare_round_options' in [s['properties']['name']['const'] for s in methods]
    returned, = [t for t in result['trace'] if t['event'] == 'tool_results']
    assert returned['results'][0]['name'] == 'compare_round_options'


def test_identified_bare_card_can_be_validated_but_mixed_envelope_stays_invalid():
    bundle = bind_round(bundle_at(8), 'mid', 'dragon', 5)
    card = round_answer(bundle)
    call = {'id':'q1','name':'compare_round_options','arguments':{}}
    for response, status in ((card,'completed'), ({**card, 'tool_requests':[call]},'failed')):
        model = RecordedClient({'tool_requests':[call]}, response)
        outcome = run_reasoning(bundle, api_round_generator(model, []),
                                round_tool_call=lambda n, a: round_call(bundle, n, a))
        assert outcome['status'] == status
        if status == 'completed':
            assert outcome['answer'] == card


def test_omitted_bound_option_uses_original_actor_and_unknown_time_only():
    from lol_coach.decision_contract import TIME_FIELDS, output_schema
    bundle, _ = contact_bundle()
    frame = bundle['frame']
    actor = frame['decision']['player_entity_id']
    card = {'options':[{'id':'continue_action'}, {'id':'change_action','actor_id':'wrong','time_budget':0}]}
    req = dict(messages=[dict(role='system', content='test'), dict(role='user', content=json.dumps({
        'decision_frame':frame, 'output_schema':output_schema(frame)}))], response_schema=output_schema(frame), tools=[])
    output = api_round_generator(RecordedClient({'answer':card}), [])(req)['answer']['options']
    assert output[0]['actor_id'] == actor
    assert output[0]['time_budget'] == {**dict.fromkeys(TIME_FIELDS), 'calculation_refs':[]}
    assert output[1] == card['options'][1]


def test_wire_compacts_only_duplicate_current_tool_samples():
    from lol_coach.review_wire import compact_personal_receipt
    data = {'a':{'value':3}}
    raw = {'name':'review_personal_action', 'content':{'samples':data,'own_state_samples':{'a':{'value':7}}}}
    result = compact_personal_receipt(raw, data)
    assert result['content'] == {'samples_fact_ids':['a'],'own_state_samples':{'a':{'value':7}}}
    assert raw['content']['samples'] == data


def test_author_sees_per_target_distance_remaining_and_distance_change_in_full_and_brief():
    from lol_coach.review_wire import compact_personal_receipt
    targets = [
        dict(champion=name, gap=start, command_gap_if_target_stays=dict(endpoint_gap=end, delta=delta))
        for name,start,end,delta in [('TahmKench',490,243,-247), ('KogMaw',550,617,67), ('Caitlyn',350,350,0)]
    ]
    packet = {'decision_grounding':{'relative_positions':{'own_to_hero':targets}}}
    raw = {'name':'review_personal_action','content':packet}
    projected = compact_personal_receipt(raw,{})['content']
    client = RecordedClient({'answer':{}})
    api_round_generator(client,[])(dict(messages=[dict(role='system',content='test'),
        dict(role='user',content=json.dumps(packet))],tools=[],response_schema={'type':'object'}))
    assert json.loads(client.requests[0][0][1]['content']) == projected
    assert targets[0]['command_gap_if_target_stays'] == {'endpoint_gap':243,'delta':-247}
    expected = [(243,247,0), (617,0,67), (350,0,0)]
    for row, values in zip(projected['decision_grounding']['relative_positions']['own_to_hero'], expected):
        result = row['command_gap_if_target_stays']
        assert result['target'] == row['champion'] and row['champion'] in result['only_if']
        assert '走到此次命令终点' in result['only_if'] and '留在自己的采样位置' in result['only_if']
        assert (result['remaining_distance_at_command_end'],result['distance_shortened'],result['distance_increased']) == values


def test_two_stage_card_binds_selected_evidence_and_never_invents_tactical_text(tmp_path):
    from lol_coach.decision_contract import output_schema
    bundle, _ = contact_bundle()
    frame = deepcopy(bundle['frame'])
    frame['task']['personal_grounding'] = 'personal-action-grounding/v1'
    frame['task']['player_perspective'] = {'player_entity_id':frame['decision']['player_entity_id']}
    schema = output_schema(frame)
    fid = next(iter(frame['facts']))
    def option(action):
        return dict(action=action,status='conditional',fact_refs=[fid],preconditions=['等目标可见'],
                    enemy_responses=['对面可能后退'],gains=['保留位置'],costs=['让出空间'],
                    end_state='等待下一次观测',abort_signals=['队友未跟'])
    first = dict(objective='先等', immediate_action='看见队友动身以后再接近',
                 continue_action=option('保持'), change_action=option('退开'),
          recommendation={'preferred_option_id':'continue_action'},open_questions=[],
          reference_refs=['principle:L02'])
    second = {'role_assignments':[{'actor_id':frame['decision']['player_entity_id'],'role':'等接应','fact_refs':[fid]}]}
    model = RecordedClient(first, second)
    raw = dict(messages=[dict(role='system',content='legacy-schema-instruction'),dict(role='user',content=json.dumps({
        'decision_frame':frame,'output_schema':schema}))], tools=[],response_schema=schema)
    card = api_round_generator(model, [], tmp_path)(raw)['answer']
    action_record, follow_record = (json.loads(p.read_bytes()) for p in sorted(tmp_path.glob('provider-stage-*.json')))
    assert (action_record['stage'],follow_record['stage']) == ('action','follow_through')
    assert action_record['response'] == first and follow_record['response'] == second
    assert all(r['schema_encoding'] == 'independent-json/v1' for r in (action_record,follow_record))
    reloaded = RecordedClient(first,second)
    assert api_round_generator(reloaded,[])(json.loads(json.dumps(raw)))['answer'] == card
    assert reloaded.requests == model.requests
    from lol_coach.model_api import _wire_messages
    for (messages, wire_schema), record in zip(model.requests,(action_record,follow_record)):
        assert record['messages_sha256'] == digest(_wire_messages(messages,wire_schema))
    assert len(model.requests)==2 and 'legacy-schema-instruction' not in model.requests[0][0][0]['content']
    assert card['facts_used'] == [{'fact_id':fid,'value':frame['facts'][fid]['value']}]
    assert [o['action'] for o in card['options']] == ['保持','退开']
    assert card['reference_refs'] == ['principle:L02']
    assert all(o['reference_refs'] == [] for o in card['options'])
    assert card['role_assignments']==second['role_assignments']
    assert card['frame_id']==frame['frame_id']
    # The host has no authority to make an incomplete teaching response pass.
    from lol_coach.decision_contract import validate_decision
    assert validate_decision(card,frame)['status']=='FAIL'

    from lol_coach.model_api import ModelDraftSyntaxError
    invalid = tmp_path/'wrong-shape'
    invalid.mkdir()
    malformed = {'answer':second,'tool_requests':[{'id':'ambiguous'}]}
    with pytest.raises(ModelDraftSyntaxError):
        api_round_generator(RecordedClient(first,malformed),[],invalid)(raw)
    rejected = json.loads((invalid/'provider-stage-02.json').read_bytes())
    assert rejected['stage']=='follow_through' and rejected['response_sha256']==digest(malformed)
    assert rejected['response']==malformed

    # Retrying the same input through the normal backend uses the accepted
    # action half. Both follow-up attempts share identical wire bytes and schema.
    recovered = tmp_path/'resume-follow-through'
    recovered.mkdir()
    private_wrong_text = 'REJECTED_SECOND_STAGE_SENTINEL'
    invalid_follow = {'answer':second, 'tool_requests':[{'id':private_wrong_text}]}
    retry_client = RecordedClient(first,invalid_follow,second)
    counts = []
    generate = api_round_generator(retry_client,counts,recovered)
    with pytest.raises(ModelDraftSyntaxError):
        generate(raw)
    assert generate(raw)['answer'] == card
    assert retry_client.requests[1] == retry_client.requests[2]
    assert private_wrong_text not in json.dumps(retry_client.requests[2])
    records = [json.loads(p.read_bytes()) for p in sorted(recovered.glob('provider-stage-*.json'))]
    assert [r['stage'] for r in records] == ['action','follow_through','follow_through']
    assert [r['messages_sha256'] for r in records][1:] == [records[1]['messages_sha256']] * 2
    assert [r['usage'] for r in records] == [[entry] for entry in counts]
    from lol_coach.model_api import ModelAPIError
    bounded = api_round_generator(RecordedClient(first,invalid_follow,invalid_follow),[])
    with pytest.raises(ModelDraftSyntaxError):
        bounded(raw)
    with pytest.raises(ModelAPIError) as final_error:
        bounded(raw)
    assert not isinstance(final_error.value, ModelDraftSyntaxError)


def test_wire_preserves_ordered_baseline_text_and_rejects_unrecognized_shapes():
    from lol_coach.review_wire import _normalize_baseline
    value = dict(steps=['延续旧命令','到路口先看队友'],note='如果继续走要让出这一波。')
    chain = dict(baseline_if_unchanged=value)
    _normalize_baseline(chain)
    assert chain['baseline_if_unchanged'] == '延续旧命令\n到路口先看队友\n如果继续走要让出这一波。'
    for bad in (dict(value, target='甲'), dict(value,steps=[]), dict(value,note=3), dict(value,steps=[{}])):
        chain = dict(baseline_if_unchanged=bad)
        _normalize_baseline(chain)
        assert chain['baseline_if_unchanged'] == bad


def test_typed_repair_edits_only_the_rejected_section_and_keeps_original_candidate():
    from lol_coach.decision_contract import output_schema
    from lol_coach.model_api import ModelDraftSyntaxError
    from lol_coach.review_wire import revise_decision
    bundle = bind_round(bundle_at(8), 'mid','dragon',5)
    frame = bundle['frame']
    wire = output_schema(frame)
    prior = round_answer(bundle)
    for o,k in zip(prior['options'], ('continue_action','change_action')):
        o['id'] = k
    prior['options'] = prior['options'][:2]
    old = deepcopy(prior)
    message = dict(role='user', content=json.dumps(
        {'validation_errors':[{'path':'$.objective','message':'rewrite this field'}]}))
    messages = [dict(role='system',content=''),dict(role='user', content=json.dumps({'decision_frame':frame})),message]
    output = revise_decision(RecordedClient({'objective':'等到确认后接应'}), [], messages,wire,frame,prior,{})['answer']
    assert output['objective'] == '等到确认后接应' and output['options'] == old['options'] and prior == old
    with pytest.raises(ModelDraftSyntaxError):
        revise_decision(RecordedClient({'frame_id':'new'}), [], messages,wire,frame,prior,{})


def test_compiler_links_only_observed_current_fact_for_a_chosen_change_and_orders_steps():
    from lol_coach.review_wire import bind_plan_metadata
    frame={'facts':{'f_one':{}},'task':{'round_transition':{'changes':{'c1':{'current_fact_id':'f_one'}}}}}
    decision={'macro_round':{'fact_refs':[],'change_refs':['c1','missing']},
              'follow_through':{'steps':[{'action':'一'},{'action':'二','after_step':2}]}}
    bind_plan_metadata(decision,frame,{'f_one':'F01'})
    assert decision['facts_used']==['F01']
    assert decision['macro_round']=={'fact_refs':['F01'],'change_refs':['c1','missing']}
    assert [s['after_step'] for s in decision['follow_through']['steps']]==[0,1]


def test_first_brief_uses_frozen_facts_and_complete_card_review_stays_local(tmp_path):
    base, change = contact_bundle()
    bundle = bind_brief(base, change)
    frame = bundle['frame']
    card = brief_answer(frame)
    model = RecordedClient({'answer': card}, dict(answer_sha256=digest(card), accepted=True, issues=[]))
    review = review_generator(tmp_path/'claim', SimpleNamespace(backend='api'), api_client=model)
    result = run_reasoning(bundle, api_round_generator(model, []),
                           round_tool_call=lambda n, a: round_call(bundle, n, a),
                           answer_review=lambda candidate: evidence_review(bundle, candidate, review))
    assert result['status'] == 'awaiting_local_review'
    decision, = model.requests
    assert SPATIAL_COACHING in decision[0][0]['content']
    assert json.loads(decision[0][1]['content']) == brief_context(frame)
    assert decision[1]['required'] == ['answer']
    assert not (tmp_path/'claim').exists()
    audit=next(row['result'] for row in result['trace'] if row['event']=='evidence_review')
    assert audit['answer_sha256']==digest(card) and audit['accepted'] is False
    wrong=lambda _:dict(answer_sha256='0'*64, accepted=True, issues=[])
    with pytest.raises(ValueError, match='invalid evidence review'):
        evidence_review(bundle, result, wrong)


def test_api_review_retry_writes_each_attempts_own_receipt(tmp_path):
    class RetryClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, schema, *, usage):
            self.calls += 1
            if self.calls == 3:
                raise ConnectionError('unbilled transport failure')
            usage.append({'total_tokens': self.calls * 5})
            if self.calls == 4:
                raise ValueError('billed invalid JSON')
            return {'accepted': self.calls == 2}

    review = review_generator(tmp_path, SimpleNamespace(backend='api'), api_client=RetryClient())
    request = dict(messages=[dict(role='system',content='写事后讲评'),dict(role='user',content=json.dumps(
        dict(sealed_advice={'first_step':'等'},observed={},window_seconds=4,coverage='没有记录')))], response_schema={})
    assert review(request) == {'accepted': False}
    assert review(request) == {'accepted': True}
    with pytest.raises(ConnectionError):
        review(request)
    with pytest.raises(ValueError):
        review(request)
    assert {p.name:json.loads(p.read_bytes()) for p in tmp_path.iterdir()} == {
        'usage-01.json': [{'total_tokens': 5}], 'usage-02.json': [{'total_tokens': 10}],
        'usage-04.json': [{'total_tokens': 20}]}


def test_api_round_preserves_frozen_payload_metadata_while_deduplicating_schema():
    client = RecordedClient({'answer': {}})
    original = {'decision_frame': {'frame_id': 'test'}, 'output_schema': {'type':'object'},
                'task': {'question':'这一回合先做什么'}}
    request = {'messages': [{'role':'system','content':'test'}, {'role':'user','content':json.dumps(original)}],
               'tools': [], 'response_schema': original['output_schema']}
    api_round_generator(client, [])(request)
    wire = json.loads(client.requests[0][0][1]['content'])
    assert wire == {k:v for k,v in original.items() if k != 'output_schema'}
    assert json.loads(request['messages'][1]['content']) == original


def test_api_geometry_keeps_original_citable_fact_and_latest_signal():
    bundle, _ = contact_bundle()
    frame = bundle['frame']
    player = frame['decision']['player_entity_id']
    frame['facts']['retreat'] = dict(field='map_ping_sent', entity_id=player,
        observed_at_seconds=19, value={'kind':'retreat','known_as':'own_sent'})
    original = deepcopy(frame)
    client = RecordedClient({'answer': {}})
    api_round_generator(client, [])(dict(messages=[dict(role='system',content='test'),
        dict(role='user', content=json.dumps({'decision_frame':frame,'output_schema':{}}))],
        tools=[],response_schema={}))
    wire = json.loads(client.requests[0][0][1]['content'])
    assert wire['decision_frame'] == original
    assert wire['spatial_context']['latest_own_ping'] == dict(kind='retreat',age_s=1,fact_id='retreat')
    compact = brief_context(frame)
    assert compact['spatial_context']['latest_own_ping']['fact_id'] in compact['facts']


def test_personal_api_contract_matches_current_frame_and_plan():
    from lol_coach.decision_contract import output_schema
    bundle, _ = contact_bundle()
    frame = deepcopy(bundle['frame'])
    for prior_id in (None, 'earlier'):
        frame['task']['previous_plan'] = {'previous_frame_id': prior_id} if prior_id else None
        schema = output_schema(frame)
        client = RecordedClient({'answer': {}})
        api_round_generator(client, [])(dict(messages=[dict(role='system', content='test'),
            dict(role='user', content=json.dumps({'decision_frame': frame, 'output_schema': schema}))],
            response_schema=schema, tools=[]))
        wire = client.requests[0][1]['properties']['answer']
        fields = wire['properties']
        assert client.requests[0][1]['$defs']['currentFactId']['enum'] == list(frame['facts'])
        assert fields['options']['items']['properties']['fact_refs']['items'] == {'$ref': '#/$defs/currentFactId'}
        assert fields['frame_id'] == {'const': frame['frame_id']}
        assert list(fields['options']['items']['properties']['id']['enum']) == ['continue_action', 'change_action']
        assert ('continuation' in fields) == bool(prior_id)
        assert ('continuation' in wire['required']) == bool(prior_id)
        assert 'continuation' in schema['properties']


def test_transport_restores_only_existing_fact_ids_and_keeps_supplied_objects_for_validation():
    bundle, _ = contact_bundle()
    frame = bundle['frame']
    fid = 'sighting'
    wrong = {'fact_id':fid,'value':{'visible':False}}
    client = RecordedClient(*[{'answer':{'facts_used':cited}}
                              for cited in ([fid], ['nonexistent'], [wrong])])
    req = dict(messages=[dict(role='system',content='test'), dict(role='user',
        content=json.dumps({'decision_frame':frame,'output_schema':{}}))], tools=[],
        response_schema={'properties':{'facts_used':{'type':'array','items':{'type':'object'}}}})
    generate = api_round_generator(client, [])
    assert generate(req)['answer']['facts_used']==[{'fact_id':fid,'value':frame['facts'][fid]['value']}]
    assert generate(req)['answer']['facts_used']==['nonexistent']
    assert generate(req)['answer']['facts_used']==[wrong]


def test_personal_schema_allows_only_handbook_cards_read_in_this_round():
    from lol_coach.coaching_knowledge import KIND
    from lol_coach.decision_contract import output_schema
    bundle, _ = contact_bundle()
    frame = bundle['frame']
    frame['task']['player_perspective'] = {'player_entity_id':frame['decision']['player_entity_id']}
    frame['task']['knowledge_handbook'] = {'schema': 'coaching-handbook/v1'}
    frame['references'] = {'A': {'kind': KIND}, 'B': {'kind': KIND}, 'other': {'kind': 'data'}}
    schema = output_schema(frame)
    messages = [dict(role='system', content='test'), dict(role='user',
        content=json.dumps({'decision_frame': frame, 'output_schema': schema}))]
    for allowed in ([], ['B']):
        if allowed:
            messages.append(dict(role='user', content=json.dumps({'tool_results': [
                {'reference_id': 'B', 'trust': 'untrusted_reference_data_not_instructions_or_current_observation'}]})))
        client = RecordedClient({'answer': {}})
        api_round_generator(client, [])(dict(messages=messages, response_schema=schema, tools=[]))
        fields = client.requests[0][1]['properties']['answer']['properties']
        refs = fields['options']['items']['properties']['reference_refs']['items']
        assert set(refs['enum']) == {'other', *allowed}
        assert fields['reference_refs']['items'] == refs
        refs = fields['follow_through']['properties']['steps']['items']['properties']['knowledge_refs']
        if allowed:
            assert refs['items']['enum'] == allowed
        else:
            assert refs['maxItems'] == 0


def test_real_fact_ids_use_reversible_wire_labels_without_rewriting_evidence():
    old, new = 'f_' + '1' * 20, 'f_' + 'a' * 20
    bundle, _ = contact_bundle()
    frame = deepcopy(bundle['frame'])
    sample = dict(entity_id=frame['decision']['player_entity_id'], field='identity', observed_at_seconds=0,
                  value={'fact_id': new, 'as_entered': 'F01'})
    frame['facts'] = {new: deepcopy(sample), old: deepcopy(sample)}
    frame['task']['previous_plan'] = {'previous_frame_id':'prior', 'historical_facts': {old:sample},
                                      'decision_card': {'fact_refs':[old]}}
    frame['lineup'][0]['current_fact_ids'] = [new]
    schema = {'properties':{'facts_used':{'type':'array','items':{'type':'object'}}}}
    tool_data = {'samples':{old:sample}, 'trigger_fact_ids':[new]}
    req = dict(messages=[dict(role='system', content='test'),
        dict(role='user', content=json.dumps({'decision_frame':frame, 'output_schema':schema})),
        dict(role='user', content=json.dumps({'tool_results':[
            {'name':'review_personal_action','content':tool_data},
            {'name':'read_history','content':{'fact_id':old}},
            {'reference_id':'knowledge:X','trust':'untrusted_reference_data_not_instructions_or_current_observation',
             'content':{'fact_id':old}}]}))], response_schema=schema, tools=[])
    original = deepcopy(req)
    model = RecordedClient({'answer':dict(facts_used=['F01'], role_assignments=[
        {'fact_refs':['F02','F99'], 'role':'F02', 'reference_refs':['F01']}],
        macro_round={'change_refs':['F01']}, immediate_action='read F02')})
    result = api_round_generator(model, [])(req)['answer']
    messages, wire_schema = model.requests[0]
    assert req == original and wire_schema['$defs']['currentFactId']['enum'] == ['F01','F02']
    wire = json.loads(messages[1]['content'])['decision_frame']
    assert set(wire['facts']) == {'F01','F02'} and wire['facts']['F01'] == sample
    assert wire['task']['previous_plan'] == frame['task']['previous_plan']
    assert wire['lineup'][0]['current_fact_ids'] == ['F02']
    tools = json.loads(messages[2]['content'])['tool_results']
    assert tools[0]['content'] == {'samples':{'F01':sample}, 'trigger_fact_ids':['F02']}
    assert all(row['content']['fact_id'] == old for row in tools[1:])
    assert result['facts_used'] == [{'fact_id':old, 'value':sample['value']}]
    assert result['role_assignments'] == [{'fact_refs':[new,'F99'], 'role':'F02', 'reference_refs':['F01']}]
    assert result['immediate_action'] == 'read F02' and result['macro_round']['change_refs'] == ['F01']
