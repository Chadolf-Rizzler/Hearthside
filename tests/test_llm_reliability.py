"""Model calls that never answer, die mid-stream, or leave an entry in flight: the counter comes back to zero,
the turn ends with a visible error, the forced switch really switches, and a dropped turn says so.
Offline: real loopback sockets, no provider, no GPU."""
import contextlib
import json
import socket
import threading
import tempfile
import unittest
from pathlib import Path

import requests
from flask import Flask, jsonify
from flask import request as flask_request

from brain.inflight import InflightMeter
from brain.llm_client import call_timeouts, load_config
from brain.roles import register_roles
from memory.service import MemoryRuntime
from tests._context_support import fake_context
from tests.test_ctx_wiring import _app_context, _namespace, _root
from tests.test_runtime import FakeSocket
from hearthside import config as app_config

SMALL, BIG = 'small-model', 'big-model'


class SilentServer:
    """Accepts connections and never sends a byte: the provider the QA run met (its /v1/models answered)."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1"
        self.conns = []
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.stopped.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with contextlib.suppress(OSError):
                conn.recv(65536)          # read the request, answer nothing, keep the connection open
            self.conns.append(conn)

    def close(self):
        self.stopped.set()
        for conn in self.conns:
            with contextlib.suppress(OSError):
                conn.close()
        with contextlib.suppress(OSError):
            self.sock.close()
        self.thread.join(timeout=2)


class DyingServer:
    """Speaks SSE, sends one chunk, then drops the connection mid-stream: no completion marker ever comes."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1"
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            with contextlib.suppress(OSError):
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                             b"Transfer-Encoding: chunked\r\n\r\n")
                row = json.dumps({"choices": [{"delta": {"content": "status: ok"}, "finish_reason": None}]})
                body = ("data: " + row + "\n\n").encode()
                conn.sendall(f"{len(body):x}\r\n".encode() + body + b"\r\n")
            # no [DONE], no terminal chunk: the connection just closes

    def close(self):
        with contextlib.suppress(OSError):
            self.sock.close()
        self.thread.join(timeout=2)


