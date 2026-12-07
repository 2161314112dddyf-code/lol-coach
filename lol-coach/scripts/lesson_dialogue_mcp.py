"""Serve player questions about one sealed personal review over MCP stdio."""
import argparse
import asyncio
from pathlib import Path

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from lol_coach import player_dialogue
from lol_coach.file_model_bridge import file_sha256


def make_server(session: Path, step: int | None = None, store: Path | None = None):
    session = session.resolve()
    manifest = session / 'manifest.json'
    sealed = file_sha256(manifest)
    if step is not None and step < 1:
        raise ValueError('step must be a positive lesson number')
    server = Server('lol-player-dialogue', instructions=(
        '只在玩家选定的暂停点讨论本人当时能知道的事。先用 open_lesson 把问题交给玩家，'
        '或接玩家主动的追问。等玩家实际发言后，用 ask_question 逐字转交这句话。'
        '不要代写学生发言。主模型用返回的证据包和本回合对话作答，用 submit_reply 提交。'
        '成功后把 teacher 字段直接说给玩家，证据编号留在工具记录。'
    ))
    step_arg = {'type': 'integer', 'minimum': 1}
    request_arg = {'type': 'string', 'minLength': 1}
    tools = {
        'list_stops': ('列出会话内可讨论的暂停点序号和时间。', {}),
        'open_lesson': ('打开玩家选定的暂停点，读出老师留给玩家的问题。', {'step': step_arg}),
        'ask_question': ('仅在玩家实际发言后，原样传入这句话。按返回的当时证据与答卷格式回答。',
                         {'step': step_arg, 'question': {'type': 'string', 'minLength': 1}}),
        'submit_reply': ('提交主分析模型对该请求的回答，使用 ask_question 给出的答卷格式。'
                         '提交成功后把 teacher 正文说给玩家听。',
                         {'step': step_arg, 'request_id': request_arg, 'answer': {'type': 'object'}}),
        'read_conversation': ('读取本暂停点的真实对话，包括仍在等老师回答的问题。', {'step': step_arg}),
        'cancel_question': ('按玩家要求撤回该暂停点尚未回答的问题。',
                            {'step': step_arg, 'request_id': request_arg}),
    }

    @server.list_tools()
    async def definitions():
        return [types.Tool(name=name, description=description, inputSchema={
            'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False,
        }, annotations=types.ToolAnnotations(readOnlyHint=name in {'list_stops', 'open_lesson', 'read_conversation'},
                                             openWorldHint=False))
                for name, (description, fields) in tools.items()]

    @server.call_tool()
    async def call(name, arguments):
        if file_sha256(manifest) != sealed:
            raise ValueError('The sealed review session changed. Reopen the session.')
        if name == 'list_stops':
            stops = player_dialogue.list_stops(session)
            return {'stops': stops if step is None else [row for row in stops if row['step'] == step]}
        if name not in tools:
            raise ValueError('Unknown dialogue tool')
        if step is not None and arguments['step'] != step:
            raise ValueError('This dialogue server is locked to another lesson step.')
        if name == 'open_lesson':
            return player_dialogue.open_lesson(session, **arguments)
        if name == 'read_conversation':
            return {'turns': player_dialogue.read_conversation(session, **arguments, store=store)}
        handler = getattr(player_dialogue, name)
        return handler(session, **arguments, store=store)

    return server


async def serve(session: Path, step: int | None, store: Path | None):
    server = make_server(session, step, store)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path)
    parser.add_argument('--step', type=int, help='Restrict tools to this one lesson number')
    parser.add_argument('--store', type=Path, help='Host-selected private conversation store')
    args = parser.parse_args()
    asyncio.run(serve(args.session, args.step, args.store))
