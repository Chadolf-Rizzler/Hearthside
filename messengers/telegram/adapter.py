"""The Telegram channel: default deny, text only, one turn at a time, and never a crash on a bad update."""


from __future__ import annotations

import threading
import time
from collections import deque

from messengers import config
from messengers.base import Channel
from messengers.brain import BrainError
from messengers.telegram.user import TelegramError, TelegramUserClient
from messengers.text import reply_text, split_message

# Replies to a message she cannot take (v1 is text only). Kept in English for now: they are channel plumbing,
# not her words, and they never reveal anything about the machine.
MESSAGES = {
    "non_text": "I can only read text here for now — no voice notes, pictures or files.",
    "too_long": "That is too long for me to read in one message (about {limit} characters at most).",
    "rate_limited": "One moment — give me a little less at a time.",
    "offline": "I can't reach my thoughts right now. Try again in a moment.",
    "no_reply": "…",
    "error": "Something went wrong on my side: {error}",
    "test": "This is a test message from Hearthside. If you can read this, the link works.",
}
RETRY_AFTER_MAX = 120
TYPING_EVERY_S = 4.5
REPLY_TIMEOUT_S = 180.0       # one turn on a local model can take a while
IDLE_TIMEOUT_S = 60.0         # no event at all for this long: a newer input took the turn over
FORWARD_KEYS = ("forward_origin", "forward_from", "forward_from_chat", "forward_date", "forward_sender_name")


def backoff_delay(attempt, base=1.0, cap=60.0):
    """Seconds to wait after `attempt` consecutive failures: 1, 2, 4 … capped, no jitter (a restart starts over)."""
    return min(cap, base * (2 ** max(0, int(attempt))))


