import pytest
from lol_coach.model_api import ModelDraftSyntaxError
from lol_coach.prose_revision import repair_cited_prose


def test_quote_repair_keeps_unaffected_actions_and_refs():
    prior = dict(immediate_action='向北走近对手',options=[dict(id='continue_action',action='向北走',fact_refs=['F01'])])
    issues = [dict(path='evidence',message='$.immediate_action 原句“向北走近对手”。对手在南面。')]
    class Writer:
        def complete(self, messages, schema, usage):
            assert schema['anyOf'][0]['required']==['T01']
            return {'T01':'继续向北可以拉远。'}
    value = repair_cited_prose(Writer(),[],[{},{}],issues,prior)['answer']
    assert value['options']==prior['options'] and value['immediate_action'] != prior['immediate_action']


def test_repair_does_not_apply_unbound_fields_or_untrusted_ids():
    prior = dict(immediate_action='前进')
    class Writer:
        def complete(self,*args,**kwargs):
            return {'T01':'停下','T40':'改写证据'}
    assert repair_cited_prose(Writer(),[],[{},{}],[dict(path='evidence',message='无法绑定')],prior) is None
    with pytest.raises(ModelDraftSyntaxError):
        repair_cited_prose(Writer(),[],[{},{}],[dict(path='evidence',message='$.immediate_action 原句“前进”。待核。')],prior)


def test_compact_roster_keeps_all_four_skills_and_resolvable_original_stats():
    from lol_coach.review_wire import compact_personal_receipt
    hero = dict(abilities=dict(Q='q',W='w',E='e',R='r'),name='潘森',combat_base_stats={'attack':7},
                base_stats={'speed':{'value':345,'source_field':'data.Pantheon'}})
    receipt = dict(name='review_round_plan',content={'external_data':dict(patch='1',snapshot_id='s',champions={'Pantheon':hero})})
    frame = dict(task={'external_data_reference':'rid'},references={'rid':{'patch':'1','snapshot_id':'s'}})
    shown = compact_personal_receipt(receipt,{},frame)['content']['external_data']
    assert shown['full_snapshot_reference']=='rid' and shown['champions']['Pantheon']['abilities']==hero['abilities']
    assert 'combat_base_stats' not in shown['champions']['Pantheon'] and 'combat_base_stats' in hero
    frame['references']['rid']['snapshot_id']='other'
    assert compact_personal_receipt(receipt,{},frame)==receipt
