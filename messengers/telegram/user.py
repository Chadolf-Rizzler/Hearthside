"""Telegram through Telethon, on a user account (a userbot).

The service runs a signed-in Telegram account of its own (created once with `python -m messengers.login`): it reads
the private chats it receives and answers there. This module is the synchronous face the channel loop uses
(`me`, `updates`, `send_message`, `send_typing`); Telethon itself is async, so one private event loop runs on its own
thread. Telethon is imported only when a client is built, so the rest of the stack (and the tests) works without it.
"""


from __future__ import annotations

import asyncio
import queue
import threading
import time


class TelegramError(RuntimeError):
    """A failed call: `retry_after` seconds for a flood wait, the error code, and a redacted sentence."""

    def __init__(self, message, retry_after=None, code=None):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


def _translate(error, session=""):
    """Telethon's error as a TelegramError; a session string never appears in one."""
    name = type(error).__name__
    if name in ("FloodWaitError", "FloodError"):
        return TelegramError("telegram: Too Many Requests",
                             retry_after=int(getattr(error, "seconds", 0) or 0) or 30, code=429)
    if name == "SessionPasswordNeededError":
        return TelegramError("the saved session needs its two-step password — run: python -m messengers.login")
    detail = str(error).strip()
    if session:
        detail = detail.replace(session, "<session>")
    return TelegramError(f"telegram: {name}{': ' + detail[:160] if detail else ''}")


class TelegramUserClient:
    """One signed-in Telegram account, and the handful of calls this channel needs."""

    def __init__(self, api_id, api_hash, session, timeout=40):
        self._api_id = int(api_id)
        self._api_hash = str(api_hash)
        self._session = str(session)
        self._timeout = timeout
        self._queue = queue.Queue()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="telegram-userbot")
        self._thread.start()
        self._client = None
        self._me = {}
        self._closed = False
        self._connect_lock = threading.Lock()

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    # ── the connection, made once ──
    def _ensure(self):
        if self._closed:
            raise TelegramError("the userbot client was closed")
        if self._client is not None:
            return
        with self._connect_lock:
            if self._client is None:
                self._call(self._connect())

    async def _connect(self):
        try:
            from telethon import TelegramClient, events
            from telethon.sessions import StringSession
        except ImportError:
            raise TelegramError("telethon is not installed — run: python -m pip install telethon") from None
        client = TelegramClient(StringSession(self._session), self._api_id, self._api_hash)
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            raise TelegramError("the saved session is not signed in — run: python -m messengers.login")

        async def as_update(event):
            """One incoming message as the channel's update shape (a dict with a "message"), or None."""
            message = event.message
            if message is None or event.out:
                return None
            sender = await event.get_sender()
            chat_type = "private" if event.is_private else ("group" if event.is_group else "channel")
            body = {
                "message_id": message.id,
                "chat": {"id": event.chat_id, "type": chat_type},
                "from": {"id": getattr(sender, "id", None), "is_bot": bool(getattr(sender, "bot", False))},
            }
            if message.message is not None:
                body["text"] = message.message
            if getattr(message, "fwd_from", None) is not None:
                body["forward_origin"] = {"type": "user"}
            if getattr(message, "via_bot_id", None):
                body["via_bot"] = {"id": message.via_bot_id}
            return {"update_id": message.id, "message": body}

        @client.on(events.NewMessage(incoming=True))
        async def _incoming(event):
            try:
                update = await as_update(event)
            except Exception:                     # one bad update never ends the client
                return
            if update is not None:
                self._queue.put(update)

        self._client = client
        me = await client.get_me()
        self._me = {"id": getattr(me, "id", 0), "username": getattr(me, "username", "") or ""}

    def _call(self, coro, timeout=None):
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
            return future.result(timeout or self._timeout)
        except TelegramError:
            raise
        except Exception as error:
            raise _translate(error, self._session) from None

    # ── what the channel calls ──
    def me(self):
        self._ensure()
        return dict(self._me)

    def updates(self, offset=0, timeout=25):
        """The next incoming message, waiting up to `timeout` seconds; [] when nothing arrives."""
        if self._closed:
            return []
        self._ensure()
        deadline = time.monotonic() + max(0, int(timeout))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            try:
                return [self._queue.get(timeout=min(1.0, remaining))]
            except queue.Empty:
                continue

    def send_message(self, chat_id, text, silent=False):
        async def send():
            await self._client.send_message(int(chat_id), str(text), silent=bool(silent), link_preview=False)
            return True
        self._ensure()
        return self._call(send())

    def send_typing(self, chat_id):
        async def typing():
            await self._client.action(int(chat_id), "typing")
            return True
        self._ensure()
        return self._call(typing())

    def close(self):
        """Disconnect the account and stop the private event loop."""
        self._closed = True
        client = self._client
        self._client = None
        if client is not None:
            try:
                self._call(client.disconnect(), timeout=10)
            except Exception:
                pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass
