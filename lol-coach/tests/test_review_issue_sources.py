import json
import pytest
from lol_coach.execution_review import _review_with_sources


def reviewed(quotes):
    raw = '等看到队友靠近，再确认 W 已就绪，然后才跳。'
    schema = dict(properties=dict(issues=dict(type='array')), required=['accepted','answer_sha256','issues'])
    request = dict(messages=[dict(role='system',content='审核'),
                             dict(role='user',content=json.dumps(dict(answer={'immediate_action':raw})))],
                   response_schema=schema)
    class Client:
        def complete(self,messages,schema,usage):
            quote=next(quotes)
            return dict(accepted=False,answer_sha256='test',issues=[dict(field='$.immediate_action',
                             quote=quote,reason='该路线的落点不可见。')])
    return _review_with_sources(Client(),request,[])


def test_each_veto_keeps_full_original_precondition():
    reply = reviewed(iter(['队友已经赶到','确认 W 已就绪']))
    assert not reply['accepted']
    assert '等看到队友靠近，再确认 W 已就绪，然后才跳。' in reply['issues'][0]


def test_two_invented_quotes_do_not_return_an_acceptance_or_a_veto():
    with pytest.raises(ValueError,match='quotation'):
        reviewed(iter(['W肯定可以放','队友已经赶到']))
