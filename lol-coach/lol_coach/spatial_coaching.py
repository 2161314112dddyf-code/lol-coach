"""Evidence and wording rules shared by personal replay coaching prompts."""
from math import dist, isfinite

CONTROL_COACHING = (
    '先核对本人和要接应的队友是否还有操作机会，逐人看已经收到的阵亡播报。'
    '阵亡前的位置、墓地附近的新坐标、停步和旧信号都不能证明英雄能动或已经复活。'
    '刚交战又缺少存活证据时，用玩家能直接确认的条件分开讲：灰屏先报点，仍能操作再给走法。'
    '不能拿后来的播报冒充此刻已知，也不能用位置推算精确复活时间。'
)

SPATIAL_COACHING = (
    '用英雄名、目标和相对方向讲走法，让玩家看得懂；把原始坐标留给工具。'
    '比较距离要说明谁到谁，用同一目标和各自的采样时刻。'
    '命名草丛或地形、断言可通行、技能或普攻能到，必须有对应地图或射程证据。'
    '静态射程还要结合施法者、目标位置及技能就绪；缺项就告诉玩家等谁走到哪里、看到什么再出手。'
    '指令终点和协助标点只能作候选，队友到场、控制命中和伤害跟进都要分别核对。'
    '先用最新本人信号和已收到的击杀播报判断原计划是否还成立。'
    '口播直接说朝谁靠、和谁一起撤或要等谁走近，不报坐标或串报距离；'
    '有地形证据才说具体草丛、塔后或方位。别替队友承诺能跟，别保证击杀或脱身。'
)


def _without_coordinates(value):
    if isinstance(value, dict):
        return {k: _without_coordinates(v) for k, v in value.items()
                if 'xz' not in k.split('_') and k not in ('xy', 'xyz')}
    if isinstance(value, list):
        return [_without_coordinates(v) for v in value]
    return value


def _point(value):
    return (isinstance(value, (tuple, list)) and len(value) == 2
            and all(type(n) in (int, float) and isfinite(n) for n in value))


def spatial_context(packet, *, include_life_evidence=False):
    """Present only straight-line separations between timestamped team observations."""
    d = packet['decision']
    at, team, own = d['at_seconds'], d['observer_team_id'], d['player_entity_id']
    heroes = {h['entity_id']: h for h in packet['lineup']}
    samples, latest = {}, {}
    deaths = {}
    self_life = None
    for fid, fact in packet['facts'].items():
        seen = fact['observed_at_seconds']
        if not 0 <= seen <= fact.get('available_at_seconds', seen) <= at:
            continue
        field = fact['field']
        actor = fact['entity_id'].removeprefix('entity:')
        val = fact['value']
        if not isinstance(val, dict) or val.get('observer_team_id', team) != team:
            continue
        if include_life_evidence:
            if (field == 'personal_client_state' and actor == own and type(val.get('is_dead')) is bool
                    and (self_life is None or seen > self_life[0])):
                self_life = (seen, fid, val['is_dead'])
            if field == 'public_kill_feed':
                victim = val.get('victim_entity_id')
                if victim in heroes and heroes[victim]['relation'] == 'ally' and (
                        victim not in deaths or seen > deaths[victim][0]):
                    deaths[victim] = (seen, fid)
        if field == 'map_ping_sent' and actor == own and val.get('known_as') == 'own_sent':
            kind = 'own_ping'
        elif field == 'public_kill_feed':
            kind = 'public_kill'
        elif field == 'observer_visibility' and val.get('team_id') == team and heroes.get(actor, {}).get('relation') == 'enemy':
            kind = ('enemy', actor)
        elif field == 'allied_path_start_sample' and heroes.get(actor, {}).get('relation') == 'ally':
            kind = ('ally', actor)
        else:
            continue
        if kind not in latest or latest[kind][0] < seen:
            latest[kind] = (seen, fid, val)

    context = {'basis':'不同英雄最近采样间的直线距离，单位码。不能据此确定地形、可达路线、普攻或技能命中。'}
    if include_life_evidence:
        context['life_evidence'] = {
            'self_sample': None if self_life is None else dict(
                age_s=round(at-self_life[0], 2), fact_id=self_life[1], is_dead=self_life[2]),
            'reported_allied_deaths': [
                dict(champion=heroes[victim]['champion'], entity_id=victim, fact_id=fid, age_s=round(at-seen, 2))
                for victim, (seen, fid) in sorted(deaths.items())],
            'scope': '本人存活只对应状态采样时刻；阵亡播报记录发生过的击杀。位置、停步或路径不证明现在能操作或已经复活。'}
    if 'own_ping' in latest:
        when, fid, ping = latest['own_ping']
        context['latest_own_ping'] = dict(kind=ping['kind'], age_s=round(at-when, 2), fact_id=fid)
        marker = ping.get('marker_region') or {}
        if when <= marker.get('observed_through_seconds', when) <= at and _point(marker.get('xz_rounded_to_100')):
            samples['ping_marker'] = (fid, marker.get('observed_through_seconds', when), marker['xz_rounded_to_100'])
    if 'public_kill' in latest:
        when, fid, event = latest['public_kill']
        killer = heroes.get(event.get('killer_entity_id'), {}).get('champion')
        victim = heroes.get(event.get('victim_entity_id'), {}).get('champion')
        context['latest_public_kill'] = dict(killer=killer, victim=victim, age_s=round(at-when, 2), fact_id=fid)

    for actor, hero in heroes.items():
        relation = hero['relation']
        if (relation, actor) not in latest:
            continue
        when, fid, val = latest[relation, actor]
        if relation == 'ally':
            xz = val.get('xz')
        else:
            pos = val.get('last_observed_position') or {}
            if val.get('visible') is not True:
                continue
            xz, when = pos.get('xz'), pos.get('sampled_at')
        if isinstance(when, (int, float)) and 0 <= when <= at and _point(xz):
            samples[actor] = (fid, when, xz)
    def label(actor):
        if actor == 'ping_marker':
            return 'ping_marker'
        return heroes[actor]['champion'] + ' (' + ('self' if actor == own else heroes[actor]['relation']) + ' ' + actor + ')'
    context['samples'] = {label(a): dict(fact_id=fid, age_s=round(at-when, 2))
                          for a, (fid,when,_) in samples.items()}
    context['straight_line_from_to'] = {
        label(a): {label(b): round(dist(point, other)) for b, (_,_,other) in samples.items()
                   if b != a and (a == own or b == 'ping_marker' or heroes[b]['relation'] == 'enemy')}
        for a, (_,_,point) in samples.items() if a in heroes and heroes[a]['relation'] == 'ally'
    }
    return context


def spatial_dialogue_view(packet, *, include_life_evidence=False):
    return {**_without_coordinates(packet),
            'spatial_context':spatial_context(packet, include_life_evidence=include_life_evidence)}
