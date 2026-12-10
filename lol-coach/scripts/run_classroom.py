"""Serve one sealed post-game lesson to a local browser."""
import argparse
import base64
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import isfinite
import mimetypes
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlsplit

from lol_coach import (classroom_assets, classroom_narration, classroom_view, classroom_voice, coach_edition,
                       lesson_ratings, player_dialogue)
from lol_coach.classroom_clock import ReplayClock, resolve_replay
from lol_coach.classroom_model import ClassroomModel
from lol_coach.dialogue_session import load_checkpoint
from lol_coach.round_chain import _source
from lol_coach.file_model_bridge import ROOT, file_sha256
from scripts.render_coach_audio import recorded_stop, stop_script


DEFAULT_SESSION = ROOT / 'data/private/reasoning_sessions/course-blue-edition-1207-r2'
STATIC = ROOT / 'lol_coach/web_classroom'
STEP_ROUTE = re.compile(r'/api/steps/([1-9][0-9]{0,5})(?:/(review|coach|dialogue(?:/retry)?|voice|rating))?')
INLINE = re.compile(rb'<(script|style)>(.*?)</\1>', re.S)
GAME_IMAGE = re.compile(r'/assets/(map11\.png|champions/[A-Za-z0-9_-]+\.png|splashes/[A-Za-z0-9_-]+\.jpg)')
MAX_BODY = 64 * 1024
MAX_VOICE_RENDERS = 200


