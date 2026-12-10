"""The messenger service (`python -m messengers`): one channel loop, a small localhost status server, hot reload.

The launcher starts it like any other service and watches `/health`, whose `light` is the console row and the
`hearthside check` line. Its HTTP server listens on 127.0.0.1 only: Telegram is reached by long polling, so no
port of hers is ever exposed.
"""


from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hearthside import config as her_config
from hearthside import paths
from messengers import config
from messengers.brain import BrainLink
from messengers.telegram.adapter import TelegramChannel


class MessengerService:
    """The config, the channel it runs, and what the console and the page read."""

    def __init__(self, root=None, log=print, brain_url=None, channel_factory=None):
        self.root = paths.ROOT if root is None else root
        self.settings = lambda: config.current(self.root)          # mtime-gated, last-good retained
        self.log = log
        self.brain_url = brain_url or self._brain_url()
        self.channel = None
        self._thread = None
        self._stop = None
        self._sig = None
        self._factory = channel_factory or self._channel

    def _brain_url(self):
        port = her_config.her_port("brain_port", 5202, self.root)
        return her_config.get("BRAIN_URL", f"http://127.0.0.1:{port}")

    def _channel(self, settings):
        return TelegramChannel(settings, BrainLink(self.brain_url), log=self.log)

    # ── lifecycle ──
    def refresh(self):
        """Start, keep or stop the channel, following the config file (allowlist and token changes apply live)."""
        doc = self.settings()
        port = (doc.get("telegram") or {}).get("port")
        sig = (config.channel_enabled(doc), str((doc.get("credentials") or {}).get("session") or ""), port)
        if sig == self._sig:
            return
        self._quit()
        self._sig = sig
        if not sig[0]:
            return
        channel = self._factory(self.settings)
        stop = threading.Event()
        thread = threading.Thread(target=self._run, args=(channel, stop), daemon=True, name="messengers-telegram")
        self.channel, self._stop, self._thread = channel, stop, thread
        thread.start()

    def _run(self, channel, stop):
        try:
            channel.start(stop)
        except Exception as error:
            self.log(f"[messengers] {channel.name} stopped: {type(error).__name__}: "
                     f"{config.redact(error, (self.settings().get('credentials') or {}).get('session'))}", flush=True)

    def _quit(self):
        stop, channel, thread = self._stop, self.channel, self._thread
        self.channel, self._stop, self._thread = None, None, None
        if stop is not None:
            stop.set()
        if channel is not None:
            try:
                channel.stop()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=2)

    def close(self):
        self._quit()

    # ── what the launcher, the brain and the page read ──
    def status(self):
        doc = self.settings()
        channel = self.channel.status() if self.channel is not None else {
            "name": "telegram", "connected": False, "username": "", "last_error": "", "allowed": 0}
        return {"ok": True, "enabled": bool(doc.get("enabled")), "running": self.channel is not None,
                "configured": config.channel_enabled(doc), "channels": {"telegram": channel},
                "session_set": config.credentials_complete(doc)}

    def light(self):
        """The console row: an actionable sentence whenever it is not simply connected."""
        doc = self.settings()
        telegram = doc.get("telegram") or {}
        if not doc.get("enabled") or not telegram.get("enabled"):
            return {"level": "warn", "detail": "off (Text her is disabled)"}
        if not config.credentials_complete(doc):
            return {"level": "err", "detail": "no userbot login saved — run python -m messengers.login"}
        if not telegram.get("allowed_user_ids"):
            return {"level": "err", "detail": "no allowed user id: nobody can message her yet"}
        channel = self.status()["channels"]["telegram"]
        if channel.get("connected"):
            return {"level": "ok", "detail": f"connected as @{channel['username']}"}
        return {"level": "warn", "detail": channel.get("last_error") or "connecting to Telegram…"}

    def notify_proactive(self, text):
        channel = self.channel
        return bool(channel is not None and channel.notify_proactive(text))

    def notify(self, text, reason=""):
        """A line the person asked to be told (a reminder), past the channel's quiet hours and caps."""
        channel = self.channel
        line = str(text or "").strip()
        if channel is None or not line:
            return False
        return bool(channel.notify(line))

    def send_test(self, chat_id=None):
        channel = self.channel
        if channel is None:
            return {"ok": False, "error": "The messenger service is not running (is Text her enabled?)."}
        return channel.send_test(chat_id)

    # ── the localhost server ──
    def serve(self):
        doc = self.settings()
        port = config.service_port(doc)
        handler = _handler_for(self)
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as error:
            self.log(f"[messengers] cannot listen on 127.0.0.1:{port}: {error}", flush=True)
            raise SystemExit(1) from None
        self.refresh()
        reloader = threading.Thread(target=self._reload_loop, daemon=True, name="messengers-config")
        reloader.start()
        self.log(f"[messengers] listening on http://127.0.0.1:{port} (status), poll loop "
                 f"{'on' if self.channel is not None else 'off'}", flush=True)
        try:
            server.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            self.close()
            server.server_close()
            self.log("[messengers] stopped", flush=True)

    def _reload_loop(self):
        while True:
            time.sleep(1.0)
            try:
                self.refresh()
            except Exception as error:
                self.log(f"[messengers] reload failed: {type(error).__name__}: {error}", flush=True)


def _handler_for(service):
    class Handler(_Handler):
        pass
    Handler.service = service
    return Handler


class _Handler(BaseHTTPRequestHandler):
    """Four small endpoints on 127.0.0.1: health, status, one test message, one proactive line."""

    service = None

    def log_message(self, *args):
        pass                                          # no request line: it would be noise, and never a secret

    def _answer(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        try:
            length = min(65536, int(self.headers.get("Content-Length") or 0))
        except (TypeError, ValueError):
            return {}
        if length <= 0:
            return {}
        try:
            value = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, UnicodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def do_GET(self):
        if self.path.startswith("/health"):
            return self._answer({"ok": True, "app": her_config.APP, "light": self.service.light()})
        if self.path.startswith("/status"):
            return self._answer(self.service.status())
        self._answer({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        value = self._body()
        if self.path.startswith("/test"):
            chat_id = value.get("chat_id")
            return self._answer(self.service.send_test(int(chat_id) if chat_id else None))
        if self.path.startswith("/proactive"):
            text = str(value.get("text") or "").strip()
            if not text:
                return self._answer({"ok": False, "error": "text is required"}, 400)
            return self._answer({"ok": True, "sent": self.service.notify_proactive(text)})
        if self.path.startswith("/notify"):
            text = str(value.get("text") or "").strip()
            if not text:
                return self._answer({"ok": False, "error": "text is required"}, 400)
            return self._answer({"ok": True, "sent": self.service.notify(text, value.get("reason"))})
        self._answer({"ok": False, "error": "not found"}, 404)


def main():
    MessengerService().serve()
