"""A fake Telegram Bot API and a fake brain link: the messenger tests never touch the network or a real bot."""

import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@contextlib.contextmanager
def serve_bot_api(answer=None):
    """A stand-in for api.telegram.org on 127.0.0.1: POST /bot<token>/<method> with a JSON body, answering
    {"ok": true, "result": answer(method, params)}. Yields (base url, the calls it received), so a test can point
    HEARTHSIDE_TELEGRAM_API_BASE at it and check an end-to-end call without the network."""
    answer = answer or (lambda method, params: {"username": "fake_bot"} if method == "getMe" else True)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                params = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                params = {}
            method = self.path.rsplit("/", 1)[-1]
            calls.append({"path": self.path, "method": method, "params": params})
            data = json.dumps({"ok": True, "result": answer(method, params)}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", calls
    finally:
        server.shutdown()
        server.server_close()


class FakeTelegram:
    """Records what a channel sends and replays scripted updates (one batch per getUpdates call)."""

    def __init__(self, updates=None, me=None, error=None):
        self.batches = [list(batch) for batch in (updates if updates is not None else [[]])]
        self.me_result = {"id": 1, "username": "hearthside_bot"} if me is None else me
        self.error = error                    # a TelegramError raised by the next getUpdates
        self.sent = []                        # [{"chat_id", "text", "silent"}]
        self.typing = []
        self.update_calls = 0
        self.poll_timeouts = []

    def me(self):
        return dict(self.me_result)

    def updates(self, offset, timeout=25):
        self.update_calls += 1
        self.poll_timeouts.append(timeout)
        if self.error is not None:
            error, self.error = self.error, None
            raise error
        return self.batches.pop(0) if self.batches else []

    def send_message(self, chat_id, text, silent=False):
        self.sent.append({"chat_id": chat_id, "text": text, "silent": silent})
        return {"message_id": len(self.sent)}

    def send_typing(self, chat_id):
        self.typing.append(chat_id)
        return True


class FakeBrain:
    """One canned answer per ask(), and every question it was asked."""

    def __init__(self, answer=None, error=None):
        self.answer = answer if answer is not None else {
            "turn_id": "fake", "surface": '[casual_happy]"Hello there."', "deep_speech": "", "deep_raw": "",
            "error": "", "complete": True}
        self.error = error
        self.asked = []
        self.timeouts = []

    def ask(self, text, timeout=180.0, idle_timeout=60.0, turn_id=None):
        if self.error is not None:
            raise self.error
        self.asked.append(text)
        self.timeouts.append(timeout)
        return dict(self.answer)
