"""The reminders' brain routes, and the tick that fires them.

`/api/scheduler` is what the setup page reads; `/api/scheduler/action` is the one write, behind the same
X-Hearthside-Action guard every other control uses. The page reaches both through the gateway's forwarding routes
(web/status.py, web/control.py), so the brain is never called cross-origin by a browser.
"""


from __future__ import annotations

import threading

from scheduler import config, core, deliver, provider
from tools import builtin

TICK_SECONDS = 5.0
_tick = {"thread": None, "lock": threading.Lock()}


def register_scheduler(ctx) -> None:
    """Register the scheduler on the brain: its tools, its routes, the missed-reminder pass and the tick."""
    settings = config.current(ctx.root)
    scheduler = core.Scheduler(ctx.root, tz_name=lambda: _tz_name(ctx), deliver=deliver.router(ctx))
    builtin.register(provider.ReminderTools(scheduler))
    _install_routes(ctx.app, ctx.request, ctx.jsonify, scheduler)
    if not settings.get("enabled"):
        print("[scheduler] reminders are off (settings.json → scheduler)")
        return
    caught = scheduler.startup()
    if caught:
        print(f"[scheduler] {len(caught)} reminder(s) came due while the stack was off")
    _start_tick(scheduler)
    print(f"[scheduler] reminders on ({len(scheduler.reminders())} set, tick every {int(TICK_SECONDS)}s)")


def _tz_name(ctx) -> str:
    """The zone the brain's clock uses, by name: its ZoneInfo key, else settings.json → app timezone."""
    local = getattr(ctx, "local_tz", None)
    key = getattr(local, "key", None)
    if isinstance(key, str) and key:
        return key
    return config.app_timezone(getattr(ctx, "root", None))


def _payload(scheduler) -> dict:
    settings = scheduler.config()
    return {"ok": True, "enabled": bool(settings.get("enabled")), "config": settings,
            "reminders": scheduler.public(), "missed": scheduler.missed(),
            "now": scheduler.local_now().strftime("%Y-%m-%d %H:%M")}


def _action_request(request, action):
    """The one guard every write route uses: the header the Hearthside page sends, and a JSON object."""
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def _install_routes(app, request, jsonify, scheduler) -> None:
    @app.route("/api/scheduler", methods=["GET"])
    def scheduler_status():
        return jsonify(_payload(scheduler))

    @app.route("/api/scheduler/action", methods=["POST"])
    def scheduler_action():
        """{action: add|cancel|snooze, …} from the Reminders panel; the whole list comes back."""
        try:
            value = _action_request(request, "scheduler")
            action = str(value.get("action") or "").strip().lower()
            if action == "add":
                scheduler.add(value.get("text"), when=value.get("when"), recurrence=value.get("recurrence"),
                              source="page")
            elif action == "cancel":
                scheduler.cancel(value.get("id") or value.get("text"))
            elif action == "snooze":
                scheduler.snooze(value.get("id") or value.get("text"), value.get("minutes"))
            else:
                raise ValueError("action must be add, cancel or snooze")
            return jsonify(_payload(scheduler))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400


def _start_tick(scheduler) -> None:
    """One tick thread per process: fire what is due, retry what is still waiting."""
    with _tick["lock"]:
        if _tick["thread"] is not None and _tick["thread"].is_alive():
            return
        _tick["thread"] = threading.Thread(target=_loop, args=(scheduler,), daemon=True,
                                          name="hearthside-scheduler")
        _tick["thread"].start()


def _loop(scheduler) -> None:
    while True:
        try:
            scheduler.tick()
        except Exception as error:
            print(f"[scheduler] tick failed: {error}")
        threading.Event().wait(TICK_SECONDS)
