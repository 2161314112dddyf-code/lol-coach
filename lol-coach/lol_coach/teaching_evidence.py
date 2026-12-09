"""Check the meaning of a few observable coaching claims on newly bound frames."""
import re

EVIDENCE_VERSION = 'decision-evidence/v1'
_PLACE = r'(?:上路|中路|下路|[东西南北]段|[上下]半区|河道|野区)'
_METRES = re.compile(r'(?:[\d零一二两三四五六七八九十百千万]+(?:\.\d+)?)\s*(?:公里|千米|米)(?!粒)')
_BLOCKED = r'(?:不能操作|不能移动(?:施法)?|无法(?:操作|移动)|动不了|不能动)'
_SECTOR = r'(?:[东西南北]{1,2}侧|[上下]半区)'


def area_visibility_errors(path, text):
    """The personal frame exposes individual sightings and wards, not sector coverage."""
    errors = []
    for sentence in re.split(r'[。；;！？]', text):
        match = re.search(r'(?:进入|走进|深入)(?:没有(?:当前)?视野|全黑|完全无视野)的' + _SECTOR
                          + '|' + _SECTOR + r'(?:整片|整块|全部|全程)(?:都)?(?:无视野|没有视野|全黑)', sentence)
        if match and not re.search(r'若|如果|假设|看到|先确认|先核对|无法确认|不能确定|不一定|避免|不要|别',
                                   sentence[:match.start()]):
            errors.append(dict(path=path,message='当前回执能定位个别英雄或眼，缺少整片区域的视野覆盖。说明哪一段路还需看画面，或把缺视野写成换路条件。'))
        route = re.search(r'(?:走|沿|穿过)(?:同一条|这条|那条|这处|这个)?安全入口|(?:突进到|切到).{1,12}的必经一侧',
                          sentence)
        if route and not re.search(r'若|如果|是否|能否|无法|先看|先探|先确认|先核对|确认.{0,15}(?:有视野|无敌人)|'
                                   r'不要|不能|别', sentence[:route.start()]):
            errors.append(dict(path=path,message='本帧的几个位置不足以确定入口安全或敌方必经路线。'
                               '指出要先确认的入口视野、对手走向或己方退路。'))
    return errors


def hero_pattern(name):
    from .relative_positions import _NAMES
    return '(?:' + '|'.join(re.escape(n) for n in (name, *_NAMES.get(name, ()))) + ')'