class TricklingServer:
    """Sends its headers and one chunk, then keeps the connection open in silence: the answer stalls."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1"
        self.conn = None
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            self.conn, _ = self.sock.accept()
        except OSError:
            return
        with contextlib.suppress(OSError):
            self.conn.recv(65536)
            row = json.dumps({"choices": [{"delta": {"content": "status: ok"}, "finish_reason": None}]})
            body = ("data: " + row + "\n\n").encode()
            self.conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                              b"Transfer-Encoding: chunked\r\n\r\n" + f"{len(body):x}\r\n".encode() + body + b"\r\n")
        self.stopped.wait(30)          # then nothing at all

    def close(self):
        self.stopped.set()
        with contextlib.suppress(OSError):
            if self.conn is not None:
                self.conn.close()
        with contextlib.suppress(OSError):
            self.sock.close()
        self.thread.join(timeout=2)


class SlowServer:
    """Speaks SSE slowly but steadily: one chunk every `interval` s, then [DONE]. Alive, just slow."""

    def __init__(self, chunks=5, interval=0.4):
        self.chunks, self.interval = chunks, interval
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1"
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.sock.accept()
        except (socket.timeout, OSError):
            return
        with conn:
            with contextlib.suppress(OSError):
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                             b"Transfer-Encoding: chunked\r\n\r\n")
                for index in range(self.chunks):
                    if self.stopped.wait(self.interval):
                        return
                    # a real surface answer opens with "status:"; anything else is held by the spoken-text filter
                    content = "status: ok" if index == 0 else f" word{index}"
                    row = json.dumps({"choices": [{"delta": {"content": content}, "finish_reason": None}]})
                    body = ("data: " + row + "\n\n").encode()
                    conn.sendall(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                done = b"data: [DONE]\n\n"
                conn.sendall(f"{len(done):x}\r\n".encode() + done + b"\r\n0\r\n\r\n")

    def close(self):
        self.stopped.set()
        with contextlib.suppress(OSError):
            self.sock.close()
        self.thread.join(timeout=2)


class QueuedSocket(FakeSocket):
    """start_background_task only queues: five messages arrive before any turn runs."""

    def __init__(self):
        super().__init__()
        self.tasks = []

    def start_background_task(self, target, *args, **kwargs):
        self.tasks.append((target, args, kwargs))

    def run_all(self):
        while self.tasks:
            target, args, kwargs = self.tasks.pop(0)
            target(*args, **kwargs)


class LlmReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'config').mkdir()
        self.meter = InflightMeter()
        self.memory = MemoryRuntime(self.root / 'data/memory/live', lambda events, chunk: {'native': True},
                                    lambda texts, task: [[1.] + [0.] * 767 for t in texts])
        self.local = threading.local()
        self.local.turn_id = ''
        self.manager = None

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def write_llm(self, base_url, timeouts=None):
        """A settings.json → llm the way the welcome form writes it, plus the optional call timeouts."""
        document = {'base_url': base_url,
                    'models': [{'name': SMALL}, {'name': BIG}],
                    'selections': {'surface': SMALL, 'deep': SMALL, 'reflection': SMALL, 'memory_write': SMALL}}
        if timeouts is not None:
            document['timeouts'] = timeouts
        app_config.write_section('llm', document, self.root)

    def install(self):
        ctx = fake_context(self.root, app=None, socketio=FakeSocket(), http=requests,
                           jsonify=lambda value: value, active_lock=threading.RLock())
        ctx.pick_stream = lambda parts, config, **kwargs: iter(['native'])
        ctx.openai_messages = lambda parts, **kwargs: [{'role': 'system', 'content': parts.get('system', '')},
                                                       {'role': 'user', 'content': parts['user_content']}]
        ctx.parse_surface_response = lambda raw: [{'speech': raw}]
        ctx.parse_response = lambda raw: [{'speech': 'hello'}]
        ctx.embed = lambda texts, task: [[1.] + [0.] * 767 for _ in texts]

        @contextlib.contextmanager
        def scope(phase, turn_id='', **kwargs):
            yield
        self.ctx = ctx
        self.manager = register_roles(ctx, self.memory, self.meter, scope, self.local)
        return self.manager

    def stream_in_a_thread(self, config, messages, budget_s=10.0):
        """Run one streamed chat; return (error, still running?). The thread is a daemon: a regression that
        blocks for the 600 s default read timeout cannot hold the suite."""
        outcome = {}

        def run():
            try:
                list(self.ctx.pick_stream({'user_content': messages, '_f_phase': 'surface'}, config))
                outcome['error'] = None
            except BaseException as error:          # the point is what the caller sees
                outcome['error'] = error

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=budget_s)
        return outcome.get('error'), thread.is_alive()

    # ── the silent provider: connect + first byte + total, then the counter comes back to zero ──
    def test_a_silent_provider_times_out_and_the_counter_returns_to_zero(self):
        server = SilentServer()
        self.addCleanup(server.close)
        self.write_llm(server.url, {'connect_s': 1, 'first_byte_s': 1, 'total_s': 5})
        self.install()
        error, blocked = self.stream_in_a_thread(self.ctx.available_models[SMALL], 'Hello')
        self.assertFalse(blocked, 'the call is still waiting on a provider that never answers')
        self.assertIsNotNone(error)
        self.assertEqual(getattr(error, 'timeout_kind', None), 'first_byte',
                         f'no timeout was reported: {error!r}')
        self.assertEqual(self.meter.summary()['active_requests'], 0,
                         'the in-flight counter was never released')

    # ── a slow but alive answer is not killed: a builder generation (~40 s) or a deep answer must get through ──
    def test_a_slow_but_answering_stream_is_never_cut_short(self):
        server = SlowServer(chunks=5, interval=0.3)          # ~1.5 s in total, well inside the budget
        self.addCleanup(server.close)
        self.write_llm(server.url, {'connect_s': 1, 'first_byte_s': 2, 'total_s': 5})
        self.install()
        chunks = []
        outcome = {}

        def run():
            try:
                for chunk in self.ctx.pick_stream({'user_content': 'Hello', '_f_phase': 'surface'},
                                                  self.ctx.available_models[SMALL]):
                    chunks.append(chunk)
                outcome['error'] = None
            except BaseException as error:
                outcome['error'] = error
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive(), 'a slow but alive stream was still running after 10 s')
        self.assertIsNone(outcome.get('error'), f'a slow but alive answer was killed: {outcome.get("error")!r}')
        self.assertEqual(''.join(chunks), 'status: ok word1 word2 word3 word4')
        self.assertEqual(self.meter.summary()['active_requests'], 0)

    def test_the_timeouts_are_read_from_settings_with_safe_defaults(self):
        server = SilentServer()
        self.addCleanup(server.close)
        self.write_llm(server.url, {'first_byte_s': 2})
        timeouts = call_timeouts(load_config(self.root))
        self.assertEqual(timeouts['first_byte_s'], 2)
        self.assertEqual(timeouts['connect_s'], 10)
        self.assertEqual(timeouts['total_s'], 300)
        # an absurd or absent value never disables the guard
        self.write_llm(server.url, {'connect_s': 0, 'first_byte_s': 'soon', 'total_s': 99999})
        timeouts = call_timeouts(load_config(self.root))
        self.assertGreaterEqual(timeouts['connect_s'], 1)
        self.assertEqual(timeouts['first_byte_s'], 60)
        self.assertLessEqual(timeouts['total_s'], 3600)

    # ── killed mid-stream: the counter still comes back to zero ──
    def test_a_stream_killed_mid_way_releases_the_counter(self):
        server = DyingServer()
        self.addCleanup(server.close)
        self.write_llm(server.url, {'connect_s': 1, 'first_byte_s': 1, 'total_s': 5})
        self.install()
        error, blocked = self.stream_in_a_thread(self.ctx.available_models[SMALL], 'Hello')
        self.assertFalse(blocked)
        self.assertIsNotNone(error)
        self.assertEqual(self.meter.summary()['active_requests'], 0)

    def test_a_stream_that_stalls_after_its_headers_times_out(self):
        server = TricklingServer()
        self.addCleanup(server.close)
        self.write_llm(server.url, {'connect_s': 1, 'first_byte_s': 1, 'total_s': 30})
        self.install()
        error, blocked = self.stream_in_a_thread(self.ctx.available_models[SMALL], 'Hello')
        self.assertFalse(blocked, 'the call is still waiting on a stream that went quiet')
        self.assertEqual(getattr(error, 'timeout_kind', None), 'first_byte', f'{error!r}')
        self.assertIn('stopped answering', str(getattr(error, 'provider_detail', '')))
        self.assertEqual(self.meter.summary()['active_requests'], 0)

    def test_a_stream_the_turn_stops_reading_releases_the_counter_at_once(self):
        server = TricklingServer()
        self.addCleanup(server.close)
        self.write_llm(server.url, {'connect_s': 1, 'first_byte_s': 30, 'total_s': 30})
        self.install()
        stream = self.ctx.pick_stream({'user_content': 'Hello', '_f_phase': 'surface'},
                                      self.ctx.available_models[SMALL])
        self.assertEqual(next(iter(stream)), 'status: ok')
        self.assertEqual(self.meter.summary()['active_requests'], 1)
        stream.close()                    # what a cancelled turn or a page that went away does
        self.assertEqual(self.meter.summary()['active_requests'], 0,
                         'closing the stream left its in-flight entry behind')

    # ── /api/llm/use at rest, and with X-Hearthside-Force while a leaked entry exists ──
    def llm_use(self, headers=None, body=None):
        app = Flask(__name__)
        ctx = fake_context(self.root, app=app, socketio=FakeSocket(), http=requests,
                           jsonify=jsonify, request=flask_request)
        ctx.role_manager = self.install()
        from brain.roles import _install_use
        _install_use(app, flask_request, jsonify, ctx)
        payload = body if body is not None else {'model': BIG}
        return app.test_client().post('/api/llm/use', json=payload,
                                      headers={'X-Hearthside-Action': 'llm-use', **(headers or {})})

    def leaked_entry(self):
        """A call begun by a thread that has ended: the counter says one is in flight, nothing is."""
        def begun():
            self.meter.begin('llm', SMALL, 'surface', turn_id='gone')
        thread = threading.Thread(target=begun)
        thread.start()
        thread.join()
        self.assertEqual(self.meter.summary()['active_requests'], 1)

    def test_llm_use_succeeds_at_rest(self):
        self.write_llm('http://127.0.0.1:1234/v1', {'connect_s': 1, 'first_byte_s': 1, 'total_s': 5})
        response = self.llm_use()
        self.assertEqual(response.status_code, 200, response.get_json())

    def test_llm_use_refuses_a_leaked_entry_without_force(self):
        self.write_llm('http://127.0.0.1:1234/v1', {'connect_s': 1, 'first_byte_s': 1, 'total_s': 5})
        self.leaked_entry()
        response = self.llm_use()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'model_busy')

    def test_llm_use_with_force_switches_despite_a_leaked_entry(self):
        self.write_llm('http://127.0.0.1:1234/v1', {'connect_s': 1, 'first_byte_s': 1, 'total_s': 5})
        self.leaked_entry()
        response = self.llm_use(headers={'X-Hearthside-Force': '1'})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['in_use']['surface'], BIG)
        self.assertEqual(self.meter.summary()['active_requests'], 0)

    # ── a turn that times out ends with a coded, translatable error and an end ──
    def turn_namespace(self, socket=None):
        ctx = _app_context(_root(tempfile.TemporaryDirectory()), socket or FakeSocket())
        parts = lambda text, **kwargs: {'system': 'SURFACE', 'user_content': text}
        ctx.build_surface_messages = parts
        ctx.build_messages = parts
        ctx.mark_complete = lambda turn_id: None
        ctx.tools_after_turn = lambda *args: None
        ns = _namespace(ctx)
        ns['AVAILABLE_MODELS'] = {'fixture': {}}
        ns['_pick_stream'] = None
        return ns

    def test_a_timeout_ends_the_turn_with_a_coded_error(self):
        class ReadTimeout(requests.exceptions.ReadTimeout):
            pass
        socket = FakeSocket()
        ns = self.turn_namespace(socket)

        def fail(parts, config, **kwargs):
            error = ReadTimeout('Read timed out.')
            error.timeout_kind = 'first_byte'
            error.provider_detail = 'Your model server: no answer from http://127.0.0.1:1234/v1 in time'
            raise error
        ns['_pick_stream'] = fail
        ns['_find_turn'] = lambda tid: {'turn_id': tid, 'f_user_text': 'Hi', 'reply_lang': 'en',
                                        'reply_lang_reason': 'detected'}
        ns['update_turn_surface'] = lambda *args: None
        ns['update_turn_deep'] = lambda *args: None
        entry = {'cancel': threading.Event(), 'reason': None, 'sid': 'sid-1'}
        ns['_ws_active']['turn-1'] = entry
        try:
            ns['_ws_run_generation']('sid-1', 'turn-1', 'Hi', 'fixture', 'fixture', entry)
        finally:
            ns['_ws_active'].clear()
        errors = [payload for name, payload, _ in socket.emits if name == 'error']
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]['code'], 'use.dialog.model_timeout')
        self.assertIn('no answer', errors[0]['message'])
        self.assertIn('end', [name for name, _, _ in socket.emits])
        # the next turn works: the same page sends again and this one finishes normally
        socket.emits.clear()
        ns['_pick_stream'] = lambda parts, config, **kwargs: iter(['status: ok\ntone: casual_neutral\nmode: say\nreply: "Hi there."'])
        entry = {'cancel': threading.Event(), 'reason': None, 'sid': 'sid-1'}
        ns['_ws_active']['turn-2'] = entry
        try:
            ns['_ws_run_generation']('sid-1', 'turn-2', 'Hello again', 'fixture', 'fixture', entry)
        finally:
            ns['_ws_active'].clear()
        names = [name for name, _, _ in socket.emits]
        self.assertNotIn('error', names, socket.emits)
        self.assertEqual(names[-1], 'end')
        self.assertIn('surface_done', names)

    # ── five rapid messages: one turn wins, the four dropped turns say so ──
    def test_five_rapid_messages_keep_one_turn_and_report_four_drops(self):
        socket = QueuedSocket()
        ns = self.turn_namespace(socket)
        ns['_save_history'] = lambda: None
        created = []

        def create_turn(turn_id, user_message):
            turn = {'turn_id': turn_id, 'user': user_message}
            created.append(turn)
            ns['CONVERSATION_HISTORY'].append(turn)
            return turn
        ns['create_turn'] = create_turn
        completed = []

        def run_generation(sid, turn_id, text, model_key, deep_model_key, entry):
            if entry['cancel'].is_set():
                return                        # the real pipeline returns at its first cancel check
            completed.append(turn_id)
        ns['ctx'].run_generation = run_generation
        ns['CONVERSATION_HISTORY'].clear()
        ns['_ws_active'].clear()
        try:
            for index in range(5):
                ns['_start_message_gen']('sid-1', f'message {index}', '', 'fixture', 'fixture')
            self.assertEqual(len(ns['_ws_active']), 5)
            self.assertEqual([name for name, _, _ in socket.emits].count('superseded'), 4)
            dropped = {payload['turn_id'] for name, payload, _ in socket.emits if name == 'superseded'}
            self.assertTrue(dropped.isdisjoint({created[-1]['turn_id']}))
            socket.run_all()
            self.assertEqual(completed, [created[-1]['turn_id']])
            self.assertEqual([t['turn_id'] for t in ns['CONVERSATION_HISTORY']], [created[-1]['turn_id']])
        finally:
            ns['_ws_active'].clear()
            ns['CONVERSATION_HISTORY'].clear()


if __name__ == '__main__':
    unittest.main()
