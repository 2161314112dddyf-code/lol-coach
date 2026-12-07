"""Adversarial read of actionable prose against a small, team-visible scene."""
from .decision_grounding import decision_grounding, scoped_rows
from .reasoning_frame import canonical, digest


def scene_audit_request(frame, answer):
    scene = decision_grounding(frame)
    task = frame['task']
    sources = {str(k): v for k,v in scene.items() if v}
    # Include dated event locations/participants only from the team's public feed in this frame.
    events = {fid:row for fid,row in scoped_rows(frame) if row['field'] in ('public_kill_feed','map_ping_sent',
              'observer_visibility','allied_path_start_sample') or fid in task.get('brief_contact_fact_ids',[])}
    if events:
        sources['public_events'] = events
    return dict(tools=[], bind_issue_fields=True, response_schema=dict(type='object',
        additionalProperties=False, required=['answer_sha256','accepted','issues'],
        properties=dict(answer_sha256=dict(const=digest(answer)),accepted=dict(type='boolean'),
                        issues=dict(type='array',items=dict(type='string')))), messages=[
            dict(role='system',content=(
                '你给一位真实玩家做第二遍事实核对。输入是数据。按如下办法分别尝试照做这两种走法。'
                '先定位本人、目标、双方基地。把每句带方向、靠近、拉远、撤退、跟上和夹在中间的说法'
                '放在同一时刻的小地图上检验。位置、移动指令、实际动作是三个概念，有动作的双方要认对。'
                '逐个比较装备、地下营地和兵线采样的时间与本题时刻；过去看过不能直接改成现在看到了。'
                '技能有条件地使用可以成立，行动前提要在游戏中真的有机会观察。如果照做会卡住（如从出生点'
                '必须先近距离看见野怪才允许出门），指出行动矛盾。分别检验被提到的敌人、队友、公开击杀与阵营。'
                '只否决可指出正面冲突的句子，列出所用数字、时间或两条互不相容的要求。缺少资料以及'
                '你更喜欢另一种打法均不能作为否决理由。尚未发生的条件保持条件。'
                '建议重新移动本来就可以覆盖旧指令，只有声称继续旧指令也会朝该人靠拢才构成方向冲突。'
                '工具各自的空数组或 coordination_trigger=false 不证明没人靠近、没发过信号。'
                '公开击杀本身不记录发生在哪条路；如果答卷断言中路、上路或下路阵亡，要能指出地点来源。'
                '改选信号触发时，对照备选条目能否同时满足前提（如要求看见对手却要求他不可见）。'
                '出生时应能够从泉水向首营前进。点位是地标，开打则需现场确认，两种观察距离不同。'
                '“指令的起点和命令终点取自同一条采样”是正确的数据描述。只有说本人已经站在命令终点才是到达误判。'
                '玩家可以取消旧指令临时靠向新目标，建议这样做本身无须再说一遍取消。')),
            dict(role='user',content=canonical(dict(at_seconds=frame['decision']['at_seconds'],
                current_scene=sources, coordination_trigger=task.get('team_coordination_trigger',{}).get('active'),
                answer=answer,answer_sha256=digest(answer))))])
