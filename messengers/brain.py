"""The brain link: one Socket.IO client, the same `message` event her page sends, one reply read back.

A channel emits `message` with its own turn id, `channel` and `voice: false`, then waits for that turn's
`surface_done`, `deep_done` and `end`. The brain emits a turn's events to the sid that started it, so nothing of
a text turn ever reaches the page or the voice server: no speech, no lip-sync, no sound effects.
"""


from __future__ import annotations

import threading
import time
import uuid

import socketio


class BrainError(RuntimeError):
    """The brain is not reachable (its URL carries no secret, so it is safe in a log line)."""


class BrainLink:
    """A reconnecting Socket.IO client that asks one question and collects her answer."""

    def __init__(self, url, connect_timeout=10.0, factory=None, clock=time.monotonic):
        self.url = str(url or "").rstrip("/")
        self.connect_timeout = connect_timeout
        self._factory = factory or (lambda: socketio.Client(reconnection=False, request_timeout=10))
        self._clock = clock
        self._lock = threading.Lock()
        self._client = None
        self._turns = {}

    # ── the link ──
    def _connected(self):
        with self._lock:
            client = self._client
            if client is not None and getattr(client, "connected", False):
                return client
            client = self._factory()
            for event in ("begin", "surface_chunk", "surface_done", "deep_chunk", "deep_done", "end", "error",
                          "superseded"):
                client.on(event, self._handler(event))
            try:
                # the auth frame tells the brain this is a chat channel, not the stage: it never claims her
                # open turns (they belong to the page)
                client.connect(self.url, auth={"channel": "telegram"}, transports=["websocket", "polling"],
                               wait_timeout=self.connect_timeout)
            except Exception:
                raise BrainError(f"the brain is not answering at {self.url}") from None
            self._client = client
            return client

    def close(self):
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass

    # ── one turn ──
    def _handler(self, event):
        def handle(payload=None):
            payload = payload if isinstance(payload, dict) else {}
            turn_id = payload.get("turn_id")
            with self._lock:
                state = self._turns.get(turn_id)
            if state is None:
                return
            if event == "surface_done":
                state["surface"] = str(payload.get("reply") or "")
            elif event == "deep_done":
                state["deep_speech"] = str(payload.get("speech") or "")
                state["deep_raw"] = str(payload.get("raw") or "")
            elif event == "error":
                state["error"] = str(payload.get("message") or "")
            elif event == "superseded":
                # a newer message took this turn over: it will never emit `end`, so this one is finished here
                state["dropped"] = True
                state["done"].set()
            elif event == "end":
                state["done"].set()
            state["last"] = self._clock()
        return handle

    def ask(self, text, timeout=180.0, idle_timeout=60.0, turn_id=None):
        """Send one message and wait for her answer: {turn_id, surface, deep_speech, deep_raw, error, complete,
        dropped}; dropped means a newer message took the turn over (it answers, this one should stay silent)."""
        turn_id = turn_id or str(uuid.uuid4())
        state = {"surface": "", "deep_speech": "", "deep_raw": "", "error": "", "dropped": False,
                 "done": threading.Event(), "last": self._clock()}
        with self._lock:
            self._turns[turn_id] = state
        try:
            client = self._connected()
            client.emit("message", {"text": str(text), "turn_id": turn_id, "channel": "telegram", "voice": False})
            complete = self._wait(state, timeout, idle_timeout)
        finally:
            with self._lock:
                self._turns.pop(turn_id, None)
        return {"turn_id": turn_id, "surface": state["surface"], "deep_speech": state["deep_speech"],
                "deep_raw": state["deep_raw"], "error": state["error"], "complete": complete,
                "dropped": bool(state.get("dropped"))}

    def _wait(self, state, timeout, idle_timeout):
        started = self._clock()
        while True:
            if state["done"].wait(0.25):
                return True
            now = self._clock()
            if now - started >= timeout or now - state["last"] >= idle_timeout:
                return False
