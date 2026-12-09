"""The reminder tools the clerk may call: add, list, cancel, snooze.

They are built into the brain (tools/builtin.py) rather than served over MCP: the clerk's tool list is assembled per
turn anyway, this needs no second process, no config file and no `servers/<name>/` layout, and it keeps working when
the MCP layer has no server enabled at all.
"""


from __future__ import annotations

import json

from scheduler import recur

NAME = "scheduler"

_ADD_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "description": "what to remind him of, in his words, without adding anything"},
        "when": {"type": "string", "description": "the one-shot time as ISO 8601 local date-time, e.g. 2026-12-10T08:00"},
        "recurrence": {
            "type": "object",
            "description": "for a repeating reminder instead of `when`",
            "properties": {
                "kind": {"type": "string", "enum": ["daily", "weekly", "interval"]},
                "time": {"type": "string", "description": "HH:MM local, for daily and weekly"},
                "weekdays": {"type": "array", "items": {"type": "integer"},
                             "description": "0 = Monday … 6 = Sunday, for weekly"},
                "every_minutes": {"type": "integer", "description": "minutes between fires, for interval"},
            },
            "required": ["kind"],
        },
    },
    "required": ["text"],
}


class ReminderTools:
    """The provider tools/builtin.py registers; every call goes straight to the scheduler in this process."""

    name = NAME

    def __init__(self, scheduler):
        self.scheduler = scheduler

    # ── what the clerk sees ──
    def tool_defs(self) -> list:
        clock = self.scheduler.local_now()
        zone_name = self.scheduler.tz_name()
        now_line = (f"Current local time: {clock:%Y-%m-%d %H:%M} ({zone_name}), "
                    f"{recur.WEEKDAY_LABELS[clock.weekday()]}.")
        return [
            {"name": "add", "schema": _ADD_SCHEMA, "description": (
                "Set a reminder for him; she says it to him in her own words when it is due. "
                f"{now_line} Turn what he said into an ISO 8601 local time in this zone (\"in 20 minutes\" is that "
                "clock plus 20 minutes, \"tomorrow at 8\" is tomorrow's date at 08:00), or give `recurrence` for a "
                "repeat. Pass his reminder as `text`, word for word.")},
            {"name": "list", "schema": {"type": "object", "properties": {}},
             "description": "The reminders that are set right now, with their id and when each one is due."},
            {"name": "cancel", "schema": {
                "type": "object",
                "properties": {"id": {"type": "string", "description": "the reminder id"},
                               "text": {"type": "string", "description": "or words from its text, e.g. \"water\""}}},
             "description": "Cancel a reminder by its id, or by words from its text (\"the water one\")."},
            {"name": "snooze", "schema": {
                "type": "object",
                "properties": {"id": {"type": "string", "description": "the reminder id (optional)"},
                               "minutes": {"type": "integer", "description": "how long, in minutes (default 10)"}}},
             "description": "Snooze a reminder: the most recent one unless an id is given."},
        ]

    def clerk_context(self) -> str:
        """The compact reminder list the clerk gets in its prompt: the id and words a cancel needs."""
        rows = self.scheduler.public()
        if not rows:
            return "reminders set right now: none"
        lines = ["reminders set right now (id — text — due):"]
        for row in rows[:20]:
            lines.append(f"- {row['id']} — {row['text'][:120]} — {row['due_local']}")
        return "\n".join(lines)

    def describe(self, third: bool = False) -> str:
        """The line in her capability block (third: the reflection tier's third-person voice)."""
        if third:
            return ("- scheduler: reminders she keeps for him (set one, list them, cancel one, snooze one); when one "
                    "comes due she tells him herself, in her own words")
        return ("- scheduler: reminders you keep for him — set one (\"in 20 minutes\", \"tomorrow at 8\", \"every "
                "weekday at 18:00\"), list them, cancel one, snooze one; when one comes due you tell him yourself, "
                "in your own words")

    # ── what a call does ──
    def call(self, tool, arguments):
        """One tool call: (text, is_error), the shape tools.hub.HUB.call returns."""
        args = arguments if isinstance(arguments, dict) else {}
        try:
            if tool == "add":
                reminder = self.scheduler.add(args.get("text"), when=args.get("when"),
                                              recurrence=args.get("recurrence"))
                return self._json({"ok": True, "reminder": self.scheduler.public_one(reminder)}), False
            if tool == "list":
                return self._json({"ok": True, "reminders": self.scheduler.public()}), False
            if tool == "cancel":
                reminder = self.scheduler.cancel(args.get("id") or args.get("text"))
                return self._json({"ok": True, "cancelled": reminder["text"]}), False
            if tool == "snooze":
                reminder = self.scheduler.snooze(args.get("id") or args.get("text"), args.get("minutes"))
                return self._json({"ok": True, "reminder": self.scheduler.public_one(reminder)}), False
        except ValueError as error:
            return self._json({"ok": False, "error": str(error)}), True
        return self._json({"ok": False, "error": f"unknown reminder tool {tool!r}"}), True

    @staticmethod
    def _json(payload) -> str:
        return json.dumps(payload, ensure_ascii=False)
