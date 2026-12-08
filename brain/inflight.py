"""Which model calls this process has begun and not finished: in memory only, the only thing "she is busy" reads."""


from __future__ import annotations

import datetime as dt
import threading
import time
import uuid


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


class InflightMeter:
    # A request whose beginning thread has ended is taken for dropped only after this long (the thread may
    # still be finishing its call).
    LEAK_GRACE_S = 180

    def __init__(self):
        self._lock = threading.Lock()
        # request id -> {id, provider, model, phase, turn_id, started_at, thread, monotonic}
        self._open = {}
        self._finish_listeners = []

    def add_finish_listener(self, callback) -> None:
        """``callback(receipt)`` runs after every finish(); errors are ignored."""
        self._finish_listeners.append(callback)

    def begin(self, provider: str, model: str, phase: str, turn_id: str = "") -> str:
        request_id = uuid.uuid4().hex
        with self._lock:
            self._open[request_id] = {"id": request_id, "provider": str(provider or ""), "model": str(model or ""),
                                      "phase": str(phase or ""), "turn_id": str(turn_id or ""),
                                      "started_at": _now(), "thread": threading.current_thread(),
                                      "monotonic": time.monotonic()}
        return request_id

    def finish(self, request_id: str, usage: dict | None = None, status: str = "complete", error=None,
               actual_model: str | None = None) -> dict:
        """Stop counting this call as in flight and answer a receipt. A call already retired by
        retire_all/retire_dead (Unlock stopped it) still settles here without error."""
        with self._lock:
            call = self._open.pop(request_id, None)
        receipt = self._receipt(request_id, call, status, actual_model)
        for callback in list(self._finish_listeners):
            try:
                callback(receipt)
            except Exception:
                pass        # one listener must never fail a finished receipt
        return receipt

    @staticmethod
    def _receipt(request_id, call, status, actual_model) -> dict:
        call = call or {}
        return {"id": request_id, "provider": call.get("provider", ""), "model": call.get("model", ""),
                "phase": call.get("phase", ""), "turn_id": call.get("turn_id", ""),
                "started_at": call.get("started_at"), "finished_at": _now(), "status": status,
                "error_code": None, "actual_model": actual_model or call.get("model") or None,
                "tokens": None, "cache_reported": None}

    def _retire(self, ids) -> list:
        with self._lock:
            for ident in ids:
                self._open.pop(ident, None)
        return list(ids)

    def active_requests(self) -> list:
        """The calls still running, with what a busy message needs: {id, provider, model, phase, turn_id,
        started_at, live}. live: the beginning thread is still running (the others are what retire_dead takes)."""
        with self._lock:
            calls = sorted(self._open.values(), key=lambda call: call["started_at"])
        return [{key: call[key] for key in ("id", "provider", "model", "phase", "turn_id", "started_at")}
                | {"live": call["thread"].is_alive()} for call in calls]

    def retire_dead(self, leak_grace_s: float | None = None) -> list:
        """Retire the calls whose beginning thread ended without finishing them, after leak_grace_s; returns their ids."""
        grace = self.LEAK_GRACE_S if leak_grace_s is None else max(0.0, float(leak_grace_s))
        now = time.monotonic()
        with self._lock:
            dead = [call["id"] for call in self._open.values()
                    if not call["thread"].is_alive() and now - call["monotonic"] >= grace]
        return self._retire(dead)

    def retire_all(self) -> list:
        """Force (Unlock): retire every running call; the ones still running settle later
        through finish(). Returns the retired ids."""
        with self._lock:
            ids = list(self._open)
        return self._retire(ids)

    def summary(self) -> dict:
        """What the status route and the busy checks need: how many calls are in flight."""
        with self._lock:
            return {"active_requests": len(self._open)}
