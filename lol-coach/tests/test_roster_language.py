import json

from lol_coach.roster_language import PROFILE, roster_findings


def test_chinese_and_english_observations_are_bound_to_the_whole_roster():
    frame={'decision':{'build':'16.22.836.1077'},'lineup':[{'champion':name} for name in
           ('Aatrox','Jayce','TwistedFate','Caitlyn','Pantheon','Yone','MasterYi','Katarina','KogMaw','TahmKench')]}
    def check(text):
        return roster_findings(frame,{'line':{'field':'$.objective','text':text}})
    assert '亚索' in check('易、亚索在东侧。')['$.objective']
    assert check('Yasuo已经露头。')
    assert not check('易、永恩在东侧。')
    assert not check('例如换成亚索在东侧，你就要问风墙是否可用。')
    assert not check('玩家名叫MyYasuo在东侧。')
    frame['lineup']=frame['lineup'][:-1]
    assert not check('亚索在东侧。')


def test_fixed_catalog_tracks_the_source_and_distinguishes_the_two_names():
    data=json.loads(PROFILE.read_bytes())
    assert data['version']=='16.22.1'
    assert data['sha256']=='0847fa2b0759b44aecdf52f1b16d84fdeba0e744da2ace92bf31646bb8022961'
    assert len(data['names'])==173
    assert data['names']['Yasuo']==['疾风剑豪','亚索']
    assert data['names']['Yone']==['封魔剑魂','永恩']
