"""Messaging channel: the same conversation from a phone, through a dedicated Telegram bot account.

Long polling (getUpdates) only: no webhook, no port open to the Internet. Off by default. It answers
only the numeric account ids the person allowed, in a private chat, in plain text. Everything else
(groups, channels, bots, forwards, inline bots, photos, stickers, voice...) is refused: silently for
strangers (the last one is shown in the settings page, to allow it), with a short notice for an
allowed account. Rate and length limits per account.

The token is the bot's whole identity and sits in every request URL: httpx's request log is silenced,
errors are codes (like llm.py), and it is never sent to the page.

Replies are plain text (no parse_mode) with link previews off: a preview would make Telegram's servers
fetch any address the model wrote (a document could plant one). Messages she starts herself (muse,
tool results) need the person's consent, respect quiet hours and a daily cap; reminders always go out.

The person's messages go through Chat.send(): same history, memory and relationship count as the page.
"""

import asyncio
import contextlib
import logging
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import httpx
from pydantic import Field, TypeAdapter

from ..atomic import atomic_write, load_json
from ..content.schemas import Strict
from ..actions.reminders import Fired, zone

log = logging.getLogger(__name__)
# Its INFO line is the request URL, the token included. httpcore's debug lines carry no URL.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"
POLL = 25  # seconds a getUpdates call waits for news
LONGEST = 4096  # Telegram's limit for one message
TOKEN = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{30,64}$")
# Present on a forwarded message or one sent through an inline bot: not the person's own words.
FOREIGN = {"forward_origin", "forward_from", "forward_from_chat", "forward_date", "forward_sender_name",
           "forward_signature", "is_automatic_forward", "via_bot", "sender_chat"}
TERMINAL = {"done", "interrupted", "error"}  # chat.TERMINAL (chat imports this module)