class RequestError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def make_server(session, port=8765, *, static_dir=STATIC, store=None, replay=None, narration=None, model_api_factory=None,
                local_answers=False, coach_dir=None):
    """Bind the chosen session and its private conversation store for the server lifetime."""
    session = Path(session).resolve()
    static_dir = Path(static_dir).resolve()
    manifest = session / 'manifest.json'
    manifest_sha = file_sha256(manifest)
    summary = classroom_view.session_summary(session)
    clock = None
    replay_path = resolve_replay(summary.get('match_id'), replay)
    if (replay is not None or (replay_path and replay_path.is_file())) and summary['stops']:
        first, _ = load_checkpoint(session, summary['stops'][0]['step'])
        try:
            clock = ReplayClock(replay_path.read_bytes(), _source(first), first['frame']['decision'])
            summary['duration'] = clock.end
            summary['duration_clock'] = classroom_view._clock(clock.end)
        except (ValueError, OSError) as exc:
            if replay is not None:
                raise
            # Keep a diagnostic, but strip absolute local paths before the browser sees it.
            detail = re.sub(r"[A-Za-z]:[\\/][^\s'\"，。；]+", '<local path>', str(exc))
            print(f'逐秒地图不可用：{type(exc).__name__}: {detail}', file=sys.stderr)
            summary['map_clock_error'] = detail
    summary['map_clock'] = clock is not None
    if file_sha256(manifest) != manifest_sha:
        raise ValueError('读取期间会话清单已改变，请重开课堂。')
    if local_answers and model_api_factory is not None:
        raise ValueError('本机答疑与外部服务不能同时启用。')
    edition = coach_edition.published(coach_dir, session) if coach_dir else None
    coach = (ClassroomModel(model_api_factory, session, store, (edition or {}).get('chapters'))
             if model_api_factory or local_answers else None)
    if coach:
        summary['dialogue_provider'] = 'sealed_local' if local_answers else 'deepseek'
    if edition:
        summary['coach_edition'] = True
    known_steps = {row['step'] for row in summary.get('stops') or ()}

    class Server(ThreadingHTTPServer):
        def server_close(self):
            super().server_close()
            if coach is not None:
                coach.close()

    voice_renders = set()  # distinct scripts rendered; repeats come from the voice cache

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def _send(self, status, data, content_type, *, revalidate=False):
            etag = None
            if revalidate:
                etag = '"' + sha256(data).hexdigest()[:32] + '"'
                if etag in (self.headers.get('If-None-Match') or ''):
                    status, data = HTTPStatus.NOT_MODIFIED, b''
            self.send_response(status)
            if status != HTTPStatus.NOT_MODIFIED:
                self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            # Pages and pinned game art may revalidate; lesson data never sits in a browser cache.
            self.send_header('Cache-Control', 'no-cache' if revalidate else 'no-store')
            if etag:
                self.send_header('ETag', etag)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', self._policy(data if content_type.startswith('text/html') else b''))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)

        def _policy(self, page):
            """Only this server's own files run; inline blocks of a served page are allowed by hash."""
            inline = {b'script': [], b'style': []}
            for kind, body in INLINE.findall(page):
                inline[kind].append("'sha256-" + base64.b64encode(sha256(body).digest()).decode() + "'")
            ancestors = "'self'" if narration else "'none'"
            return '; '.join((
                "default-src 'none'", "script-src " + ' '.join(["'self'", *inline[b'script']]),
                "style-src " + ' '.join(["'self'", *inline[b'style']]), "img-src 'self' data:",
                "media-src 'self'", "connect-src 'self'", "frame-src 'self'", f'frame-ancestors {ancestors}',
                "base-uri 'self'", "form-action 'none'"))

        def _json(self, data, status=HTTPStatus.OK):
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
            self._send(status, raw, 'application/json; charset=utf-8')

        def _check_origin(self):
            port = self.server.server_port
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if port == 80:
                hosts.update(('localhost', '127.0.0.1'))
            host = self.headers.get('Host', '').lower()
            if host not in hosts:
                raise RequestError(403, '请从本机课堂地址访问。')
            origin = self.headers.get('Origin')
            if origin is not None and origin != f'http://{host}':
                raise RequestError(403, '课堂请求的来源不一致。')
            # Cross-site GETs (e.g. <img src=.../voice>) must not spend local CPU.
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise RequestError(403, '请在课堂页面内使用课堂功能。')

        def _field(self, key):
            if self.body is None:
                raise RequestError(413, '请求大小无效。')
            body = self.body
            if self.headers.get_content_type() != 'application/json':
                raise RequestError(415, '提问需要使用 JSON。')
            try:
                payload = json.loads(body.decode('utf-8'))
            except (ValueError, RecursionError):
                raise RequestError(400, 'JSON 内容无效。') from None
            if not isinstance(payload, dict) or set(payload) != {key} or not isinstance(payload[key], str):
                raise RequestError(400, '提问字段无效。')
            return payload[key]

        def _fields(self, required, optional=()):
            if self.body is None:
                raise RequestError(413, '请求大小无效。')
            if self.headers.get_content_type() != 'application/json':
                raise RequestError(415, '请求需要使用 JSON。')
            try:
                payload = json.loads(self.body.decode('utf-8'))
            except (ValueError, RecursionError):
                raise RequestError(400, 'JSON 内容无效。') from None
            if (not isinstance(payload, dict) or not set(required) <= set(payload) <= set(required) | set(optional)
                    or not all(isinstance(v, str) for v in payload.values())):
                raise RequestError(400, '请求字段无效。')
            return payload

        def _route(self):
            self.body = None
            if self.command in ('POST', 'DELETE'):
                length = self.headers.get('Content-Length', '')
                # Closing a socket with an unread body can discard even a written 403 on Windows.
                if re.fullmatch(r'[0-9]{1,8}', length) and int(length) <= MAX_BODY:
                    self.body = self.rfile.read(int(length))
            self._check_origin()
            url = urlsplit(self.path)
            path = unquote(url.path)
            read = self.command in ('GET', 'HEAD')
            if path.startswith('/api/') or GAME_IMAGE.fullmatch(path):
                if file_sha256(manifest) != manifest_sha:
                    raise RequestError(409, '封存会话已改变，请重新启动课堂。')
            if path == '/api/session' and read:
                if narration:
                    for engine in ('neural', 'system'):
                        if classroom_narration.track(narration, engine, summary, manifest_sha, session):
                            return self._json(dict(summary, narration_url=f'/listen/{engine}/'))
                return self._json(summary)
            if path.startswith('/listen/') and read:
                route = re.fullmatch(r'/listen/(neural|system)/(timeline\.json|course\.wav|course\.vtt)?', path)
                directory = classroom_narration.track(narration, route[1], summary, manifest_sha, session) if route else None
                if directory is None:
                    raise RequestError(404, '本课堂尚无对应的完整音轨。')
                if not route[2]:
                    return self._send(200, (static_dir / 'listen.html').read_bytes(), 'text/html; charset=utf-8',
                                      revalidate=True)
                target = directory / route[2]
                if target.suffix == '.wav':
                    return self._audio_file(target)
                mime = 'application/json' if target.suffix == '.json' else 'text/vtt'
                return self._send(200, target.read_bytes(), mime + '; charset=utf-8')
            if path == '/api/map-at' and read:
                if clock is None:
                    raise RequestError(404, '逐秒地图需要这局已核实的原始回放。')
                values = parse_qs(url.query, keep_blank_values=True).get('t', [])
                if len(values) != 1:
                    raise RequestError(400, '请提供一个回放时刻。')
                try:
                    at = float(values[0])
                except ValueError:
                    raise RequestError(400, '地图时间须为秒数。') from None
                if not isfinite(at) or not 0 <= at <= clock.end:
                    raise RequestError(400, '地图时间超出了回放范围。')
                return self._json(dict(at=at, map=classroom_view._map(clock.frame(at), source=clock.source)))
            if path == '/api/map' and read:
                info = classroom_assets.map_info(summary['build'])
                if info is None:
                    raise RequestError(404, '当前版本的地图元数据尚未就绪。')
                return self._json(info)
            if path == '/api/coach-edition' and read:
                if edition is None:
                    raise RequestError(404, '本课堂没有配套的教练版讲稿。')
                return self._json({k: v for k, v in edition.items() if k != 'chapters'}
                                  | {'steps': sorted(edition['chapters'])})
            if path == '/api/ratings' and read:
                return self._json(lesson_ratings.summary(player_dialogue.DEFAULT_STORE if store is None else store,
                                                         session))
            route = STEP_ROUTE.fullmatch(path)
            if route:
                step, section = int(route[1]), route[2]
                if known_steps and step not in known_steps:
                    raise RequestError(404, '这一局没有这个暂停点。')
                if read and section == 'coach':
                    chapter = (edition or {}).get('chapters', {}).get(step)
                    if chapter is None:
                        raise RequestError(404, '这一停没有教练版讲稿。')
                    return self._json(chapter)
                if read and section is None:
                    detail = classroom_view.step_detail(session, step, replay_clock=clock)
                    return self._json(detail)
                if read and section == 'review':
                    return self._json(classroom_view.step_review(session, step))
                if read and section == 'voice':
                    params = parse_qs(url.query, keep_blank_values=True)
                    if params == {'phase': ['before']}:
                        lesson = classroom_view.step_detail(session, step)['lesson']
                        script = classroom_voice.lesson_text(lesson)
                    elif params == {'phase': ['after']}:
                        script = classroom_voice.review_text(classroom_view.step_review(session, step))
                    elif params == {'phase': ['coach']} and (edition or {}).get('chapters', {}).get(step):
                        script = stop_script(edition['chapters'][step])
                        recorded = next(filter(None, (recorded_stop(coach_dir, engine, step, script)
                                                      for engine in ('neural', 'system'))), None)
                        if recorded:
                            return self._send(200, recorded, 'audio/wav')
                    else:
                        raise RequestError(400, '请选择事前讲解、事后回看或教练版。')
                    if not script:
                        raise RequestError(404, '这一段没有可朗读的讲解。')
                    if script not in voice_renders and len(voice_renders) >= MAX_VOICE_RENDERS:
                        raise RequestError(429, '本次课堂的语音渲染次数已达上限，请重启课堂。')
                    audio = classroom_voice.render_text(script)
                    voice_renders.add(script)
                    return self._send(200, audio, 'audio/wav')
                if section == 'rating':
                    rating_store = player_dialogue.DEFAULT_STORE if store is None else store
                    if self.command == 'POST':
                        body = self._fields(('part', 'rating'), ('note',))
                        if body['part'] == 'coach' and not (edition or {}).get('chapters', {}).get(step):
                            raise RequestError(404, '这一停没有教练版讲稿。')
                        try:
                            saved = lesson_ratings.save_rating(rating_store, session, step, body['part'],
                                                               body['rating'], body.get('note', ''))
                        except ValueError as exc:
                            raise RequestError(400, str(exc)) from None
                        return self._json({'ratings': saved})
                    if read:
                        return self._json({'ratings': lesson_ratings.step_ratings(rating_store, session, step),
                                           'choices': list(lesson_ratings.RATINGS)})
                if section in ('dialogue', 'dialogue/retry'):
                    if section == 'dialogue/retry':
                        if self.command != 'POST' or coach is None:
                            raise RequestError(405, '这个入口只用于重试模型回复。')
                        request_id = self._field('request_id')
                        if player_dialogue.pending_request(session, step, request_id, store=store) is None:
                            raise RequestError(409, '这条问题已撤回或已回答。')
                        coach.schedule(step, request_id)
                    elif self.command == 'POST':
                        question = self._field('question')
                        if not question.strip() or len(question) > 4000:
                            raise RequestError(400, '请输入 1 到 4,000 字的问题。')
                        saved = player_dialogue.ask_question(session, step, question, store=store)
                        if coach:
                            coach.schedule(step, saved['request_id'])
                    elif self.command == 'DELETE':
                        player_dialogue.cancel_question(session, step, self._field('request_id'), store=store)
                    turns = player_dialogue.read_conversation(session, step, store=store)
                    if coach and turns and turns[-1]['teacher'] is None:
                        pending = turns[-1]
                        pending.update(coach.status(step, pending['request_id']))
                    return self._json({'turns': turns}, 202 if self.command == 'POST' else 200)
                raise RequestError(405, '此操作不适用于这个课堂入口。')
            if not read:
                raise RequestError(405, '此操作不适用于这个课堂入口。')
            if GAME_IMAGE.fullmatch(path):
                target = classroom_assets.asset_path(path, summary['build'])
                if target is None:
                    raise RequestError(404, '当前版本缺少对应素材。')
                return self._send(200, target.read_bytes(), 'image/jpeg' if path.endswith('.jpg') else 'image/png',
                                  revalidate=True)
            if '\\' in path or '\x00' in path or ':' in path or '..' in path.split('/'):
                raise RequestError(404, '找不到页面。')
            target = (static_dir / (path.lstrip('/') or 'index.html')).resolve()
            if not target.is_relative_to(static_dir) or not target.is_file():
                raise RequestError(404, '找不到页面。')
            mime = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
            if target.suffix == '.js':
                mime = 'text/javascript'
            if mime.startswith('text/') and 'charset' not in mime:
                mime += '; charset=utf-8'
            self._send(200, target.read_bytes(), mime, revalidate=True)

        def _audio_file(self, target):
            with target.open('rb') as stream:
                size = target.stat().st_size
                start, end = 0, size - 1
                requested = self.headers.get('Range')
                if requested is not None:
                    span = re.fullmatch(r'bytes=(\d{0,18})-(\d{0,18})', requested)
                    if span and span[1]:
                        start = int(span[1])
                        end = min(end, int(span[2])) if span[2] else end
                    elif span and span[2]:
                        start = max(0, size - int(span[2]))
                    if not span or not (span[1] or span[2]) or not 0 <= start <= end:
                        self.send_response(416)
                        self.send_header('Content-Range', f'bytes */{size}')
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        return
                self.send_response(206 if requested else 200)
                if requested:
                    self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                left = end - start + 1
                self.send_header('Content-Length', str(left))
                self.send_header('Content-Type', 'audio/wav')
                self.send_header('Accept-Ranges', 'bytes')
                self.end_headers()
                if self.command != 'HEAD':
                    stream.seek(start)
                    while left:
                        data = stream.read(min(left, 256 * 1024))
                        if not data:
                            break
                        self.wfile.write(data)
                        left -= len(data)

        def _handle(self):
            try:
                self._route()
            except RequestError as exc:
                self._json({'error': str(exc)}, exc.status)
            except FileNotFoundError:
                self._json({'error': '这项课堂资料尚未生成。'}, 404)
            except classroom_voice.VoiceUnavailable as exc:
                self._json({'error': str(exc)}, 503)
            except ValueError as exc:
                self._json({'error': str(exc)}, 409)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        do_GET = do_HEAD = do_POST = do_DELETE = _handle

    return Server(('127.0.0.1', port), Handler)



