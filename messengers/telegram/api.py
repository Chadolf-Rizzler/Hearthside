"""Telegram's bot API over plain `requests`: long polling only, no webhook, nothing listening on a public port.

Every failure leaves this module as a TelegramError whose text is already redacted: the bot token sits inside
every request URL, so an exception message is never built from the underlying error or the URL itself.
"""


from __future__ import annotations

import os

import requests

from messengers import config

BASE = "https://api.telegram.org"
# Where the Bot API lives: the real one, or a local server for a test (`HEARTHSIDE_TELEGRAM_API_BASE`, a documented
# environment variable, default unchanged). It carries the token in every URL, so it is never part of a page, a status
# answer or a diagnostic.
BASE_ENV = "HEARTHSIDE_TELEGRAM_API_BASE"


def base_url():
    """The Bot API root, read per call: a test's fake server and the real one need no other change."""
    return (os.environ.get(BASE_ENV) or BASE).rstrip("/")


class TelegramError(RuntimeError):
    """A failed call: `retry_after` seconds for a 429, the HTTP code, and a redacted sentence."""

    def __init__(self, message, retry_after=None, code=None):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


class TelegramAPI:
    """One bot token, the handful of methods this channel needs."""

    def __init__(self, token, http=None, timeout=40):
        self._token = str(token)
        self._http = requests if http is None else http
        self._timeout = timeout

    def call(self, method, params=None, timeout=None):
        url = f"{base_url()}/bot{self._token}/{method}"
        try:
            response = self._http.post(url, json=params or {}, timeout=timeout or self._timeout)
        except Exception as error:                       # never str(error): the URL holds the token
            raise TelegramError(f"{method}: network error ({type(error).__name__})") from None
        try:
            data = response.json()
        except ValueError:
            raise TelegramError(f"{method}: HTTP {response.status_code}, unreadable answer") from None
        if not isinstance(data, dict) or data.get("ok") is not True:
            parameters = data.get("parameters") if isinstance(data, dict) else {}
            retry = (parameters or {}).get("retry_after") if isinstance(parameters, dict) else None
            detail = (data or {}).get("description") if isinstance(data, dict) else ""
            raise TelegramError(f"{method}: {config.redact(detail or f'HTTP {response.status_code}', self._token)}",
                                retry_after=retry, code=response.status_code)
        return data.get("result")

    def me(self):
        return self.call("getMe") or {}

    def updates(self, offset, timeout=25):
        """Pending messages, oldest first; `timeout` is Telegram's own long-poll hold."""
        return self.call("getUpdates", {"offset": int(offset), "timeout": int(timeout), "allowed_updates": ["message"]},
                         timeout=int(timeout) + 15) or []

    def send_message(self, chat_id, text, silent=False):
        return self.call("sendMessage", {"chat_id": int(chat_id), "text": str(text),
                                         "disable_notification": bool(silent),
                                         "link_preview_options": {"is_disabled": True}})

    def send_typing(self, chat_id):
        return self.call("sendChatAction", {"chat_id": int(chat_id), "action": "typing"})
