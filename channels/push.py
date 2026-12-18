"""Phone notifications (Web Push): reminders reach a phone or computer whose page is closed.

Optional (`./setup/install.sh --only push`, pywebpush): without it the channel is just unavailable. The
notification goes through the browser maker's push service (Google, Mozilla, Apple), encrypted end
to end with the browser's keys; with `notify_hide_text`, the reminder's text is not even sent.

data/push.json holds the VAPID private key (it signs our requests to the push services) and the
subscriptions. The key never leaves the server; the page only gets the public one.
"""

import asyncio
import base64
import json
import logging
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, StringConstraints, TypeAdapter, field_validator

from core.atomic import atomic_write, load_json
from content.schemas import Strict
from actions.reminders import Fired

log = logging.getLogger(__name__)
TTL = 12 * 3600  # seconds a push service keeps a notification for a device that is off
# shortcut: a fixed contact for the push services (VAPID "sub"), add a setting if one ever rejects it
CONTACT = "mailto:hearthside@localhost.invalid"

Key = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_=-]+$")]


class Keys(Strict):
    p256dh: Key
    auth: Key


class Subscription(Strict):
    endpoint: str = Field(max_length=2000)
    keys: Keys
    expirationTime: float | None = None  # noqa: N815  the browser's own field name

    @field_validator("endpoint")
    @classmethod
    def _https(cls, v: str) -> str:
        if urlsplit(v).scheme != "https" or not urlsplit(v).netloc:
            raise ValueError("must be an https:// address")
        return v


class Saved(Strict):
    private_pem: str = ""
    subscriptions: list[Subscription] = Field([], max_length=20)


def installed() -> bool:
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return False
    return True


class Push:
    def __init__(self, settings, chat, path: Path):
        self.settings, self.chat, self.path = settings, chat, Path(path)
        self.data: Saved = load_json(self.path, TypeAdapter(Saved), Saved())
        self.error = ""

    def _save(self) -> None:
        atomic_write(self.path, self.data.model_dump_json())  # mkstemp: created 0600, the key stays private

    def _vapid(self):
        from py_vapid import Vapid02
        if not self.data.private_pem:
            v = Vapid02()
            v.generate_keys()
            self.data.private_pem = v.private_pem().decode()
            self._save()
        return Vapid02.from_pem(self.data.private_pem.encode())

    def public_key(self) -> str:
        """The applicationServerKey the page subscribes with: base64url, uncompressed point."""
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        raw = self._vapid().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def subscribe(self, sub: Subscription) -> None:
        others = [s for s in self.data.subscriptions if s.endpoint != sub.endpoint]
        self.data.subscriptions = [*others, sub][-20:]
        self._save()

    def unsubscribe(self, endpoint: str) -> None:
        self.data.subscriptions = [s for s in self.data.subscriptions if s.endpoint != endpoint]
        self._save()

    def status(self) -> dict:
        ok = installed()
        return {"installed": ok, "key": self.public_key() if ok else "", "devices": len(self.data.subscriptions),
                "error": self.error}

    def _send(self, sub: Subscription, payload: str) -> bool:
        """In a thread (pywebpush is blocking). False: this device is gone (404/410), forget it."""
        from pywebpush import WebPushException, webpush
        try:
            webpush(sub.model_dump(exclude={"expirationTime"}), payload, vapid_private_key=self._vapid(),
                    vapid_claims={"sub": CONTACT}, ttl=TTL, timeout=15)
            return True
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else 0
            if status in (404, 410):
                return False
            raise RuntimeError(f"push service answered {status}") from None  # the endpoint holds a token: not logged

    async def notify(self, title: str, body: str, tag: str) -> int:
        """To every subscribed device. Returns how many push services accepted it."""
        payload, sent, gone = json.dumps({"title": title, "body": body, "tag": tag}), 0, []
        for sub in list(self.data.subscriptions):
            try:
                if await asyncio.to_thread(self._send, sub, payload):
                    sent += 1
                else:
                    gone.append(sub.endpoint)
            except Exception as e:  # requests' errors carry the endpoint URL: only the kind is logged
                log.warning("push notification failed: %s", type(e).__name__)
                self.error = "failed"
        for endpoint in gone:
            self.unsubscribe(endpoint)
        if sent:
            self.error = ""
        return sent

    # --- reminders: a delivery channel ---
    def available(self) -> bool:
        return bool(self.data.subscriptions) and installed()

    async def offer(self, item: Fired, kind: str) -> bool:
        s = self.settings.value
        ui = self.chat.content.get("languages", s.ui_language or s.speech_language).ui
        label = {"due": "reminders.now", "late": "reminders.late", "missed": "reminders.missed"}[kind]
        body = ui.get("notify.hidden", "") if s.notify_hide_text else f"{item.text} ({item.due:%H:%M})"
        if not await self.notify(ui.get(label, label), body, f"reminder-{item.id}"):
            return False
        self.chat.reminders.delivered([item.id], speak=False)  # the notification is the whole delivery
        return True