def event_claim_errors(path, text, frame, geometry):
    errors = []
    for sentence in re.split(r'[。；;！？\n]', text):
        if (_METRES.search(sentence) and
                re.search(r'距|间隔|离|码|直线|位置|射程|米外|千米外|到他|到你', sentence)):
            errors.append(dict(path=path, message='地图坐标只给出游戏世界单位。请按码或世界单位解释这段间距。'))
        if re.search(r'灰屏\s*(?:或|或者|/)\s*(?:(?:状态|画面)显示)?' + _BLOCKED +
                     r'[^。；]{0,21}(?:等|等待)复活', sentence) and not re.search(
                         r'解控|控制解除|控制结束|分别|前者|后者|灰屏才|只在灰屏时', sentence):
            errors.append(dict(path=path, message='灰屏时等复活。活着但暂时不能操作时先判断控制或引导是否结束，分别给出能执行的下一步。'))
        command = geometry.get('command')
        if (command and command['gap'] == 0 and
                re.search(r'(?:移动包|移动指令|路径命令)(?:显示)?(?:仍在|正在|还在)(?:朝|向|往)[东南西北]{1,2}(?:推进|走|前进)', sentence)):
            errors.append(dict(path=path, message='最后一条指令起点与终点重合。它没有行进方向；当前仍在移动要有后续位置变化的证据。'))
        if (frame['decision']['at_seconds'] == 0 and
                re.search(r'(?:没看到|看不到|没见到|没有)(?:可见)?活?野怪就(?:换|转)(?:方向|边|去)', sentence)
                and not re.search(r'刷新后|出生后|已到刷新|已过刷新|核对刷新|入侵', text)):
            errors.append(dict(path=path, message='开局看不到野怪可能只是尚未出生。可先去首营，等到刷新时刻核对，或根据已见入侵改线。'))
        for vec in geometry.get('own_to_hero', []):
            who = hero_pattern(vec['champion'])
            if ((path.endswith('baseline_if_unchanged') or re.search(r'下一刻|接下来|将会|继续.{0,12}后撤', sentence))
                    and re.search(who + r'\s*(?:与|和)(?:本人|你)(?:的)?(?:采样起点)?(?:间距|距离)(?:会|将|一定|必然)?(?:维持|扩大|缩小|拉大)', sentence, re.I)
                    and not re.search(r'可能|能否|会不会|观察|核对|试图|目的|若.{0,9}(?:不动|停留|不追|停在)|'
                                      + who + r'.{0,8}(?:不动|停在|停留|不追|原地)', sentence, re.I)):
                errors.append(dict(path=path, message=f'要预测与 {vec["champion"]} 的下一刻间距，还取决于对方怎样走。可说明对方停在采样点的条件，或留给玩家观察。'))
        for death in geometry['public_deaths']:
            victim = hero_pattern(death['victim'])
            killer = hero_pattern(death['killer']) if death['killer'] else None
            # The frozen public feed has the two actors and a timestamp. A
            # champion's lane assignment or position *later* cannot locate it.
            event_at_place = (killer and re.search(_PLACE + r'(?:刚刚?|此前)?(?:有|发生了?)?\s*' + killer +
                              r'\s*(?:击杀|击败)(?:了)?\s*' + victim, sentence, re.I))
            victim_at_place = re.search(_PLACE + r'(?:刚刚?|刚才)?被(?:击杀|击败)的\s*' + victim, sentence, re.I)
            located = event_at_place or victim_at_place
            if (located and not re.search(
                    r'如果|假如|若|能否|无法确认|不能确定|不能说|并非|未证实|不代表', sentence[:located.start()])):
                errors.append(dict(path=path, message='这条公开播报只给出击杀双方和发生时刻。要把击杀放到某一路，需要事发时可定位的独立证据。'))
            if (frame['decision']['at_seconds'] - death['at'] <= 5
                    and re.search(victim + r'\s*(?:能否|能不能|先|已经|还能|来)(?:给控|跟控|接控|开团|补伤害)', sentence, re.I)
                    and not re.search(r'复活|复生|重新到场|先别等|不要指望|不要等|不能指望', sentence)):
                errors.append(dict(path=path, message=f'{death["victim"]} 刚有阵亡播报。把他列为出手人前，先等复活并确认重新到场。'))
    return errors


def switch_errors(answer, frame):
    """An explicit change-to instruction cannot negate a mandatory precondition."""
    rec = answer.get('recommendation') or {}
    options = {opt['id']: opt for opt in answer.get('options', []) if isinstance(opt, dict) and 'id' in opt}
    errors = []
    for index, signal in enumerate(rec.get('switch_conditions', [])):
        for key, option in options.items():
            if not re.search(r'(?:改为|切换到|改走|改选|改)\s*' + re.escape(key) + r'(?![A-Za-z0-9_])', signal):
                continue
            for h in frame['lineup']:
                if h['relation'] != 'enemy':
                    continue
                who = hero_pattern(h['champion'])
                if not re.search(who + r'\s*(?:在[^，,；。]{0,6})?(?:重新)?(?:出现|露面|现身)', signal, re.I):
                    continue
                for condition in option.get('preconditions', []):
                    # In "看不到甲，且乙没有先手或前压" only the second requirement has alternatives.
                    parts = re.split(r'(?:，|,)?\s*(?:并且|而且|且)', condition)
                    if any('或' not in part and re.search(r'(?:看不到|看不见|未见|没看到)\s*' + who, part, re.I)
                           for part in parts):
                        errors.append(dict(path=f'$.recommendation.switch_conditions[{index}]',
                            message=f'看到 {h["champion"]} 时，这个备选却要求看不到他。请给此刻能执行的动作，或修改备选的前提。'))
                        break
    return errors
