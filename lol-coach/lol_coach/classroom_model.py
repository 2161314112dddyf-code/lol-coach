"""Answer a player's submitted classroom questions against their sealed checkpoints."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from . import coach_edition, player_dialogue
from .model_api import ModelAPIError
from .classroom_edition import classroom_checkpoint, classroom_reason
from .scoped_coaching import classroom_turn


class ClassroomModel:
    def __init__(self, client_factory, session, store, chapters=None):
        self.client_factory = client_factory
        self.chapters = chapters or {}
        self.session = session
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='classroom-reply')
        self.lock = Lock()
        self.states = {}

    def schedule(self, step, request_id):
        with self.lock:
            if self.states.get(step) == (request_id, 'running', None):
                return
            self.states[step] = (request_id, 'running', None)
            self.pool.submit(self._answer, step, request_id)

    def status(self, step, request_id):
        with self.lock:
            state = self.states.get(step)
            if not state or state[0] != request_id:
                return {'api_status': 'waiting'}
            return {'api_status': state[1], **({'api_detail': state[2]} if state[2] else {})}

    def _answer(self, step, request_id):
        failure = None
        detail = None
        try:
            req = player_dialogue.pending_request(self.session, step, request_id, store=self.store)
            if req is None:
                return
            bundle,sealed=classroom_checkpoint(self.session,step)
            if sealed.get('schema') == 'personal-brief/v1':
                why = classroom_reason(self.session, step, sealed)
                sealed = {**sealed, 'recommendation': {'why': why}}
            question = req['messages'][-1]['content']
            reply=classroom_turn(self.client_factory,bundle['frame'],sealed,question)
            if reply['basis'] == 'limited':
                # Fact-checked answers stay first; the coach edition replaces only the short sealed fallbacks.
                coached = coach_edition.answer(self.chapters.get(step), question)
                if coached:
                    reply = dict(reply=coached, basis='limited', fact_refs=[])
            player_dialogue.submit_reply(self.session, step, request_id, reply, store=self.store)
        except ModelAPIError as exc:
            failure, detail = 'service_error', str(exc)
        except ValueError:
            failure = 'invalid_reply'
        except Exception:
            # Keep provider messages, headers and local paths out of the browser.
            failure = 'service_error'
        finally:
            with self.lock:
                if self.states.get(step) == (request_id, 'running', None):
                    if failure:
                        self.states[step] = (request_id, failure, detail)
                    else:
                        self.states.pop(step)

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
