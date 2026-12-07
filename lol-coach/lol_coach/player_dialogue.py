"""Player-facing actions shared by the dialogue CLI and the post-game MCP service."""
from math import isfinite
from pathlib import Path
import json

from .classroom_edition import EDITS, classroom_checkpoint as load_checkpoint
from .dialogue_session import ask_dialogue, cancel_dialogue, read_dialogue, submit_dialogue
from .file_model_bridge import ROOT, file_sha256
from .lesson_dialogue import dialogue_request, dialogue_turn


DEFAULT_STORE = ROOT / 'data/private/lesson_dialogues'


def _store_for(session, store):
    target = Path(DEFAULT_STORE if store is None else store).resolve()
    if target.is_relative_to(Path(session).resolve()):
        raise ValueError('对话应保存在原复盘目录之外。')
    edition = Path(session) / EDITS
    return target / file_sha256(edition) if edition.is_file() else target


def list_stops(session):
    """Show just the clocks printed in the lesson, without disclosing later play."""
    manifest = json.loads((Path(session) / 'manifest.json').read_bytes())
    if manifest.get('perspective') != 'personal':
        raise ValueError('请使用已封存的个人复盘。')
    stops = []
    for step, row in enumerate(manifest['steps'], 1):
        if row['status'] != 'completed':
            continue
        seconds = row['at_seconds']
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds < 0:
            raise ValueError('暂停点时间无效。')
        minutes, remainder = divmod(int(seconds), 60)
        stops.append(dict(step=step, clock=f'{minutes:02}:{remainder:02}'))
    return stops


def open_lesson(session, step):
    bundle, answer = load_checkpoint(session, step)
    decision = bundle['frame']['decision']
    minutes, seconds = divmod(int(decision['at_seconds']), 60)
    player = next(hero['champion'] for hero in bundle['frame']['lineup']
                  if hero['entity_id'] == decision['player_entity_id'])
    choices = [option['action'] for option in answer.get('options', []) if option.get('action')]
    if len(choices) >= 2:
        prompt = f'先停一下。你有两种走法可以想想。{choices[0]} 还有一种：{choices[1]} 你会怎么走，或者有第三种想法？'
    else:
        prompt = '先停一下。站在你当时的位置，你准备怎么走？也可以直接说你对哪一步有疑问。'
    return dict(step=step, clock=f'{minutes:02}:{seconds:02}', champion=player, prompt=prompt)


def ask_question(session, step, question, *, store=None):
    bundle, answer = load_checkpoint(session, step)
    store = _store_for(session, store)
    state = read_dialogue(store, bundle, answer)
    history = [row['reply'] for row in state['history']]
    request = dialogue_request(bundle, answer, question, history)
    saved = ask_dialogue(store, bundle, answer, question)
    if saved['history'] != state['history']:
        request = dialogue_request(bundle, answer, question, [row['reply'] for row in saved['history']])
    return dict(step=step, request_id=saved['pending']['request_id'], request=request)


def submit_reply(session, step, request_id, answer, *, store=None):
    bundle, sealed = load_checkpoint(session, step)
    store = _store_for(session, store)
    state = read_dialogue(store, bundle, sealed)
    pending = state['pending']
    history = state['history']
    if pending is None and history and history[-1]['request_id'] == request_id:
        pending, history = history[-1], history[:-1]
    if not pending or pending['request_id'] != request_id:
        raise ValueError('这条回复没有对应的待答提问。请核对暂停点，或查看已保存的对话。')
    request = dialogue_request(bundle, sealed, pending['question'], [row['reply'] for row in history])
    turn = dialogue_turn(request, {'answer': answer})
    submit_dialogue(store, bundle, sealed, request_id, turn)
    return dict(step=step, request_id=request_id, teacher=turn['reply'],
                basis=turn['basis'], fact_refs=turn['fact_refs'])


def pending_request(session, step, request_id, *, store=None):
    """Reopen an outstanding question without creating or reviving a turn."""
    bundle, sealed = load_checkpoint(session, step)
    state = read_dialogue(_store_for(session, store), bundle, sealed)
    pending = state['pending']
    if not pending or pending['request_id'] != request_id:
        return None
    return dialogue_request(bundle, sealed, pending['question'],
                            [row['reply'] for row in state['history']])


def read_conversation(session, step, *, store=None):
    bundle, answer = load_checkpoint(session, step)
    state = read_dialogue(_store_for(session, store), bundle, answer)
    turns = [dict(student=row['question'], teacher=row['reply']['reply']) for row in state['history']]
    if state['pending']:
        turns.append(dict(student=state['pending']['question'], teacher=None, request_id=state['pending']['request_id']))
    return turns


def cancel_question(session, step, request_id, *, store=None):
    bundle, answer = load_checkpoint(session, step)
    cancel_dialogue(_store_for(session, store), bundle, answer, request_id)
    return dict(cancelled=request_id)
