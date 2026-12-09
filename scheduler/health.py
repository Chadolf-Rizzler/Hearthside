"""The pre-flight row for reminders: off is fine, on says how many are set and when the next one is.

File checks only (settings.json and data/scheduler/reminders.json): the pre-flight never starts the brain and never
needs the scheduler thread, so a broken file is reported here rather than discovered later.
"""


from __future__ import annotations

from datetime import datetime, timezone

from hearthside import paths
from scheduler import config, recur, store

LABEL = "reminders"


def scheduler_checks(root=None) -> list:
    """[(level, name, detail)] for the pre-flight (and the page's health popover through it)."""
    root = paths.ROOT if root is None else root
    settings = config.current(root)
    if not settings.get("enabled"):
        return [("ok", LABEL, "off (settings.json → scheduler)")]
    doc = store.read(root)
    wanted = len(doc.get("reminders") or [])
    if not wanted:
        return [("ok", LABEL, f"on, nothing set (cap {settings.get('max_active')}, "
                              f"missed after {settings.get('missed_age_minutes')} min dropped)")]
    due = sorted((recur.as_utc(row["due"], row.get("tz")), row) for row in doc.get("reminders") or []
                 if isinstance(row.get("due"), str))
    if not due:
        return [("warn", LABEL, f"{wanted} reminder(s) set but none has a readable time — check data/scheduler/reminders.json")]
    moment, row = due[0]
    local = moment.astimezone(recur.zone(row.get("tz") or config.app_timezone(root)))
    late = " (overdue)" if moment <= datetime.now(timezone.utc) else ""
    return [("ok", LABEL, f"on, {wanted} set, next {local:%a %H:%M} {local.tzname() or ''}{late}".strip())]