def latest_narrated_course(private, team, role):
    """Find the newest autonomous release with playable narration for this team and role."""
    aliases={'support':{'SUPPORT','UTILITY'},'jungle':{'JUNGLE'},'top':{'TOP'},
             'mid':{'MID','MIDDLE'},'bot':{'BOT','BOTTOM','ADC'}}
    if team not in ('blue','red') or role not in aliases:
        raise ValueError('选择 blue 或 red，并填写 top、jungle、mid、bot 或 support。')
    team_id=100 if team=='blue' else 200
    releases=(private/'reasoning_sessions').glob('personal-*/release-audit.json')
    for release in sorted(releases,key=lambda p:p.stat().st_mtime_ns,reverse=True):
        session=release.parent
        base=private/(session.name+'-audio')
        candidates=[]
        for directory in [base, *sorted(private.glob(base.name+'-*'))]:
            try:
                binding=json.loads((directory/'course-binding.json').read_bytes())
                if isinstance(binding,dict) and binding.get('edition')=='complete_review':
                    candidates.append(directory)
            except (OSError,ValueError):
                continue
        if not candidates:
            continue
        try:
            audit=json.loads(release.read_bytes())
            if (audit.get('session')!=session.name or audit.get('autonomous_course_complete') is not True or
                    audit.get('planned')!=audit.get('finished')):
                continue
            summary=classroom_view.session_summary(session)
            if (summary['team']!=team_id or (summary['role'] or '').upper() not in aliases[role]
                    or not summary['stops'] or len(summary['stops'])!=audit['planned']):
                continue
            fingerprint=file_sha256(session/'manifest.json')
            candidates.sort(key=lambda p:not (p/'narration-audit.json').is_file())
            for engine in ('neural','system'):
                for audio in candidates:
                    if classroom_narration.track(audio,engine,summary,fingerprint,session):
                        return session,audio
        except (OSError,KeyError,TypeError,ValueError):
            continue
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', nargs='?', type=Path, default=DEFAULT_SESSION)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--latest', nargs=2, metavar=('TEAM','ROLE'), help='Prefer the latest fully audited and narrated local match for this team and role')
    parser.add_argument('--store', type=Path, help='Optional separate local dialogue store')
    parser.add_argument('--replay', type=Path, help='Matching original ROFL for the map clock')
    parser.add_argument('--narration', type=Path, help='Optional folder containing timed local course narration')
    parser.add_argument('--model-api', action='store_true', help='Answer classroom questions using the configured model API')
    parser.add_argument('--local-answers',action='store_true',help='Answer from the sealed lesson and local facts without connecting a model')
    parser.add_argument('--open-browser', action='store_true', help='Open the local lesson once the server is ready')
    parser.add_argument('--coach-edition', type=Path, help='Coach edition folder built for this course (default: newest matching one)')
    args = parser.parse_args()
    if args.latest:
        try:
            selected=latest_narrated_course(ROOT/'data/private',*args.latest)
        except ValueError as exc:
            parser.error(str(exc))
        if selected:
            args.session,args.narration=selected
        elif not (args.session/'manifest.json').is_file():
            parser.error('本机还没有这个位置的可播放课堂。用 scripts.review_match 生成一局，或用 scripts.publish_classroom_audio 给已有讲义配音。')
    if args.coach_edition is None:
        args.coach_edition = coach_edition.find_published(ROOT / 'data/private', args.session)
    model_api_factory = None
    if args.model_api:
        from lol_coach.model_api import ModelAPI
        model_api_factory = ModelAPI.from_env
    with make_server(args.session, args.port, store=args.store, replay=args.replay, narration=args.narration,
                     model_api_factory=model_api_factory,local_answers=args.local_answers,
                     coach_dir=args.coach_edition) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(url, flush=True)
        if args.open_browser:
            import webbrowser
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