class TelegramError(Exception):
    """`code` is a stable id the page translates. Never carries the URL (it holds the token)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class State(Strict):
    offset: int = 0  # next update to fetch: saved before handling, so a crash never answers twice
    day: str = ""  # the person's date of `sent`
    sent: int = 0  # spontaneous messages sent that day
    refused_id: int | None = None  # the last stranger who wrote in private (to allow from the page)
    refused_name: str = Field("", max_length=64)


States = TypeAdapter(State)


class Telegram:
    def __init__(self, settings, http: httpx.AsyncClient, chat, path: Path):
        self.settings, self.http, self.chat, self.path = settings, http, chat, Path(path)
        self.state: State = load_json(self.path, States, State())
        self.error, self.bot = "", ""  # last error code, the bot's @username once known
        self.connected = False
        self._wake = asyncio.Event()
        self._recent: dict[int, deque[float]] = {}  # per account: times of its last messages
        self._warned: dict[int, float] = {}  # per account: when it was last told to slow down
        self._tasks: set[asyncio.Task] = set()

    @property
    def conf(self):
        return self.settings.value.telegram

    def ready(self) -> bool:
        return self.conf.enabled and bool(self.conf.token)

    def changed(self) -> None:
        """Settings changed: a new token is a new bot."""
        self.bot, self.error, self.connected = "", "", False
        self._wake.set()

    def _save(self) -> None:
        try:
            atomic_write(self.path, self.state.model_dump_json())
        except OSError:
            log.exception("cannot save the messaging state")

    def text(self, key: str) -> str:
        """A fixed message (refusals, the test): UI strings in the language she speaks."""
        s = self.settings.value
        return self.chat.content.get("languages", s.ui_language or s.speech_language).ui.get(key, key)

    # --- the Bot API ---
    async def call(self, method: str, wait: float = 15.0, **params):
        token = self.conf.token
        if not token:
            raise TelegramError("no_token")
        try:
            r = await self.http.post(f"{API}/bot{token}/{method}", json=params,
                                     timeout=httpx.Timeout(wait, connect=min(10.0, wait)))
        except httpx.TimeoutException:
            raise TelegramError("timeout") from None
        except httpx.RequestError:
            raise TelegramError("unreachable") from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if isinstance(body, dict) and body.get("ok") is True:
            return body.get("result")
        status = body.get("error_code", r.status_code) if isinstance(body, dict) else r.status_code
        raise TelegramError({401: "auth", 404: "auth", 403: "blocked", 409: "conflict", 429: "rate_limited"}
                            .get(status, "failed"))

    async def send(self, chat_id: int, text: str) -> None:
        text = text.strip()
        while text:
            part, text = text[:LONGEST], text[LONGEST:]
            await self.call("sendMessage", chat_id=chat_id, text=part, link_preview_options={"is_disabled": True})

    async def send_all(self, text: str) -> int:
        """To every allowed account. Returns how many got it."""
        sent = 0
        for uid in self.conf.allowed:
            try:
                await self.send(uid, text)
                sent += 1
            except TelegramError as e:  # 403: the person never started the bot, or blocked it
                log.warning("messaging: cannot write to an allowed account: %s", e.code)
                self.error = e.code
        return sent

    # --- polling ---
    async def run(self) -> None:
        backoff = 5.0
        while True:
            self._wake.clear()
            if not self.ready() or self.error == "auth":  # a wrong token waits for new settings
                self.connected = False
                await self._wake.wait()
                continue
            poll = asyncio.create_task(self._poll())
            wake = asyncio.create_task(self._wake.wait())
            await asyncio.wait({poll, wake}, return_when=asyncio.FIRST_COMPLETED)
            wake.cancel()
            if not poll.done():  # settings changed mid-poll
                poll.cancel()
                await asyncio.wait([poll])
                continue
            try:
                poll.result()
                backoff = 5.0
            except TelegramError as e:
                self.connected, self.error = False, e.code
                log.warning("messaging: %s", e.code)
                if e.code != "auth":
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), 30.0 if e.code == "conflict" else backoff)
                    backoff = min(backoff * 2, 60.0)
            except Exception:  # never stops the channel
                log.exception("messaging poll failed")
                await asyncio.sleep(backoff)

    async def _poll(self) -> None:
        if not self.bot:
            self.bot = str((await self.call("getMe")).get("username", ""))
        updates = await self.call("getUpdates", wait=POLL + 15, offset=self.state.offset, timeout=POLL,
                                  allowed_updates=["message"])
        self.connected, self.error = True, ""
        if not isinstance(updates, list) or not updates:
            return
        self.state.offset = max(u.get("update_id", 0) for u in updates) + 1
        self._save()  # first: a crash while answering never answers twice
        for u in updates:
            self._spawn(self.handle(u))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def handle(self, update: dict) -> None:
        try:
            await self._handle(update)
        except TelegramError as e:
            log.warning("messaging: cannot answer: %s", e.code)
        except Exception:
            log.exception("messaging: message handling failed")

    async def _handle(self, update: dict) -> None:
        msg = update.get("message")
        if not isinstance(msg, dict):
            return
        sender, where = msg.get("from") or {}, msg.get("chat") or {}
        uid = sender.get("id")
        if where.get("type") != "private" or sender.get("is_bot") is not False or not isinstance(uid, int) \
                or where.get("id") != uid:
            return  # groups, channels, bots: never answered
        if uid not in self.conf.allowed:  # a stranger: no answer, shown in the settings page
            name = " ".join(str(sender.get(k, "")) for k in ("first_name", "last_name")).strip()[:64]
            if (self.state.refused_id, self.state.refused_name) != (uid, name):  # a flood writes once
                self.state.refused_id, self.state.refused_name = uid, name
                self._save()
            return
        text = msg.get("text")
        if not isinstance(text, str) or FOREIGN & msg.keys():
            await self.send(uid, self.text("telegram.text_only"))
            return
        if text.strip() == "/start":
            await self.send(uid, self.text("telegram.hello"))
            return
        if len(text) > self.conf.max_length:
            await self.send(uid, self.text("telegram.too_long"))
            return
        now = time.monotonic()
        recent = self._recent.setdefault(uid, deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        if len(recent) >= self.conf.per_minute:
            if now - self._warned.get(uid, -60.0) > 60:  # told once a minute, not per message
                self._warned[uid] = now
                await self.send(uid, self.text("telegram.slow_down"))
            return
        recent.append(now)
        await self.converse(uid, text.strip())

    async def converse(self, uid: int, text: str) -> None:
        """One turn, as if typed on the page: the open page sees it too. Each companion message is sent
        once complete: the quick reply does not wait for the considered follow-up."""
        page = self.chat.reminders
        page.broadcast({"type": "message", "role": "user", "text": text, "via": "telegram"})
        # First, before any network wait: messages of one batch keep their order in the history.
        events = await self.chat.send(text, via="telegram")
        self._spawn(self._typing(uid))
        page.broadcast({"type": "turn", "via": "telegram"})
        parts: list[str] = []

        async def flush():
            said, parts[:] = "".join(parts), []
            if said.strip():
                await self.send(uid, said)

        while True:
            event = await events.get()
            page.broadcast(event)
            kind = event["type"]
            if kind == "delta":
                parts.append(event["text"])
            elif kind == "considered":
                await self.send(uid, event["text"])
            elif kind in ("replied", "turn") or kind in TERMINAL:
                if kind == "error" and not "".join(parts).strip():
                    await self.send(uid, self.text("telegram.error"))
                await flush()
            if kind in TERMINAL:
                return

    async def _typing(self, uid: int) -> None:
        with contextlib.suppress(TelegramError):
            await self.call("sendChatAction", chat_id=uid, action="typing")

    # --- messages she starts ---
    def quiet(self, now: datetime | None = None) -> bool:
        c = self.conf
        local = (now or datetime.now(timezone.utc)).astimezone(zone(self.settings.value.timezone)).strftime("%H:%M")
        if c.quiet_start == c.quiet_end:
            return False
        if c.quiet_start < c.quiet_end:
            return c.quiet_start <= local < c.quiet_end
        return local >= c.quiet_start or local < c.quiet_end  # across midnight

    def _today(self, now: datetime) -> str:
        return f"{now.astimezone(zone(self.settings.value.timezone)):%Y-%m-%d}"

    def sent_today(self, now: datetime | None = None) -> int:
        return self.state.sent if self.state.day == self._today(now or datetime.now(timezone.utc)) else 0

    async def relay(self, texts: list[str], now: datetime | None = None, gated: bool = True) -> bool:
        """A message she started (muse, tool results) while no page is on screen. gated=False: the answer
        to something asked here (tool results), sent like any reply and not counted."""
        now = now or datetime.now(timezone.utc)
        c = self.conf
        if not gated:
            return self.ready() and bool(await self.send_all("\n\n".join(texts)))
        if not self.ready() or not c.spontaneous or self.quiet(now) or self.sent_today(now) >= c.daily_cap:
            return False
        if not await self.send_all("\n\n".join(texts)):
            return False
        self.state.day, self.state.sent = self._today(now), self.sent_today(now) + 1
        self._save()
        return True

    # --- reminders: a delivery channel, never limited ---
    def available(self) -> bool:
        return self.ready() and bool(self.conf.allowed) and self.error != "auth"

    async def offer(self, item: Fired, kind: str) -> bool:
        label = {"due": "reminders.now", "late": "reminders.late", "missed": "reminders.missed"}[kind]
        if not await self.send_all(f"{self.text(label)} {item.text} ({item.due:%Y-%m-%d %H:%M})"):
            return False
        self.chat.reminders.delivered([item.id], speak=False)  # her message here is the whole delivery
        return True

    # --- the settings page ---
    def status(self) -> dict:
        c = self.conf
        state = ("off" if not c.enabled else "no_token" if not c.token else "error" if self.error
                 else "ok" if self.connected else "connecting")
        refused = None if self.state.refused_id is None or self.state.refused_id in c.allowed else \
            {"id": self.state.refused_id, "name": self.state.refused_name}
        return {**c.model_dump(exclude={"token"}), "has_token": bool(c.token), "state": state, "error": self.error,
                "bot": self.bot, "refused": refused, "sent_today": self.sent_today()}

    async def test(self) -> dict:
        """The test button: is the token right, and does a message reach each allowed account?"""
        try:
            me = await self.call("getMe")
        except TelegramError as e:
            return {"ok": False, "error": e.code, "sent": 0}
        if self.error == "auth":
            self.changed()  # the token works now: polling resumes
        self.bot = str(me.get("username", ""))
        sent, failures = 0, []
        for uid in self.conf.allowed:
            try:
                await self.send(uid, self.text("telegram.test_message"))
                sent += 1
            except TelegramError as e:
                failures.append(e.code)
        return {"ok": not failures, "bot": self.bot, "sent": sent, "error": failures[0] if failures else ""}

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