class TelegramChannel(Channel):
    """Long polling, an allowlist, and one brain turn per message."""

    name = "telegram"

    def __init__(self, settings, brain=None, api_factory=None, log=print, sleep=time.sleep,
                 clock=time.monotonic, today=None):
        self._settings = settings
        self._brain = brain
        self._api_factory = api_factory or TelegramUserClient
        self._log = log
        self._sleep = sleep
        self._clock = clock
        self._today = today or (lambda: time.strftime("%Y-%m-%d"))
        self._api = None
        self._api_token = None
        self._stop = threading.Event()
        self._sent = {}
        self._connected = False
        self._username = ""
        self.last_error = ""
        self._proactive_day = ""
        self._proactive_count = 0

    # ── what the console, the page and `hearthside check` read ──
    def status(self):
        allowed = (self._settings().get("telegram") or {}).get("allowed_user_ids") or []
        return {"name": self.name, "connected": bool(self._connected and self._username),
                "username": self._username, "last_error": config.redact(self.last_error), "allowed": len(allowed)}

    # ── the Telethon userbot, remade when the saved login changes ──
    def api(self):
        credentials = self._settings().get("credentials") or {}
        key = (credentials.get("api_id") or 0, credentials.get("api_hash") or "", credentials.get("session") or "")
        if not key[0] or not key[1] or not key[2]:
            raise TelegramError("no userbot login saved — run: python -m messengers.login")
        if self._api is None or key != self._api_token:
            if self._api is not None:
                try:
                    self._api.close()
                except Exception:
                    pass
            self._api, self._api_token = self._api_factory(*key), key
        return self._api

    # ── the loop ──
    def start(self, stop):
        self._stop = stop
        offset, failures = 0, 0
        cfg = self._settings()
        try:
            self._username = str((self.api().me() or {}).get("username") or "")
        except TelegramError as error:
            self.last_error = str(error)
        while not stop.is_set():
            try:
                updates = self.api().updates(offset, timeout=int(cfg.get("poll_timeout") or 25))
                failures = 0
                self._connected = True
                for update in updates or []:
                    if stop.is_set() or not isinstance(update, dict):
                        continue
                    offset = max(offset, int(update.get("update_id") or 0) + 1)
                    try:
                        self.handle_update(update)
                    except Exception as error:          # one bad update never ends the loop
                        self.last_error = config.redact(f"{type(error).__name__}: {error}")
                        self._log(f"[telegram] update failed: {self.last_error}")
            except TelegramError as error:
                self._connected = False
                self.last_error = config.redact(str(error))
                wait = min(RETRY_AFTER_MAX, int(error.retry_after)) if error.retry_after else backoff_delay(failures)
                failures += 1
                self._log(f"[telegram] {self.last_error}; retrying in {wait:.0f}s")
                stop.wait(wait)
            except Exception as error:
                self._connected = False
                self.last_error = config.redact(f"{type(error).__name__}: {error}")
                failures += 1
                wait = backoff_delay(failures)
                self._log(f"[telegram] {self.last_error}; retrying in {wait:.0f}s")
                stop.wait(wait)
            cfg = self._settings()

    def stop(self):
        self._stop.set()
        api, self._api = self._api, None
        if api is not None:
            try:
                api.close()
            except Exception:
                pass

    # ── one update ──
    def allowed(self, user_id):
        """Default deny: an empty allowlist lets nobody through, and only numeric ids count."""
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            return False
        ids = (self._settings().get("telegram") or {}).get("allowed_user_ids") or []
        return bool(ids) and user_id in ids

    def rate_ok(self, user_id):
        """A per-user sliding window; False means this message is dropped with one short notice."""
        limit = int((self._settings().get("telegram") or {}).get("messages_per_minute") or 10)
        window = 60.0
        now = self._clock()
        seen = self._sent.setdefault(user_id, deque())
        while seen and now - seen[0] > window:
            seen.popleft()
        if len(seen) >= limit:
            return False
        seen.append(now)
        return True

    def handle_update(self, update):
        """Handle one update; returns why it was dropped ("ignored", "group", "bot", "forward", "denied", …)."""
        message = update.get("message") if isinstance(update, dict) else None
        if not isinstance(message, dict):
            return "ignored"
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        if chat.get("type") != "private":
            return "group"
        if sender.get("is_bot"):
            return "bot"
        if any(key in message for key in FORWARD_KEYS) or message.get("via_bot"):
            return "forward"
        user_id = sender.get("id")
        if not self.allowed(user_id):
            # silent: never reaches the brain and never answered. The id is logged (no text) so an owner can
            # find their own id when the allowlist is still empty.
            self._log(f"[telegram] ignored a message from {user_id} (not in allowed_user_ids)")
            return "denied"
        chat_id = chat.get("id")
        text = message.get("text")
        limit = int((self._settings().get("telegram") or {}).get("max_message_chars") or 4000)
        if not isinstance(text, str) or not text.strip():
            self.send_text(chat_id, MESSAGES["non_text"])
            return "non-text"
        text = text.strip()
        if len(text) > limit:
            self.send_text(chat_id, MESSAGES["too_long"].format(limit=limit))
            return "too-long"
        if not self.rate_ok(user_id):
            self.send_text(chat_id, MESSAGES["rate_limited"])
            return "rate-limited"
        self._ask_and_answer(chat_id, text)
        return "handled"

    def _ask_and_answer(self, chat_id, text):
        """One turn on the same conversation as the page, its reply delivered as chat text."""
        self._safe_typing(chat_id)
        typing_stop = threading.Event()
        refresh = threading.Thread(target=self._typing_loop, args=(chat_id, typing_stop), daemon=True,
                                   name="telegram-typing")
        refresh.start()
        try:
            result = self.brain().ask(text, timeout=REPLY_TIMEOUT_S, idle_timeout=IDLE_TIMEOUT_S)
        except BrainError as error:
            self.last_error = config.redact(str(error))
            self.send_text(chat_id, MESSAGES["offline"])
            return
        finally:
            typing_stop.set()
        if result.get("error"):
            self.last_error = config.redact(result["error"])
        if result.get("dropped"):
            # a newer message took this turn over: it answers, so this one sends nothing (no placeholder, no duplicate)
            self.last_error = "a newer message took this turn over"
            return
        body = reply_text(result.get("surface"), result.get("deep_speech"), result.get("deep_raw"))
        if not body and result.get("error"):
            body = MESSAGES["error"].format(error=config.redact(result["error"]))
        self.send_text(chat_id, body or MESSAGES["no_reply"])
        if not result.get("complete"):
            self.last_error = "the brain did not finish this turn (a newer message may have taken over)"

    def brain(self):
        if self._brain is None:
            raise BrainError("no brain link")
        return self._brain

    def _typing_loop(self, chat_id, stop):
        while not stop.wait(TYPING_EVERY_S):
            self._safe_typing(chat_id)

    def _safe_typing(self, chat_id):
        try:
            self.api().send_typing(chat_id)
        except TelegramError as error:
            self.last_error = config.redact(str(error))

    # ── sending ──
    def send_text(self, chat_id, text, silent=False):
        sent = False
        for chunk in split_message(text):
            if not self._send_chunk(chat_id, chunk, silent):
                break
            sent = True
        return sent

    def _send_chunk(self, chat_id, chunk, silent):
        """One message, with one retry when Telegram says how long to wait (429)."""
        for attempt in (0, 1):
            try:
                self.api().send_message(chat_id, chunk, silent=silent)
                return True
            except TelegramError as error:
                self.last_error = config.redact(str(error))
                wait = min(RETRY_AFTER_MAX, int(error.retry_after)) if error.retry_after else 0
                if attempt == 0 and wait:
                    self._sleep(wait)
                    continue
                self._log(f"[telegram] could not answer: {self.last_error}")
                return False
        return False

    def notify_proactive(self, text):
        """One of her quiet remarks, when proactive is on, outside quiet hours and under the daily cap."""
        telegram = self._settings().get("telegram") or {}
        if not telegram.get("proactive") or not str(text or "").strip():
            return False
        if config.in_quiet_hours(time.strftime("%H:%M"), str(telegram.get("quiet_hours") or "")):
            return False
        today = self._today()
        if today != self._proactive_day:
            self._proactive_day, self._proactive_count = today, 0
        if self._proactive_count >= int(telegram.get("daily_cap") or 0):
            return False
        ids = telegram.get("allowed_user_ids") or []
        if not ids:
            return False
        if not self.send_text(ids[0], str(text), silent=True):
            return False
        self._proactive_count += 1
        return True

    def notify(self, text):
        """A reminder he asked for: sent to the owner whenever a chat is allowed, past the proactive switch, quiet
        hours and the daily cap (those govern her own remarks, not what he asked to be told)."""
        line = str(text or "").strip()
        if not line:
            return False
        ids = (self._settings().get("telegram") or {}).get("allowed_user_ids") or []
        if not ids:
            return False
        return self.send_text(ids[0], line)

    def send_test(self, chat_id=None):
        """Send one test message to the owner (or to a given id) — the page's button."""
        ids = (self._settings().get("telegram") or {}).get("allowed_user_ids") or []
        target = chat_id or (ids[0] if ids else None)
        if not target:
            return {"ok": False, "error": "Add your numeric id to the allowlist first."}
        ok = self.send_text(target, MESSAGES["test"])
        return {"ok": ok, "error": "" if ok else config.redact(self.last_error)}
