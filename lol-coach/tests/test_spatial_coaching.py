from copy import deepcopy

from lol_coach.spatial_coaching import spatial_dialogue_view


def test_distance_evidence_uses_latest_visible_sample_and_own_ping():
    def fact(actor, field, seen, **value):
        return dict(entity_id=actor, field=field, observed_at_seconds=seen, value=value)

    decision = dict(at_seconds=10, observer_team_id=200, player_entity_id='p')
    lineup = [dict(entity_id=e, relation=r, champion=c) for e,r,c in (
        ('p','ally','Pantheon'), ('a','ally','Nautilus'), ('e','enemy','Jhin'), ('u','enemy','Amumu'))]
    visible = dict(team_id=200, visible=True, last_observed_position={'xz':[6,8], 'sampled_at':8.5})
    facts = dict(p1=fact('p','allied_path_start_sample',8,xz=[1,0]),
                 p2=fact('p','allied_path_start_sample',9,xz=[0,0]),
                 a1=fact('a','allied_path_start_sample',9,xz=[3,4]),
                 e1=fact('entity:e','observer_visibility',9,**visible),
                 u1=fact('entity:u','observer_visibility',7,**visible),
                 u2=fact('entity:u','observer_visibility',9,visible=False,team_id=200),
                 kill=fact('a','public_kill_feed',8,killer_entity_id='e',victim_entity_id='a'),
                 ping=fact('p','map_ping_sent',9,known_as='own_sent',kind='retreat',
                           marker_region=dict(xz_rounded_to_100=[0,100],observed_through_seconds=9.5)),
                 future=fact('p','map_ping_sent',11,known_as='own_sent',kind='all_in'),
                 other_ping=fact('a','map_ping_sent',10,known_as='own_sent',kind='assist_me'))
    packet = dict(decision=decision, lineup=lineup, facts=facts)
    original = deepcopy(packet)
    out = spatial_dialogue_view(packet)
    c = out['spatial_context']
    assert packet == original and 'xz' not in str(out)
    assert c['latest_own_ping']['kind'] == 'retreat'
    assert c['latest_public_kill']['killer'] == 'Jhin'
    assert c['samples']['Jhin (enemy e)'] == dict(fact_id='e1', age_s=1.5)
    assert c['samples']['Pantheon (self p)']['fact_id'] == 'p2'
    assert 'Amumu (enemy u)' not in c['samples']
    assert c['straight_line_from_to']['Pantheon (self p)']['Jhin (enemy e)'] == 10
    assert c['straight_line_from_to']['Nautilus (ally a)']['Jhin (enemy e)'] == 5
    assert c['straight_line_from_to']['Pantheon (self p)']['ping_marker'] == 100
    facts['ping']['value']['marker_region']['observed_through_seconds'] = 11
    assert 'ping_marker' not in spatial_dialogue_view(packet)['spatial_context']['samples']


def test_life_evidence_requires_a_report_available_to_the_team_and_keeps_each_victim():
    decision = dict(at_seconds=10, observer_team_id=200, player_entity_id='p')
    lineup = [dict(entity_id=k, relation='ally', champion=v) for k, v in
              [('p', 'Pantheon'), ('a', 'Nautilus'), ('b', 'Ezreal')]]
    def kill(victim, seen, available, team=200):
        return dict(entity_id=victim, field='public_kill_feed', observed_at_seconds=seen,
                    available_at_seconds=available, value=dict(victim_entity_id=victim, observer_team_id=team))
    facts = dict(a=kill('a', 7, 8), b=kill('b', 8, 9), late=kill('p', 9, 11), opposing=kill('p', 7, 8, 100))
    packet = dict(decision=decision, lineup=lineup, facts=facts)
    def life():
        return spatial_dialogue_view(packet, include_life_evidence=True)['spatial_context']['life_evidence']
    assert life()['self_sample'] is None
    assert {r['fact_id'] for r in life()['reported_allied_deaths']} == {'a', 'b'}
    facts['self'] = dict(entity_id='p', field='personal_client_state', observed_at_seconds=10,
                         value=dict(is_dead=False))
    assert life()['self_sample'] == dict(age_s=0, fact_id='self', is_dead=False)
