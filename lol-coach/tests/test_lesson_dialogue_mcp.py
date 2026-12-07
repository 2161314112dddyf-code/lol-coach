"""Exercise the post-game dialogue from an actual MCP stdio client."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


async def exercise_stdio(session, store):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, cwd=str(Path(__file__).resolve().parents[1]),
        args=['-m', 'scripts.lesson_dialogue_mcp', str(session), '--step', '1', '--store', str(store)])
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        hello = await client.initialize()
        assert '不要代写学生发言' in hello.instructions
        offered = {t.name: t for t in (await client.list_tools()).tools}
        assert set(offered) == {'ask_question', 'submit_reply', 'list_stops',
                                'open_lesson', 'read_conversation', 'cancel_question'}
        assert offered['submit_reply'].annotations.readOnlyHint is False
        assert offered['open_lesson'].annotations.readOnlyHint is True
        assert all(t.inputSchema['additionalProperties'] is False for t in offered.values())

        async def call(name, **args):
            result = await client.call_tool(name, args)
            assert not result.isError, result.content
            return result.structuredContent

        stops = (await call('list_stops'))['stops']
        assert len(stops) == 1 and set(stops[0]) == {'clock', 'step'} and stops[0]['step'] == 1
        assert (await call('open_lesson', step=1))['prompt']
        assert (await client.call_tool('open_lesson', {'step': 2})).isError
        assert (await client.call_tool('open_lesson', {'step': 1, 'session': 'elsewhere'})).isError

        q = '测试：我准备先往队友身边走，这个想法合适吗？'
        pending = await call('ask_question', step=1, question=q)
        assert pending['request']['messages'][-1]['content'] == q
        fact = next(iter(json.loads(pending['request']['messages'][1]['content'])['facts']))
        teacher = '先看对手能否绕到你和队友之间，再决定往哪边走。'
        assert (await call('submit_reply', step=1, request_id=pending['request_id'],
                           answer=dict(reply=teacher, basis='evidence', fact_refs=[fact])))['teacher'] == teacher
        history = [{'student': q, 'teacher': teacher}]
        assert (await call('read_conversation', step=1))['turns'] == history
        follow = await call('ask_question', step=1, question='那队友退了呢？')
        assert follow['request']['messages'][-2]['content'] == teacher
        await call('cancel_question', step=1, request_id=follow['request_id'])
        assert (await call('read_conversation', step=1))['turns'] == history
        # The host owns this synthetic session; changing its manifest must invalidate the live server.
        manifest = session / 'manifest.json'
        manifest.write_bytes(manifest.read_bytes() + b' ')
        assert (await client.call_tool('list_stops', {})).isError


def test_player_dialogue_over_stdio(tmp_path):
    import pytest
    from test_dialogue_session import sealed_session

    interpreter = os.environ.get('REVIEW_MCP_PYTHON')
    if not interpreter and importlib.util.find_spec('mcp') is None:
        pytest.skip('optional review-mcp dependency is absent')
    session = tmp_path / 'synthetic-review'
    sealed_session(session)
    completed = subprocess.run([interpreter or sys.executable, __file__, str(session), str(tmp_path / 'chat')],
                               capture_output=True, timeout=45)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')


if __name__ == '__main__':
    asyncio.run(exercise_stdio(Path(sys.argv[1]), Path(sys.argv[2])))
