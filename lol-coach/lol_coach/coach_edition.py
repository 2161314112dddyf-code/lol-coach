"""Coach edition: re-teach a sealed, verified course as a clearer player lesson.

The sealed course already holds the facts and advice that passed the project's checks.
This module adds no game facts.  For each stop it asks a writer model to re-teach the
stop with a clear call, reasons, if-then branches, a matchup note grounded in the
champion kit data, and a verdict on what the player actually did in the review window.
Every rewrite is then checked twice:

* by program: every number must already appear in the stop's inputs, English champion
  ids are refused, required parts must be present;
* by a second, independent model pass that compares the rewrite with the same inputs.

A whole-game diagnosis chapter is built last from the accepted stops only.

The default course pipeline is untouched; this edition is an opt-in extra product.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

NICKNAMES = {
    'Pantheon': '潘森', 'Caitlyn': '女警', 'KogMaw': '大嘴', 'TahmKench': '塔姆',
    'TwistedFate': '卡牌', 'Aatrox': '剑魔', 'Jayce': '杰斯', 'Yone': '永恩',
    'MasterYi': '剑圣', 'Katarina': '卡特',
}
ROLE_ZH = {'TOP': '上单', 'JUNGLE': '打野', 'MIDDLE': '中单', 'BOTTOM': '射手', 'UTILITY': '辅助'}

HABITS = ['离开射手身边', '信息不足时深入', '技能交得过早', '留技能过久错过机会', '视野与河道信息',
          '支援与游走时机', '团战站位与进场', '回城与节奏', '对线换血与站位', '其他']
VERDICTS = ['做得对', '可以更好', '有问题', '无法判断']

# Distance bands in game units, used to talk about distance the way a player sees it.
BANDS = [(350, '贴身'), (700, '一个技能距离内'), (1300, '同一个屏幕内'), (2500, '屏幕外不远'),
         (math.inf, '很远（半张地图量级）')]

NUMBER = re.compile(r'\d+(?:\.\d+)?')
LATIN_CHAMPION = re.compile(r'(?<![A-Za-z])(' + '|'.join(sorted(NICKNAMES, key=len, reverse=True)) + r')(?![A-Za-z])',
                            re.I)

ANSWER_FIELDS = ('objective', 'immediate_action', 'open_questions')
OPENING_SECONDS = 90
WALK_SPEED = 550  # faster than a support walks at this stage of the game
RECALL_GAP = (7.5, 9.0)  # seconds without commands before reappearing in the fountain
ULT_GAP = (1.5, 3.0)
PANTHEON_ULT_RANGE = 5500
JUMP_UNITS, JUMP_SPEED = 1500, 1000  # game units; walking never covers this in one sample gap


def band(units):
    for limit, name in BANDS:
        if units <= limit:
            return name
    return BANDS[-1][1]


def compass(dx, dz):
    """Map direction with +x east and +z north, as the course text uses."""
    if abs(dx) < 1 and abs(dz) < 1:
        return '原地'
    angle = math.degrees(math.atan2(dz, dx)) % 360
    names = ['东', '东北', '北', '西北', '西', '西南', '南', '东南']
    return names[int(((angle + 22.5) % 360) // 45)]


def localise(text):
    """Replace English champion ids that leaked into course text with player nicknames."""
    return LATIN_CHAMPION.sub(lambda m: next(v for k, v in NICKNAMES.items() if k.lower() == m[1].lower()),
                              text) if isinstance(text, str) else text


def _localise_tree(value):
    if isinstance(value, dict):
        return {k: _localise_tree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_localise_tree(v) for v in value]
    return localise(value)


def _clock(seconds):
    seconds = max(0, int(round(seconds)))
    return f'{seconds // 60}:{seconds % 60:02d}'


def classify_jump(gap, units, home, champion=None):
    """Read a position jump from timing alone; the replay adapter has no death or recall event.

    Recall channels 8 seconds with no move commands, so its gap is about 8 seconds. A longer silent
    gap that ends in the fountain fits waiting to respawn. Pantheon's ultimate lands after a short
    channel within its range. Anything else stays unexplained.
    """
    if home and RECALL_GAP[0] <= gap <= RECALL_GAP[1]:
        return '很可能是回城（回城读条约8秒，期间没有操作记录，间隔与之相符）'
    if home and gap > RECALL_GAP[1]:
        return '很可能是阵亡后在泉水复活（无记录的间隔比回城读条长）'
    if not home and champion == 'Pantheon' and ULT_GAP[0] <= gap <= ULT_GAP[1] and units <= PANTHEON_ULT_RANGE:
        return '很可能是潘森大招落地（短暂读条后远距离落下，距离在大招范围内）'
    return '原因无法判断（可能是传送、阵亡复活或记录异常），不要据此点评'


def execution_summary(execution, player_id, fountain=(394, 462), champion=None):
    """Compact, player-facing account of what the replay shows after the stop."""
    if not execution:
        return None
    rows = sorted(execution['actual'].values(), key=lambda r: r['at'])
    own = [r for r in rows if r['kind'] == 'own_position_and_command']
    out = {'窗口': f"{_clock(execution['decision_at'])} 到 {_clock(execution['observed_through'])}"}
    if own:
        first, last = own[0]['observed_xz'], own[-1]['observed_xz']
        dx, dz = last[0] - first[0], last[1] - first[1]
        moved = round(math.hypot(dx, dz))
        out['本人移动'] = (f'从 {_clock(own[0]["at"])} 到 {_clock(own[-1]["at"])}，起止两点直线约{moved}码'
                       f'（{band(moved)}），总体朝{compass(dx, dz)}')
        heads = [r['command_xz'][-1] for r in own if r.get('command_xz')]
        if heads:
            ex, ez = heads[0][0] - first[0], heads[0][1] - first[1]
            way = compass(ex, ez)
            out['第一条点地指令'] = '点在脚下（相当于停下）' if way == '原地' else f'朝{way}'
        jumps = []
        for a, b in zip(own, own[1:]):
            d, dt = math.dist(a['observed_xz'], b['observed_xz']), b['at'] - a['at']
            home = math.dist(b['observed_xz'], fountain) < 1500
            speed = d / max(dt, 1e-3)
            # A silent gap that ends in the fountain can average under JUMP_SPEED (a long respawn wait).
            if d > JUMP_UNITS and (speed > JUMP_SPEED or home and dt >= RECALL_GAP[0] and speed > WALK_SPEED):
                jumps.append(f'{_clock(a["at"])} 后约{round(dt)}秒内位置跳动约{round(d)}码'
                             f'{"，落点在己方泉水" if home else ""}：{classify_jump(dt, d, home, champion)}')
        if jumps:
            out['位置跳变'] = jumps
    seen = [r for r in rows if r['kind'] == 'nearby_opponent_seen_by_team']
    if seen:
        lines = []
        for r in seen:
            d = round(r['distance_world_units'])
            lines.append(f"{_clock(r['at'])} 队伍看到{NICKNAMES.get(r['champion'], r['champion'])}，"
                         f"距你约{d}码（{band(d)}）")
        out['附近出现的对手'] = lines
    pings = [r for r in rows if r['kind'] == 'map_ping_sent' and r.get('actor_id') == player_id]
    if pings:
        names = {'enemy_missing': '敌人消失', 'on_my_way': '正在路上', 'assist_me': '请求协助',
                 'danger': '危险', 'retreat': '撤退', 'enemy_vision': '敌方视野', 'push': '推进'}
        out['你发的信号'] = [f"{_clock(r['at'])} {names.get(r['ping_kind'], r['ping_kind'])}" for r in pings]
    if execution['decision_at'] < OPENING_SECONDS:
        out['开局说明'] = '开局阶段从泉水走向分路是正常移动，长距离位移本身不说明脱节'
    out['回放不能证明'] = '技能是否命中、你的意图、队友是否注意到、如果换一种做法会怎样'
    return out


def kit_table(external_champions, roster):
    """Ability names, ranges and cooldowns from the pinned Data Dragon snapshot."""
    table = {}
    for row in roster:
        cid = row['champion']
        data = external_champions.get(cid)
        if not data:
            continue
        spells = {}
        for slot in ('Q', 'W', 'E', 'R'):
            s = data['abilities'].get(slot) or {}
            rng = s.get('range_by_rank') or []
            cds = s.get('cooldown_by_rank') or []
            spells[slot] = {
                '名称': s.get('name'),
                '射程': rng[0] if rng and len(set(rng)) == 1 else (f'{rng[0]}~{rng[-1]}' if rng else None),
                '冷却（1级到满级，秒）': f'{cds[0]}~{cds[-1]}' if cds else None,
                '说明': re.sub(r'<[^>]+>', '', s.get('description') or '')[:160],
            }
        p = data['abilities'].get('passive') or {}
        table[NICKNAMES.get(cid, cid)] = {
            '阵营': '己方' if row['team_id'] == 100 else '敌方',
            '位置': ROLE_ZH.get(row['assigned_role'], row['assigned_role']),
            '被动': {'名称': p.get('name'), '说明': re.sub(r'<[^>]+>', '', p.get('description') or '')[:160]},
            '技能': spells,
        }
    return table


@dataclass
class Stop:
    step: int
    clock: str
    lesson: dict
    review: dict
    sealed: dict
    executed: dict | None
    own_state: dict | None = None

    def source(self):
        out = {'停点': self.step, '时刻': self.clock, '封存时的建议': self.lesson,
               '封存时的补充': self.sealed, '事后讲评原稿': self.review, '回放里的实际动作': self.executed}
        if self.own_state:
            out['你自己的状态'] = self.own_state
        return _localise_tree(out)


OWN_STATE_FILE = 'native_replay_liveclient_allplayers_self.json'
RECENT_STATE = 120   # a level sample older than this is not "your level now"
RECENT_RESPAWN = 90  # a respawn this recent still shapes the stop


def own_state_samples(root, replay_sha256, entity, team):
    """The player's own level/death samples taken in the native replay client (lol_coach.player_state).

    Only the reviewed player's own row is read; every sample must still carry its original checksum.
    """
    from .player_state import valid_status
    from .reasoning_frame import digest
    path = Path(root) / replay_sha256 / entity / OWN_STATE_FILE
    if not path.is_file():
        return []
    receipt = json.loads(path.read_text(encoding='utf-8'))
    if (receipt.get('schema') != 'own-replay-state/v1' or receipt.get('source_sha256') != replay_sha256
            or receipt.get('entity_id') != entity or receipt.get('team_id') != team):
        raise ValueError('本人状态采样与这局回放或本人不符。')
    samples = []
    for row in receipt['samples']:
        source = 'native_replay_liveclient_allplayers_self'
        if (row.get('source') != source or not valid_status(source, row['value'])
                or row['sha256'] != digest(dict(replay=replay_sha256, team=team, entity=entity,
                                               time=row['time'], value=row['value']))):
            raise ValueError('本人状态采样校验失败。')
        samples.append((row['time'], row['value']))
    return sorted(samples, key=lambda r: r[0])


def own_deaths(samples):
    """(died_after, died_by, respawn_at) for each alive→dead pair of consecutive samples."""
    out = []
    for (t0, v0), (t1, v1) in zip(samples, samples[1:]):
        if not v0['is_dead'] and v1['is_dead']:
            out.append((t0, t1, t1 + v1['respawn_timer_seconds']))
    return out


def own_state_notes(samples, at, until):
    """What the samples say about this stop: known at the pause, and what happened before the next stop."""
    if not samples:
        return None
    notes = {}
    before = [(t, v) for t, v in samples if t <= at]
    if before and at - before[-1][0] <= RECENT_STATE and not (
            before[-1][1]['is_dead'] and before[-1][0] + before[-1][1]['respawn_timer_seconds'] <= at):
        t, v = before[-1]
        notes['暂停前最近一次'] = (f'{_clock(t)} 你 {v["level"]} 级' +
                               (f'，正在等复活，剩约 {v["respawn_timer_seconds"]:.0f} 秒' if v['is_dead'] else '，活着'))
    for died_after, died_by, respawn in own_deaths(samples):
        if respawn <= at and at - respawn <= RECENT_RESPAWN:
            notes['刚复活'] = (f'{_clock(died_after)} 时你还活着，{_clock(died_by)} 时已阵亡；'
                            f'按剩余复活时间推算约 {_clock(respawn)} 在泉水复活，这一停是复活后从泉水往回走')
        elif at < died_by and died_after < until:
            notes['这一停之后阵亡'] = (f'{_clock(died_after)} 时你还活着，{_clock(died_by)} 时已阵亡（这是确实的本人状态，不是推测）；'
                                 f'约 {_clock(respawn)} 复活。下一停之前就发生了，这一停的选择要按“有没有把自己带向这次阵亡”来评')
    later = [(t, v) for t, v in samples if at < t < until and not v['is_dead']]
    if later:
        t, v = later[0]
        notes['这一停之后的采样'] = f'{_clock(t)} 你 {v["level"]} 级，活着'
    if notes:
        notes['来源'] = '原生回放客户端在固定时刻读到的你本人的等级与阵亡状态，只有少数时刻，采样之间的情况未知'
    return notes or None


def load_course(session, external_champions, own_state_root=None):
    session = Path(session)
    header = json.loads((session / 'session-header.json').read_text(encoding='utf-8'))
    lessons = json.loads((session / 'player-review.lessons.json').read_text(encoding='utf-8'))
    subject = header['verified_subject']
    stops = []
    for ch in lessons['chapters']:
        folder = session / f"{ch['step']:02d}"
        answer = json.loads((folder / 'answer.json').read_text(encoding='utf-8'))
        sealed = {k: answer[k] for k in ANSWER_FIELDS if answer.get(k)}
        rec = answer.get('recommendation') or {}
        if rec.get('why'):
            sealed['推荐理由'] = rec['why']
        for key, part in (('continuation', 'reason'), ('team_coordination', 'known_information'),
                          ('lane_plan', 'if_open'), ('lane_plan', 'if_denied'),
                          ('macro_round', 'opponent_reply')):
            value = (answer.get(key) or {}).get(part)
            if value:
                sealed[f'{key}.{part}'] = value
        exe_path = folder / 'execution.json'
        execution = json.loads(exe_path.read_text(encoding='utf-8')) if exe_path.exists() else None
        summary = (execution_summary(execution, execution['player_entity_id'],
                                     champion=header['verified_subject']['local_champion']) if execution else None)
        bundle = json.loads((folder / 'bundle.json').read_text(encoding='utf-8'))
        stops.append(Stop(ch['step'], ch['clock'], ch['lesson'], ch['review'], sealed, summary))
        stops[-1].at = bundle['frame']['decision']['at_seconds']
        stops[-1].entity = bundle['frame']['decision']['player_entity_id']
    if own_state_root is not None:
        samples = own_state_samples(own_state_root, subject['replay_sha256'], stops[0].entity,
                                    subject['local_team_id']) if stops else []
        for here, after in zip(stops, stops[1:] + [None]):
            here.own_state = own_state_notes(samples, here.at, after.at if after else math.inf)
    roster = subject['roster']
    lineup = [{'英雄': NICKNAMES.get(r['champion'], r['champion']),
               '阵营': '己方' if r['team_id'] == subject['local_team_id'] else '敌方',
               '位置': ROLE_ZH.get(r['assigned_role'], r['assigned_role'])} for r in roster]
    markers = [subject['match_id'], subject['replay_sha256'], subject['log_sha256']]
    return dict(stops=stops, lineup=lineup, kits=kit_table(external_champions, roster),
                markers=markers, local_champion=NICKNAMES.get(subject['local_champion'], subject['local_champion']),
                edition_sha256=lessons.get('edition_sha256'))


# ----------------------------------------------------------------------------- checks

def numbers_in(value):
    return set(NUMBER.findall(json.dumps(value, ensure_ascii=False)))


def chapter_text(chapter):
    parts = [chapter['title'], chapter['situation'], chapter['call'], *chapter['why'],
             chapter['matchup_note'], *(f"{r['see']} {r['do']}" for r in chapter['if_then']),
             chapter['next_look'], *chapter.get('plan_ahead', ()), chapter.get('common_mistake', ''),
             *(chapter.get('attack_window') or {}).values(),
             chapter['limits']]
    review = chapter.get('review')
    if review:
        parts += [review['what_you_did'], review['verdict'], review['takeaway']]
    return '\n'.join(p for p in parts if p)


def program_check(chapter, allowed_numbers, *, has_review):
    problems = []
    text = chapter_text(chapter)
    stray = sorted(set(NUMBER.findall(text)) - allowed_numbers, key=lambda s: (len(s), s))
    if stray:
        problems.append(f'这些数字不在本停输入里，不能出现：{"、".join(stray)}。距离改用远近说法。')
    latin = sorted({m.group(1) for m in LATIN_CHAMPION.finditer(text)})
    if latin:
        problems.append(f'不要用英文英雄名：{"、".join(latin)}，改用中文简称。')
    if has_review and not chapter.get('review'):
        problems.append('本停有事后证据，review 不能为空。')
    if not has_review and chapter.get('review'):
        problems.append('本停没有事后证据，review 必须为 null。')
    if len(re.findall(r'[一-鿿]', text)) < 600:
        problems.append('正文太短：需要把局面、理由、计划、对位和点评讲透，汉字不少于900。')
    return problems


# ----------------------------------------------------------------------------- prompts

CHAPTER_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['title', 'situation', 'call', 'why', 'matchup_note', 'if_then', 'next_look', 'plan_ahead',
                 'common_mistake', 'attack_window', 'review', 'limits', 'habit_tags'],
    'properties': {
        'title': {'type': 'string', 'minLength': 4, 'maxLength': 24},
        'situation': {'type': 'string', 'minLength': 30},
        'call': {'type': 'string', 'minLength': 10},
        'why': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {'type': 'string', 'minLength': 10}},
        'matchup_note': {'type': 'string'},
        'if_then': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['see', 'do'],
            'properties': {'see': {'type': 'string', 'minLength': 2}, 'do': {'type': 'string', 'minLength': 2}}}},
        'next_look': {'type': 'string', 'minLength': 6},
        'plan_ahead': {'type': 'array', 'minItems': 2, 'maxItems': 3, 'items': {'type': 'string', 'minLength': 10}},
        'common_mistake': {'type': 'string', 'minLength': 20},
        'attack_window': {'type': 'object', 'additionalProperties': False,
                          'required': ['verdict', 'when', 'how', 'risk'],
                          'properties': {'verdict': {'enum': ['可以打', '有条件可以打', '这一停不该打']},
                                         'when': {'type': 'string', 'minLength': 8},
                                         'how': {'type': 'string', 'minLength': 8},
                                         'risk': {'type': 'string', 'minLength': 8}}},
        'review': {'anyOf': [{'type': 'null'}, {
            'type': 'object', 'additionalProperties': False,
            'required': ['what_you_did', 'verdict_label', 'verdict', 'takeaway'],
            'properties': {'what_you_did': {'type': 'string', 'minLength': 10},
                           'verdict_label': {'enum': VERDICTS},
                           'verdict': {'type': 'string', 'minLength': 10},
                           'takeaway': {'type': 'string', 'minLength': 8}}}]},
        'limits': {'type': 'string', 'minLength': 6},
        'habit_tags': {'type': 'array', 'minItems': 1, 'maxItems': 2, 'items': {'enum': HABITS}},
    },
}

WRITER = f"""你是一位高分段英雄联盟教练，给一位高分段玩家讲他自己这局辅助潘森的复盘。输入是某一个暂停点经过程序核对的材料：
封存时的建议（当时就写好的判断）、封存时的补充（推荐理由、待确认问题等）、事后讲评原稿、回放里的实际动作摘要、双方阵容和本版本技能资料。
你的任务是把这一停重新讲好：结论先行、讲清为什么、讲对位、给出明确的变招，并点评他实际怎么做的。

