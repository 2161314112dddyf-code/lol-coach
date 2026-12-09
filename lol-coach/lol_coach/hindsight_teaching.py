"""Keep review notes out of player-facing lessons and bind local repairs to a sealed short window."""
import re


def writing_issues(draft):
    fields=[('$.tradeoff',draft.get('tradeoff','')),('$.lesson',draft.get('lesson','')),
            *((f'$.unknowns[{i}]',s) for i,s in enumerate(draft.get('unknowns') or []))]
    issues=[]
    for field,text in fields:
        if not isinstance(text,str):
            continue
        if re.search(r'pointed_source\.|current_observations\.|\bresolved\s*[:=]|修正说明[：:]|'
                     r'【证据对照】|原句(?:成立|正确)|此断言无效|无需修正|原\s*tradeoff',text,re.I):
            issues.append(f'{field} 原句“{text}”。里面混入了审稿批注。请只写给玩家看的讲解。')
        elif field=='$.tradeoff' and re.fullmatch(r'(?:此|该)(?:方向|方案|行动)(?:决策|选择)?'
                         r'(?:缺乏实证|证据不足)[，,。 ]+(?:收益|代价)(?:未明确|不明|未知)[。.]?',text.strip()):
            issues.append(f'{field} 原句“{text}”。请指出当时所选走法的一项具体代价和窗口内的一条实际观察。')
        elif field=='$.lesson' and re.search(r'(?:停住|停留|原地等)(?:至少|不少于|整整)?(?:一|1)个采样周期',text):
            issues.append(f'{field} 原句“{text}”。回放采样周期不能规定玩家实际停步多久。请用现场可看到的变化决定何时走。')
        elif field=='$.lesson' and re.search(r'(?:敌方|对手|敌人)是否可见[，,、 ]*(?:若|如)可见(?:则|就)(?:不得|绝不能|不能)靠近',text):
            issues.append(f'{field} 原句“{text}”。看见敌人即可接着判断距离和队友位置。请从封存方案找出接应或拉开的具体信号。')
    return issues


def sourced_lines(source,refs,*,prefer_tactical=False):
    """Each possible replacement has an independently reproducible source and temporal scope."""
    advice=source.get('sealed_advice')
    if not isinstance(advice,dict):
        return {}
    rows=[source['observed'][key] for key in refs if key in source['observed']]
    rows.sort(key=lambda row:row.get('seconds_after_pause',0))
    notes=[row for row in rows if isinstance(row.get('observation'),str) and row['observation'].strip()]
    if not notes:
        return {}
    important=next((r for r in notes if r.get('kind')=='public_kill'),None)
    enemies=[r for r in notes if r.get('kind')=='nearby_opponent_seen_by_team']
    def gap(row):
        match=re.search(r'约\s*([\d.]+)\s*码',row['observation'])
        return float(match[1]) if match else float('inf')
    note=(important or (min(enemies,key=gap) if enemies else notes[-1]))['observation']
    def sentences(value):
        if isinstance(value,str):
            value=[value]
        return [s.strip().rstrip('。；;') for s in (value or []) if isinstance(s,str) and s.strip()
                and not re.search(r'(?<![A-Za-z0-9_])[a-z]+_[a-z_]+(?![A-Za-z0-9_])',s)]
    costs=sentences(advice.get('expected_costs'))
    switches=sentences(advice.get('switch_if'))
    if prefer_tactical:
        switches.sort(key=lambda s:bool(re.search('灰屏|不能移动|被控制',s)))
    result={}
    if costs:
        result['tradeoff']='当时选这条路，要考虑这个代价。'+costs[0]+'。再看后来的一条记录。'+note+'仅凭这段经过，还算不出换个走法会多赚多少。'
    if switches:
        result['lesson']='下次遇到这一幕，把当时的换手条件用起来。'+switches[0]+'。'
    elif first:=sentences(advice.get('first_step')):
        result['lesson']='下次再遇到同样的局面，先做当时约定的第一步。'+first[0]+'。'
    kinds={r.get('kind') for r in source['observed'].values()}
    if not kinds.intersection({'player_camera','player_screen'}):
        result['camera']='这段能回看队伍收到的记录。你自己的镜头当时放在哪里、有没有注意到那个人，还得看第一视角画面。'
    if not kinds.intersection({'player_intent','voice_communication'}):
        result['intent']='回放留下了场上的动作。光靠这些动作，还无法确定对方下一步打算怎么走。'
    return result


def replacement(path,original,lines):
    if path==['tradeoff'] or path==['lesson']:
        return lines.get(path[0])
    if path and path[0]=='unknowns':
        if 'ack' in lines and re.search('信号|收到|回应|同意|联动',original):
            return lines['ack']
        if 'spells' in lines and re.search('技能|施法|施放|大招|命中|哪一招',original):
            return lines['spells']
        if re.search('同屏|本人.*(?:注意|看到)|镜头|画面|可见性|视野内',original):
            return lines.get('camera')
        if re.search('打算|意图|目的|前压|动向|后续位置',original):
            return lines.get('intent')
    return None


def observation_limits(source):
    kinds={r.get('kind') for r in source['observed'].values()}
    limits={}
    if not kinds.intersection({'ping_acknowledged','voice_communication','player_screen'}):
        limits['ack']='回放里的信号记录可以核对谁发了信号。队友有没有收到提醒、有没有打算配合，还要看他的视角或听当时的沟通。'
    if not kinds.intersection({'own_cast_position','spell_cast','spell_ready','spell_hit','damage_event'}):
        limits['spells']='这段走位和视野记录看不出哪一招当时就绪、有没有施放或命中。这些要另查技能栏和施法记录。'
    return limits
