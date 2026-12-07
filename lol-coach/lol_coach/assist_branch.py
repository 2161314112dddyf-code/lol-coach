"""Check a travel method against the same player's chosen support plan."""
import re

from .movement_1622 import VERSION
from .teaching_evidence import hero_pattern


_WALK = re.compile(r'(?:走路|步行|徒步)(?:也|仍|过去|去|赶去|赶来|过来|到场|来|过去再|照样|继续|前往|提供)*'
                   r'(?:接应|接队友|接(?!线)|支援|参战|进场|赶到|到场)')
_CANCEL = re.compile(r'(?:(?:本人|你的?|自己(?:的)?)\s*)?(?:R|大招)'
                     r'(?:技能|图标|出现|显示|进入|还在|仍在|正在|在|没转好|没有转好|\s)*'
                     r'(?:冷却(?:中|遮罩)?|没好|没转好|不可用|还没好|没就绪|未就绪)'
                     r'\s*[，,]?\s*(?:那就|就|则|便|先|马上|立即|直接)*'
                     r'(?:回到原(?:来(?:的)?)?(?:路径|路线)|放弃(?:这波)?(?:支援|接应)|不(?:再)?去(?:接应|支援)|取消(?:这次|这波)?支援)',
                     re.I)


def assist_branch_errors(answer, frame, perspective):
    """Only compare explicit, competing statements about the same support decision."""
    if perspective.get('champion') != 'Pantheon' or frame['decision'].get('build') != VERSION:
        return []
    follow = answer.get('follow_through') or {}
    rec = answer.get('recommendation') or {}
    if not follow.get('option_id') or follow['option_id'] != rec.get('preferred_option_id'):
        return []
    walks = [step.get(key, '') for step in follow.get('steps', [])
             for key in ('action', 'if_not_confirmed', 'if_confirmed')]
    # Walking as the fallback when R cannot be used, not walking *after* a successful R.
    if not any(re.search(r'(?:否则|不放\s*R|不能(?:放|开|跳)|没(?:有)?大招|不用\s*R|R[^，。；;]{0,8}(?:冷却|不可用))'
                         r'[^。；;]{0,18}' + _WALK.pattern, text, re.I) for text in walks):
        return []
    step = answer.get('immediate_action', '')
    for match in _CANCEL.finditer(step):
        guard = re.split(r'[。；;！？]|(?:否则|或者|或)', step[:match.start()])[-1]
        if re.search(r'(?:而且|并且|且|同时|加上)\s*(?:本人|你|自己|HUD\s*上)?\s*$', guard):
            continue
        if re.search(r'(?:敌方|对方|敌人|对面|队友)(?:的)?\s*$', guard):
            continue
        if any(h['champion'] != 'Pantheon' and re.search(hero_pattern(h['champion']) + r'\s*(?:的)?\s*$', guard, re.I)
               for h in frame['lineup']):
            continue
        if re.search(r'(?:若|如果|只有|确认|看到).{0,20}(?:步行|徒步|走路).{0,8}(?:来不及|赶不上|赶不到|到时人已撤)', guard):
            continue
        return [dict(path='$.immediate_action', message='这条换手指令仅凭潘森 R 冷却就取消支援，'
                     '后续同一方案却允许不用 R 走路接应。请在这条指令中分开：'
                     '若步行可在此次交战结束前安全赶到就继续；赶不到、队友撤了或缺少安全通路再回原路。'
                     '到协助标点的直线行走算例不能保证抵达交战位置。')]
    return []
