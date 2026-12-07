"""Open a sealed lesson or relay a real player's question and the main model's reply."""
import argparse
import json
from pathlib import Path
import re
import sys

from lol_coach.player_dialogue import ask_question, cancel_question, list_stops, open_lesson, read_conversation, submit_reply


def resolve_step(session, step, at):
    if step is not None:
        return step
    match = re.fullmatch(r'(\d+):([0-5]\d)', at)
    if not match:
        raise ValueError('用分:秒选择讲稿中的暂停点，例如 02:47。')
    clock = f'{int(match[1]):02}:{match[2]}'
    matches = [stop['step'] for stop in list_stops(session) if stop['clock'] == clock]
    if len(matches) != 1:
        raise ValueError('这一秒没有唯一的已封存停点。用 list 看时刻，再用 --step 指定序号。')
    return matches[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path, help='已封存的个人复盘目录')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('list', help='列出暂停点')
    for name, description in [('open', '先听老师提问'), ('ask', '按玩家原话发问或作答'),
                              ('reply', '由主模型提交答复'), ('history', '重读该点对话'),
                              ('cancel', '撤回未答的问题')]:
        sub = commands.add_parser(name, help=description)
        selector = sub.add_mutually_exclusive_group(required=True)
        selector.add_argument('--step', type=int)
        selector.add_argument('--at', help='讲稿中的分:秒')
        if name == 'ask':
            sub.add_argument('question')
        if name in ('reply', 'cancel'):
            sub.add_argument('request_id')
        if name == 'reply':
            sub.add_argument('--answer-file', type=Path, help='主模型回答 JSON，省略时从 stdin 读取')
    args = parser.parse_args(argv)
    try:
        if args.command == 'list':
            result = list_stops(args.session)
        else:
            step = resolve_step(args.session, args.step, args.at)
            if args.command == 'open':
                result = open_lesson(args.session, step)
            elif args.command == 'ask':
                result = ask_question(args.session, step, args.question)
            elif args.command == 'reply':
                raw = args.answer_file.read_bytes() if args.answer_file else sys.stdin.buffer.read()
                result = submit_reply(args.session, step, args.request_id, json.loads(raw))
            elif args.command == 'history':
                result = read_conversation(args.session, step)
            else:
                result = cancel_question(args.session, step, args.request_id)
    except (OSError, ValueError) as exc:
        parser.exit(2, f'{exc}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
