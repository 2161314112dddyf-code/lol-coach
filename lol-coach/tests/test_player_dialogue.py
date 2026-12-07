import json
import os
import subprocess
import sys

import pytest

from lol_coach import player_dialogue as app
from scripts import run_lesson_dialogue as cli
from test_personal_episode import pair
from test_dialogue_session import sealed_session


def test_cli_emits_utf8_chinese_to_a_piped_host(tmp_path):
    session = tmp_path / 'original'
    sealed_session(session)
    result = subprocess.run([sys.executable, '-m', 'scripts.run_lesson_dialogue', str(session), 'open',
                             '--step', '1'], capture_output=True, check=True,
                            env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
    assert '先停一下' in json.loads(result.stdout.decode('utf-8'))['prompt']


def test_live_turn_followup_cancel_and_repeat_delivery(tmp_path, monkeypatch):
    bundle, sealed = pair()
    monkeypatch.setattr(app, 'load_checkpoint', lambda session, step: (bundle, sealed))
    store = tmp_path / 'turns'
    session = tmp_path / 'sealed'
    with pytest.raises(ValueError, match='原复盘目录之外'):
        app.ask_question(session, 1, '试问', store=session / 'turns')
    prompt = app.open_lesson(session, 1)['prompt']
    assert all(option['action'] in prompt for option in sealed['options'][:2])
    question = '我当时在看哪里？'
    first = app.ask_question(session, 1, question, store=store)
    req = first['request_id']
    assert app.ask_question(session, 1, question, store=store)['request_id'] == req
    assert app.read_conversation(session, 1, store=store)[0]['teacher'] is None
    bad = dict(reply='学生：我知道了。', basis='limited', fact_refs=[])
    with pytest.raises(ValueError):
        app.submit_reply(session, 1, req, bad, store=store)
    teacher = dict(reply='这一帧看不见你的镜头。你当时在盯谁？', basis='limited', fact_refs=[])
    result = app.submit_reply(session, 1, req, teacher, store=store)
    assert result['teacher'] == teacher['reply']
    assert app.submit_reply(session, 1, req, teacher, store=store) == result
    with pytest.raises(ValueError):
        app.submit_reply(session, 1, req, dict(teacher, reply='改写旧答'), store=store)
    follow = app.ask_question(session, 1, '我盯着兵呢。', store=store)
    assert [m['content'] for m in follow['request']['messages'][-3:]] == [question, teacher['reply'], '我盯着兵呢。']
    with pytest.raises(ValueError):
        app.submit_reply(session, 1, req, teacher, store=store)
    app.cancel_question(session, 1, follow['request_id'], store=store)
    assert app.read_conversation(session, 1, store=store) == [dict(student=question, teacher=teacher['reply'])]


def test_cli_requires_an_unambiguous_printed_clock(tmp_path, capsys):
    manifest = dict(perspective='personal', steps=[
        dict(status='completed', at_seconds=167.59), dict(status='completed', at_seconds=167.9),
        dict(status='invalid_answer', at_seconds=171), dict(status='completed', at_seconds=180)])
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    cli.main([str(tmp_path), 'list'])
    assert json.loads(capsys.readouterr().out) == [
        dict(step=1, clock='02:47'), dict(step=2, clock='02:47'), dict(step=4, clock='03:00')]
    with pytest.raises(ValueError, match='唯一'):
        cli.resolve_step(tmp_path, None, '02:47')
    with pytest.raises(ValueError, match='唯一'):
        cli.resolve_step(tmp_path, None, '02:48')
    assert cli.resolve_step(tmp_path, None, '3:00') == 4
