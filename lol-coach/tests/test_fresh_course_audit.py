import json

from lol_coach.file_model_bridge import atomic_json
from scripts.audit_fresh_course import audit, authorship, candidates, continuity
from test_dialogue_session import sealed_session


def test_only_previous_freshly_accepted_answer_can_link():
    prior = dict(frame_id='f1',at=20,answer_sha256='accepted')
    plan = dict(previous_frame_id='f1',previous_at_seconds=20,previous_answer_sha256='accepted')
    assert continuity(prior,plan,False) == 'linked'
    assert continuity(prior,dict(plan,previous_answer_sha256='unreviewed'),False) == 'unverified_link'
    assert continuity(prior,None,False) == 'missing_link'
    assert continuity(None,plan,True) == 'external_seed'
    assert continuity(None,None,False) == 'reset_after_failure'


def test_a_tool_call_is_not_an_answer_and_a_repair_is_not_a_first_pass():
    assert candidates([dict(event='model_response',call=1,response={'tool_requests':[]})]) == (0,False)
    draft = dict(event='model_response',call=2,response={'answer':{}})
    assert candidates([draft,dict(event='validation',call=2,result={'status':'FAIL'}),
                       dict(draft,call=3),dict(event='validation',call=3,result={'status':'PASS'})]) == (2,False)
    assert authorship([dict(event='local_editor_revision')]) == 'local_editor'
    assert authorship([dict(event='scoped_sentence_edit', method='local_fact_explanation')]) == 'local_fact_explanation'
    assert candidates([draft,dict(event='local_editor_revision',call=3),dict(draft,call=3),
                       dict(event='validation',call=3,result={'status':'PASS'})]) == (1,False)


def test_fresh_vs_copied_candidate_and_unfinished_denominator(tmp_path):
    session = tmp_path/'session'
    bundle, answer = sealed_session(session)
    atomic_json(tmp_path/'input.json', bundle)
    sequence = dict(selections=[dict(bundle='input.json',at=20,frame_id=bundle['frame']['frame_id'])],
                    source_sha256='a'*64,team=100,champion='A')
    atomic_json(tmp_path/'sequence.json',sequence)
    path = session/'manifest.json'
    manifest = json.loads(path.read_bytes())
    manifest.update(backend='api',planned_stops=1)
    row = manifest['steps'][0]
    row.update(model_calls=1,usage=[dict(provider='deepseek',completion_tokens=42)],error=None)
    trace = [dict(event='model_response',call=1,response={'answer':answer}),
             dict(event='validation',call=1,result={'status':'PASS'})]
    atomic_json(session/'01/result.json',dict(status='completed',answer=answer,validation={'status':'PASS'},
               model_calls=1,error=None,trace=trace))
    path.write_text(json.dumps(manifest))
    def report():
        return audit(session,tmp_path/'sequence.json')
    assert report()['continuous_fresh_decisions_complete']
    original=(session/'01/answer.json').read_bytes()
    (session/'01/answer.json').write_text('{}')
    failure=report()
    assert failure['finished']==1 and failure['formally_accepted']==0 and failure['verification_failures']==1
    assert failure['steps'][0]['recorded_status']=='completed' and failure['steps'][0]['verification_errors']['sealed_review']
    assert not failure['continuous_sealed_decisions_complete'] and not failure['links']
    (session/'01/answer.json').write_bytes(original)
    row.update(reused_from='another',model_calls=0,usage=[])
    path.write_text(json.dumps(manifest))
    assert report()['formally_accepted'] == 1 and report()['new_deepseek_formally_accepted'] == 0
    assert report()['continuous_sealed_decisions_complete'] and not report()['continuous_edited_delivery_complete']
    assert not report()['continuous_fresh_decisions_complete']
    path.unlink()
    current = report()
    assert current['planned'] == current['unfinished'] == 1 and current['finished'] == 0