事实规则（违反就会被程序退回）：
1. 只用输入里有的事实。生命值、等级、技能是否已交、击杀、金钱、补刀、装备、敌方兵线这些输入里没有的，一律不能当成事实写；需要时写成“要看/先确认”的动作。
2. 你写的每一个阿拉伯数字都必须原样出现在输入里（时刻、码数、技能射程和冷却等）。不要做加减换算，不要编新数字。
3. 距离优先用远近说法：贴身、一个技能距离内、同一个屏幕内、屏幕外不远、很远。整章最多保留两个码数。
4. 英雄一律用中文简称：潘森、女警、大嘴、塔姆、卡牌、剑魔、杰斯、永恩、剑圣、卡特。不要写英文名。
5. 方向（东南西北）必须与输入一致，不要自己推方向。
6. 信号名称照抄输入（如“正在路上”“敌人消失”），不要改字。
7. 可以做教练推理（例如“继续往东北会离塔姆更近”），但要写成风险或倾向，不要写成已经发生的结果。

讲法要求：
- title：一句话点出这一停真正要做的决定，不超过24字。
- situation：2～3句交代局面：谁在附近、刚发生什么、上一停的计划进行到哪。
- call：这一刻的明确判断，一个具体动作，不要“视情况而定”。
- 封存建议是当时系统给的参考，不一定对。如果它在这个时刻明显不合高分段常识（例如开局还在泉水就要求原地停下，或已经回城还要求回下路接射手），call 按常识给出更合理的判断，并在 why 里说明为什么和原建议不同；但不能引入输入里没有的事实。
- 听众是高分段玩家：不要让他“确认自己能否操作、是否灰屏、W亮没亮”这类他默认会看的东西。技能是否就绪只作为 if_then 的条件出现，不要写进 call 和 next_look。
- why：2～4条理由，每条讲一个独立的道理（站位、对位、兵线、视野、队友），不要重复同一句话。
- matchup_note：结合本局对位讲一到两句能用上的知识，例如对面技能射程、塔姆吞队友能救大嘴、潘森W的作用。技能数字只能取自技能资料，并写明“按技能资料”。没有可讲的就写空字符串。
- if_then：2～4条“看到什么→就做什么”，每条必须是可以在画面上直接看到的信号。
- next_look：下一眼该先看哪里、看什么。
- plan_ahead：按照 call 走下去，接下来10～20秒分2～3步怎么打，每步写清目的（例如先到哪、等什么信号、再做什么）。
- attack_window：每一停都要认真评估一次主动进攻或施压，不能默认“先别上”。verdict 选可以打、有条件可以打或这一停不该打；when 写在画面上看到什么时可以动手（例如塔姆不在大嘴身边、大嘴为补刀前压、女警同屏能跟伤害），how 写具体怎么打（用哪个技能先手、和谁配合、打完往哪撤），risk 写最大风险和对面的反手。按通用对位常识，潘森是前期强势的进攻型辅助，大嘴前期弱、靠后期；塔姆能吞队友救人，护盾和减速让先手容易被反打。这些是常识，不是本局记录，不能当成本局已经发生的事。“这一停不该打”时，when 写还差哪个条件。
- 不要每停都写成“回女警身边、W留着”。如果这一停的动作确实和其他停点一样，call 用一句话带过，把篇幅放在这一停独有的信息和 attack_window 上。
- common_mistake：这类局面同分段玩家最常犯的错，以及它会让对面得到什么。要结合本停的具体对手和位置讲，不要泛泛而谈。
- 有“你自己的状态”时，那是原生回放客户端读到的本人等级和阵亡状态，是确实的事实（但只有少数时刻）。写“刚复活”的停点：你是从泉水往回走，评方向和时机时把这一点算进去，不要当成走错路。写“这一停之后阵亡”的停点：这是这一停最重要的事，situation 里点明，review 必须回答这一停的哪一步把自己带向了那次阵亡、当时更好的选择是什么；阵亡发生在两个采样之间，具体怎么死的材料没有，别编击杀者和过程。
- 回放里有“位置跳变”时，每条后面已写明按时间判断的原因：照它讲，用“很可能”而不是断定，不要把跳变当成走路方向来点评。判断为阵亡时，这一停的点评要回到阵亡前的选择：哪一步让自己暴露、当时应该怎么做；判断为回城时，评价回城时机是否合理，不要当成被抓。
- review：用“回放里的实际动作”和“事后讲评原稿”说明他实际做了什么。点评的标准是他的选择在当时是否合理，而不是是否照做了封存建议；正常操作（开局走向线上、回城后返回、跟随队友转线）不要因为和建议不一致就判错。位置跳到泉水时，说明可能是阵亡或回城，分别给一句建议，不要断定是哪一种。把他的第一条点地方向、总体移动方向、发的信号与 call 逐项对照，说清哪里一致、哪里不一致，再给 verdict_label（{'、'.join(VERDICTS)}）并解释（只有回放里没有本人移动时才用“无法判断”），最后给一条下局能练的 takeaway。输入里“回放里的实际动作”为 null 时 review 填 null。不能声称技能命中、击杀或他的意图。
- limits：证据边界只在这里写一句，正文其他地方不要反复说“不能证明”。
- habit_tags：从给定列表选1～2个最贴切的。
- 不同停点之间不要重复同样的大道理；输入里会给出其他停点的要点，已讲过的原则用半句带过，把篇幅留给这一停的新东西。
- 全章汉字1300～1700，篇幅用在理由、计划、对位和点评上，不要靠重复凑字。用平实的中文，像教练当面讲，不要报告腔。"""

REVIEWER = """你是独立审稿人。给你一个暂停点的原始材料，以及另一位教练根据材料重写的讲稿。只检查讲稿有没有说错事实，不评文笔，不评教学观点。
只报以下三类会误导玩家的错误，每条给出讲稿里逐字摘录的原句片段和原因：
A. 把材料里没有的局面写成已经发生的事实：例如某人的血量、等级、技能已交或已命中、击杀、兵线状态、玩家的意图、某人此刻在材料没给出的位置；
B. 与材料矛盾：方向、谁在哪、时刻、信号名称、上一停计划、实际移动方向；
D. 技能名称或数字与技能资料不符。
以下都不算错误，不要报：教练推理和风险判断（如“继续往东北会离塔姆更近”“这样容易被先手”）；一般性的技能或对位知识（如塔姆能吞队友），只要没说本局已经发生；“要看/先确认/如果”这类条件句；对玩家实际移动方向与建议是否一致的评价，只要方向和材料一致。
如果你判断某条其实不成立，就不要列出。没有问题就返回空列表。"""

REVIEW_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['problems'],
    'properties': {'problems': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['quote', 'kind', 'why'],
        'properties': {'quote': {'type': 'string', 'minLength': 2}, 'kind': {'enum': ['A', 'B', 'D']},
                       'why': {'type': 'string', 'minLength': 4}}}}},
}

DIAGNOSIS = """你是同一位高分段教练。下面是这局辅助潘森每个暂停点已经定稿的判断和点评。请写整局诊断：
- problems：恰好3个这局反复出现、最值得改的问题，按对局影响从大到小排。每个问题写 title（一句话）、evidence（引用具体停点说明它怎样反复出现，只用给出的内容）、stops（相关停点编号，至少2个）、why_it_matters（为什么影响输赢）、drill（下一局可以照着练的一个具体动作）。
- strengths：1～2个做得好的地方，同样给 stops。
- next_game_focus：下一局只记的一句话（直接写内容，不要以“下一局只记一句”开头）。
三个问题必须彼此不同，不能是同一个习惯换个说法；“对线期”只用于前约14分钟的停点。
规则：只用给出的内容，不编新事实；阿拉伯数字只能是停点编号或原文里出现过的时刻；英雄用中文简称。"""

DIAGNOSIS_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['problems', 'strengths', 'next_game_focus'],
    'properties': {
        'problems': {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['title', 'evidence', 'stops', 'why_it_matters', 'drill'],
            'properties': {'title': {'type': 'string', 'minLength': 6}, 'evidence': {'type': 'string', 'minLength': 20},
                           'stops': {'type': 'array', 'minItems': 2, 'items': {'type': 'integer'}},
                           'why_it_matters': {'type': 'string', 'minLength': 10},
                           'drill': {'type': 'string', 'minLength': 10}}}},
        'strengths': {'type': 'array', 'minItems': 1, 'maxItems': 2, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['point', 'stops'],
            'properties': {'point': {'type': 'string', 'minLength': 8},
                           'stops': {'type': 'array', 'minItems': 1, 'items': {'type': 'integer'}}}}},
        'next_game_focus': {'type': 'string', 'minLength': 8},
    },
}


def writer_input(course, stop):
    others = [{'停点': s.step, '时刻': s.clock, '要点': localise(s.lesson.get('objective', ''))}
              for s in course['stops'] if s.step != stop.step]
    return {'本人': course['local_champion'] + '（辅助）', '阵容': course['lineup'], '技能资料': course['kits'],
            '本停材料': stop.source(), '其他停点的要点': others}


def allowed_numbers(course, stop):
    allowed = numbers_in(stop.source()) | numbers_in(course['kits'])
    allowed |= {str(n) for n in range(1, len(course['stops']) + 1)}
    return allowed


# ----------------------------------------------------------------------------- model calls

class JSONModel:
    """Thin JSON-schema client over the project's DeepSeek transport."""

    def __init__(self, client, *, reasoning_effort=None):
        self.client = client
        self.client.reasoning_effort = reasoning_effort
        self.usage = []

    def ask(self, system, payload, schema):
        import jsonschema
        from .model_api import ModelAPIError, _unique_object, _unwrap_json_fence, _wire_messages
        messages = [{'role': 'system', 'content': system},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
        last = None
        for _ in range(2):
            usage = []
            try:
                content = _unwrap_json_fence(self.client._content(_wire_messages(messages, schema), usage))
                result = json.loads(content, object_pairs_hook=_unique_object)
                jsonschema.validate(result, schema)
                return result
            except (ValueError, jsonschema.ValidationError, ModelAPIError) as exc:
                last = exc
            finally:
                self.usage.extend(usage)
        raise RuntimeError(f'模型两次都没有给出合格的 JSON：{type(last).__name__}: {str(last)[:200]}')


def _text_problems(chapter, problems):
    text = chapter_text(chapter)
    return [p for p in problems if p['quote'] in text]


@dataclass
class ChapterResult:
    step: int
    clock: str
    chapter: dict | None
    attempts: list = field(default_factory=list)
    accepted: bool = False


def write_chapter(course, stop, writer, reviewer, *, rounds=3):
    payload = writer_input(course, stop)
    allowed = allowed_numbers(course, stop)
    has_review = stop.executed is not None and stop.review.get('available', True)
    result = ChapterResult(stop.step, stop.clock, None)
    feedback = None
    best = math.inf  # fewest reviewer problems among drafts that passed the program checks
    for _ in range(rounds):
        body = dict(payload)
        if feedback:
            body['上一稿被退回的原因'] = feedback
        try:
            chapter = writer.ask(WRITER, body, CHAPTER_SCHEMA)
        except RuntimeError as exc:
            result.attempts.append({'stage': 'writer', 'error': str(exc)})
            continue
        problems = program_check(chapter, allowed, has_review=has_review)
        if problems:
            result.attempts.append({'stage': 'program', 'problems': problems})
            feedback = problems
            if best == math.inf:
                result.chapter = chapter
            continue
        verdict = reviewer.ask(REVIEWER, {'材料': payload['本停材料'], '技能资料': course['kits'],
                                          '讲稿': chapter}, REVIEW_SCHEMA)
        found = _text_problems(chapter, verdict['problems'])
        result.attempts.append({'stage': 'review', 'problems': found,
                                'unquoted': len(verdict['problems']) - len(found)})
        if len(found) < best:
            best, result.chapter = len(found), chapter
        if not found:
            result.accepted = True
            return result
        feedback = [f"「{p['quote']}」：{p['why']}" for p in found]
    return result


def write_diagnosis(course, results, writer):
    rows = []
    for r in results:
        if not r.accepted:
            continue
        c = r.chapter
        rows.append({'停点': r.step, '时刻': r.clock, '标题': c['title'], '判断': c['call'],
                     '习惯标签': c['habit_tags'], '点评': c['review']})
    allowed = numbers_in(rows) | {str(n) for n in range(1, len(course['stops']) + 1)}
    steps = {r['停点'] for r in rows}
    feedback = None
    last = None
    for _ in range(3):
        body = {'本人': course['local_champion'] + '（辅助）', '阵容': course['lineup'], '各停定稿': rows}
        if feedback:
            body['上一稿被退回的原因'] = feedback
        d = writer.ask(DIAGNOSIS, body, DIAGNOSIS_SCHEMA)
        text = json.dumps(d, ensure_ascii=False)
        problems = []
        stray = set(NUMBER.findall(text)) - allowed
        if stray:
            problems.append(f'这些数字不在输入里：{"、".join(sorted(stray))}')
        bad = {s for p in d['problems'] + d['strengths'] for s in p['stops']} - steps
        if bad:
            problems.append(f'不存在或未定稿的停点：{sorted(bad)}')
        if LATIN_CHAMPION.search(text):
            problems.append('不要用英文英雄名。')
        last = d
        if not problems:
            return d, True
        feedback = problems
    return last, False


# ----------------------------------------------------------------------------- render

def render(course, results, diagnosis, *, diagnosis_ok=True):
    by_step = {r.step: r for r in results}
    out = ['# 潘森辅助 · 教练版复盘讲稿', '',
           '> 本讲稿重新讲解已封存、已核对的复盘课程。没有加入新的对局事实；数字均来自原课程材料或本版本技能资料。',
           '']
    out += ['## 整局诊断', '']
    if diagnosis:
        if not diagnosis_ok:
            out += ['> 注意：整局诊断未通过程序校验，仅供参考。', '']
        out.append('**这局最该改的三件事**')
        out.append('')
        for i, p in enumerate(diagnosis['problems'], 1):
            stops = '、'.join(f'第{s}停（{by_step[s].clock}）' for s in p['stops'] if s in by_step)
            out += [f'{i}. **{p["title"]}**', f'    - 出现在：{stops}', f'    - 证据：{p["evidence"]}',
                    f'    - 为什么要紧：{p["why_it_matters"]}', f'    - 下局怎么练：{p["drill"]}']
        out += ['', '**做得好的地方**', '']
        for s in diagnosis['strengths']:
            stops = '、'.join(f'第{x}停' for x in s['stops'] if x in by_step)
            out.append(f'- {s["point"]}（{stops}）')
        focus = re.sub(r'^下一局只记一句[：:]\s*', '', diagnosis['next_game_focus'])
        out += ['', f'**下一局只记一句：** {focus}', '']
    for r in results:
        c = r.chapter
        out.append(f'## 第{r.step}停 · {r.clock}　{c["title"] if c else "（本停未能生成）"}')
        out.append('')
        if not c:
            out += ['本停重写没有通过校验，请参考原课程。', '']
            continue
        if not r.accepted:
            out += ['> 注意：本停最后一稿仍有审稿意见未解决，见校验记录。', '']
        out += [f'**局面**　{c["situation"]}', '', f'**判断**　{c["call"]}', '', '**为什么**', '']
        out += [f'- {w}' for w in c['why']]
        out.append('')
        if c['matchup_note']:
            out += [f'**对位提示**　{c["matchup_note"]}', '']
        out += ['**怎么变**', '']
        out += [f'- 看到{x["see"].removeprefix("看到")} → {x["do"]}' for x in c['if_then']]
        out += ['', f'**下一眼先看**　{c["next_look"]}', '', '**接下来怎么打**', '']
        out += [f'{i}. {x}' for i, x in enumerate(c.get('plan_ahead', ()), 1)]
        out += ['', f'**常见错误**　{c.get("common_mistake", "")}', '']
        if c.get('attack_window'):
            w = c['attack_window']
            out += [f'**进攻窗口：{w["verdict"]}**', '', f'- 什么时候：{w["when"]}', f'- 怎么打：{w["how"]}',
                    f'- 风险：{w["risk"]}', '']
        if c['review']:
            v = c['review']
            out += [f'**你实际怎么做的**　{v["what_you_did"]}', '',
                    f'**点评：{v["verdict_label"]}**　{v["verdict"]}', '', f'**下次记住**　{v["takeaway"]}', '']
        limits = re.sub(r'^(?:证据边界[：:]\s*)+', '', c['limits'])
        out += [f'*证据边界：{limits}*', '']
    return '\n'.join(out)


def han_count(text):
    return len(re.findall(r'[一-鿿]', text))


# ----------------------------------------------------------------------------- classroom

def published(directory, session):
    """Load an accepted coach edition for the classroom, only if it was built from this exact course."""
    directory, session = Path(directory), Path(session)
    audit = json.loads((directory / 'audit.json').read_text(encoding='utf-8'))
    lessons = json.loads((session / 'player-review.lessons.json').read_text(encoding='utf-8'))
    if not lessons.get('edition_sha256') or audit.get('source_edition_sha256') != lessons['edition_sha256']:
        raise ValueError('教练版讲稿不是用这份课堂的讲义生成的。')
    chapters = {}
    for path in sorted((directory / 'chapters').glob('*.json')):
        row = json.loads(path.read_text(encoding='utf-8'))
        if row.get('accepted') and isinstance(row.get('chapter'), dict) and type(row.get('step')) is int:
            chapters[row['step']] = dict(row['chapter'], step=row['step'], clock=row['clock'])
    diagnosis = None
    if (directory / 'diagnosis.json').is_file():
        saved = json.loads((directory / 'diagnosis.json').read_text(encoding='utf-8'))
        diagnosis = saved.get('diagnosis') if saved.get('ok') else None
    if not chapters:
        raise ValueError('教练版讲稿里没有通过校验的停点。')
    return {'writer_model': audit.get('writer_model'), 'reviewer_model': audit.get('reviewer_model'),
            'diagnosis': diagnosis, 'chapters': chapters}


def find_published(private, session):
    """Newest coach edition under data/private whose source matches the session, or None."""
    try:
        sha = json.loads((Path(session) / 'player-review.lessons.json').read_text(encoding='utf-8'))['edition_sha256']
    except (OSError, ValueError, KeyError):
        return None
    found = []
    for audit in Path(private).glob('coach-edition-*/audit.json'):
        try:
            if json.loads(audit.read_text(encoding='utf-8')).get('source_edition_sha256') == sha:
                found.append(audit.parent)
        except (OSError, ValueError):
            continue
    return max(found, key=lambda p: (p / 'audit.json').stat().st_mtime_ns, default=None)


def spoken(chapter):
    """The parts a coach would read aloud, in reading order."""
    parts = [chapter['call'], *chapter['why'], chapter.get('matchup_note', ''),
             *(f"看到{x['see'].removeprefix('看到')}，就{x['do']}" for x in chapter['if_then']),
             chapter['next_look'], *chapter.get('plan_ahead', ()), chapter.get('common_mistake', '')]
    window = chapter.get('attack_window')
    if window:
        parts += [f"进攻窗口：{window['verdict']}。{window['when']}。{window['how']}。风险：{window['risk']}"]
    review = chapter.get('review')
    if review:
        parts += [review['what_you_did'], f"点评：{review['verdict_label']}。{review['verdict']}", review['takeaway']]
    return '\n'.join(p.strip() for p in parts if p and p.strip())


# Questions a player asks in class, routed to the part of the coach chapter that answers them.
# Checked in order; the first match wins.
_ASK = (
    ('review', r'我(?:当时|实际|那样|这样)?.{0,6}(?:做|走|打|选)得?(?:对|错|好|怎么样|行)|点评|我做的|我那步|我这步'),
    ('attack_window', r'能不能打|能打吗|可以打|该不该打|进攻|换血|开团|击杀|上去打|打一套|压上去'),
    ('common_mistake', r'常见错误|容易犯|容易错|别犯|新手'),
    ('if_then', r'改选|换手|何时换|什么时候换|什么情况|如果.{0,12}(?:怎么办|呢)|看到.{0,12}(?:怎么办|呢)|万一'),
    ('next_look', r'下一眼|看哪|先看|注意什么|盯着'),
    ('plan_ahead', r'接下来|之后|然后|下一步|先做什么|怎么走|怎么打|怎么做|后续'),
    ('matchup_note', r'对位|对线|对面.{0,4}(?:英雄|阵容)|克制'),
    ('why', r'为什么|为啥|理由|凭什么|依据'),
    ('limits', r'证据|能证明|确定吗|确定不|回放.{0,4}(?:看得到|能看|证明)'),
)


def answer(chapter, question):
    """Answer a classroom question from an accepted coach chapter, or None when it does not cover it.

    The coach chapter is model reasoning reviewed against the sealed facts, so the reply says where it comes from.
    """
    if not chapter:
        return None
    for part, pattern in _ASK:
        if not re.search(pattern, question):
            continue
        if part == 'review':
            r = chapter.get('review')
            text = f"{r['what_you_did']} 点评：{r['verdict_label']}。{r['verdict']} 下次记住：{r['takeaway']}" if r else None
        elif part == 'attack_window':
            w = chapter.get('attack_window')
            text = f"{w['verdict']}。什么时候：{w['when']}。怎么打：{w['how']}。风险：{w['risk']}" if w else None
        elif part == 'if_then':
            text = ' '.join(f"看到{x['see'].removeprefix('看到')}，就{x['do']}。" for x in chapter['if_then'])
        elif part == 'plan_ahead':
            text = ' '.join([chapter['call'], *chapter.get('plan_ahead', ())])
        elif part == 'why':
            text = ' '.join([chapter['call'], *chapter['why']])
        else:
            text = chapter.get(part)
        if text and text.strip():
            text = re.sub(r'。{2,}', '。', text.strip())
            return '按教练版讲稿（模型推演，已对照本停记录复核）：' + text
    return None
