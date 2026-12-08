import pytest

from lol_coach.decision_grounding import decision_grounding, grounding_errors
from lol_coach.lane_follow import clarify_partner_target, lane_follow_geometry
from lol_coach.personal_episode import refresh_identity
from lol_coach.review_wire import compact_personal_receipt
from lol_coach.round_tools import round_call
from lol_coach.teaching_evidence import EVIDENCE_VERSION
from test_bottom_lane_teaching import fixture


@pytest.fixture
def lane():
    bundle=fixture()
    bundle['frame']['task']['teaching_evidence_version']=EVIDENCE_VERSION
    from lol_coach.decision_grounding import VERSION
    bundle['frame']['task']['personal_grounding']=VERSION
    return refresh_identity(bundle)


def test_partner_distance_has_both_same_target_endpoints_and_reaches_model_input(lane):
    f=lane['frame']
    f['task']['team_coordination_trigger']['active']=True
    bundle=refresh_identity(lane)
    r=round_call(bundle,'review_personal_action',{})
    packet=compact_personal_receipt({'name':'review_personal_action','content':r},bundle['frame']['facts'],bundle['frame'])
    compare=packet['content']['decision_grounding']['relative_positions']['bottom_lane_follow']
    target=next(row for row in compare['targets'] if row['champion']=='KogMaw')
    assert target['self_to_target']['sampled_gap_world_units']==909
    assert target['partner_to_target']['sampled_gap_world_units']==1537
    assert compare['self_to_partner']['sampled_gap_world_units']==628
    for sample in (target['self_to_target'],target['partner_to_target']):
        assert len(sample['fact_refs'])==len(sample['sampled_at_seconds'])==2
        assert all(fid in f['facts'] for fid in sample['fact_refs'])
    assert '未来谁先碰到你仍未知' in compare['scope']


def test_unrelated_distant_or_stale_pairs_do_not_add_conversation(lane):
    f=lane['frame']
    assert not lane_follow_geometry(f,{})
    assert not lane_follow_geometry(f,{'self':(10,[0,0],'f1'),'ally':(8,[5,0],'f2'),'enemy':(10,[10,0],'f3')})
    assert not lane_follow_geometry(f,{'self':(10,[0,0],'f1'),'ally':(10,[3500,0],'f2'),'enemy':(10,[10,0],'f3')})


def test_contingent_follow_requires_a_named_shared_opponent(lane):
    frame=lane['frame']
    valid='只有大嘴实际进入W范围、本人技能栏亮着且凯特琳能跟上时，才考虑接控。'
    clarified=clarify_partner_target(frame,valid)
    assert clarified==valid.replace('凯特琳能跟上','你也看见凯特琳能对同一个目标大嘴出手')
    assert not grounding_errors({'objective':clarified},frame)
    for ambiguous in (valid.replace('大嘴','大嘴或塔姆'),valid.replace('大嘴','敌人'),
                      valid.replace('只有','现在'),valid.replace('凯特琳','塔姆')):
        assert clarify_partner_target(frame,ambiguous)==ambiguous


@pytest.mark.parametrize(('line','denied'),[
    ('此刻能接你第一手的是女警。',True),
    ('女警在你旁边，她肯定能接你的W。',True),
    ('如果你现在W大嘴，女警马上能跟上。',True),
    ('继续直走，最先能碰你的会是塔姆。',True),
    ('塔姆会第一个摸到你。',True),
    ('把侧翼威胁兑现成女警能跟上的夹角。',False),
    ('看到对面先占入口或女警改道，就绕回她能跟上的一侧。',False),
    ('女警更靠近你，可以先提醒她你打算控谁。',False),
    ('女警是否能接你的W，要看她对同一目标的距离。',False),
    ('如果看到女警已经对同一人出手，她就能接上你的W。',False),
    ('等女警走进能打到大嘴的位置，再考虑交W。',False),
    ('当心塔姆最先碰到你，他现在离你更近。',False),
    ('眼前较近的是塔姆，先留心他会不会贴上来。',False),
])
def test_future_contact_and_follow_are_observations_not_rankings(lane,line,denied):
    errors=grounding_errors({'objective':line},lane['frame'])
    assert bool([e for e in errors if '己方两人相距多远' in e['message'] or '当前采样只支持' in e['message']])==denied
