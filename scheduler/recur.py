"""Times for reminders: an absolute instant from ISO 8601 or plain words, and the next occurrence of a repeat.

Every instant handled here is an aware datetime in UTC. A repeat keeps the zone name it was set in, so "every day at
18:00" stays 18:00 across a DST change instead of drifting by an hour, and the candidate is always strictly after
the last fire, so nothing ever fires twice. A local time that does not exist on the spring-forward night is resolved
by zoneinfo to the instant just after the gap (once, not twice); an ambiguous one on the autumn night uses the first
of the two, and the next occurrence is a day later.
"""


from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

KINDS = ("once", "interval", "daily", "weekly")
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MAX_INTERVAL_MINUTES = 7 * 24 * 60

_UTC = timezone.utc
_RELATIVE = re.compile(r"^in\s+(\d{1,4})\s*(m|mins?|minutes?|h|hrs?|hours?|d|days?)\.?$", re.I)
_DAY_CLOCK = re.compile(r"^(today|tomorrow)\s*(?:at\s*)?(\d{1,2})[:.](\d{2})\s*(am|pm)?$", re.I)
_CLOCK = re.compile(r"^(?:at\s+)?(\d{1,2})[:.](\d{2})\s*(am|pm)?$", re.I)
_CLOCK_PLAIN = re.compile(r"^(?:at\s+)?(\d{1,2})\s*(am|pm)$", re.I)


def zone(name) -> ZoneInfo:
    """A ZoneInfo for a name; UTC when the name is unknown (the brain falls back the same way)."""
    try:
        return ZoneInfo(str(name or "").strip())
    except Exception:
        return ZoneInfo("UTC")


def as_utc(value, tz_name=None) -> datetime:
    """An aware UTC datetime from ISO text or a datetime already in hand; a naive value is read in `tz_name`."""
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip().replace("Z", "+00:00")
        if not text:
            raise ValueError("a time is required")
        moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone(tz_name))
    return moment.astimezone(_UTC)


def _hhmm(text) -> tuple:
    raw = str(text or "").strip()
    try:
        hours, minutes = raw.split(":", 1)
        hour, minute = int(hours), int(minutes)
    except (AttributeError, ValueError):
        raise ValueError(f"{raw!r} is not a time of day (HH:MM)") from None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError(f"{raw!r} is not a time of day (HH:MM)")
    return hour, minute


def _minutes(text) -> int:
    minute = int(text)
    if not 0 <= minute < 60:
        raise ValueError(f"{text!r} is not a minute")
    return minute


def _hour(text, suffix="") -> int:
    hour = int(text)
    suffix = str(suffix or "").lower()
    if suffix == "pm" and hour < 12:
        hour += 12
    elif suffix == "am" and hour == 12:
        hour = 0
    if not 0 <= hour < 24:
        raise ValueError(f"{text!r} is not an hour")
    return hour


def _wall_clock(day, hour, minute, tz) -> datetime:
    """One local wall-clock moment as an aware UTC datetime, built in `tz` so a DST change is applied, not ignored."""
    return datetime.combine(day, time(hour, minute), tzinfo=tz).astimezone(_UTC)


def parse_when(text, now, tz_name=None) -> datetime:
    """An absolute UTC instant from what was typed: ISO 8601, "in 20 minutes", "tomorrow at 8:00", "at 18:00".

    `now` is the aware UTC reference; a bare clock time means the next one (today if it is still ahead).
    """
    tz = zone(tz_name)
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("a time is required")
    match = _RELATIVE.match(raw)
    if match:
        amount, unit = int(match.group(1)), match.group(2).lower()
        if unit.startswith("d"):
            return now + timedelta(days=amount)
        if unit.startswith("h"):
            return now + timedelta(hours=amount)
        return now + timedelta(minutes=amount)
    local_now = now.astimezone(tz)
    match = _DAY_CLOCK.match(raw)
    if match:
        day = local_now.date() + timedelta(days=1 if match.group(1).lower() == "tomorrow" else 0)
        return _wall_clock(day, _hour(match.group(2), match.group(4)), int(match.group(3)), tz)
    match = _CLOCK.match(raw)
    if match:
        hour, minute = _hour(match.group(1), match.group(3)), _minutes(match.group(2))
        moment = _wall_clock(local_now.date(), hour, minute, tz)
        if moment <= now:
            moment = _wall_clock(local_now.date() + timedelta(days=1), hour, minute, tz)
        return moment
    match = _CLOCK_PLAIN.match(raw)
    if match:
        hour = _hour(match.group(1), match.group(2))
        moment = _wall_clock(local_now.date(), hour, 0, tz)
        if moment <= now:
            moment = _wall_clock(local_now.date() + timedelta(days=1), hour, 0, tz)
        return moment
    try:
        return as_utc(raw, tz_name)
    except ValueError:
        raise ValueError(f"{raw!r} is not a time I can read (ISO 8601, \"in 20 minutes\", "
                         "\"tomorrow at 8:00\", \"at 18:00\")") from None


def parse_recurrence(spec) -> dict:
    """{"kind": "daily"|"weekly"|"interval", ...} normalised; a ValueError says what is wrong."""
    if not isinstance(spec, dict):
        raise ValueError("recurrence must be an object with a \"kind\"")
    kind = str(spec.get("kind") or "").strip().lower()
    if kind not in KINDS[1:]:
        raise ValueError('recurrence.kind must be "daily", "weekly" or "interval"')
    if kind == "interval":
        try:
            minutes = int(spec.get("every_minutes"))
        except (TypeError, ValueError):
            raise ValueError("recurrence.every_minutes must be a whole number of minutes") from None
        if not 1 <= minutes <= MAX_INTERVAL_MINUTES:
            raise ValueError(f"recurrence.every_minutes must be between 1 and {MAX_INTERVAL_MINUTES}")
        return {"kind": "interval", "every_minutes": minutes}
    hour, minute = _hhmm(spec.get("time") or "09:00")
    out = {"kind": kind, "time": f"{hour:02d}:{minute:02d}"}
    if kind == "weekly":
        days = []
        raw_days = spec.get("weekdays") if isinstance(spec.get("weekdays"), list) else []
        for entry in raw_days:
            if isinstance(entry, bool):
                continue
            index = None
            if isinstance(entry, str) and entry.strip().lower()[:3] in WEEKDAY_NAMES:
                index = WEEKDAY_NAMES.index(entry.strip().lower()[:3])
            elif not isinstance(entry, str):
                try:
                    index = int(entry)
                except (TypeError, ValueError):
                    index = None
            if index is not None and 0 <= index <= 6 and index not in days:
                days.append(index)
        if not days:
            raise ValueError("recurrence.weekdays needs at least one day (0 = Monday … 6 = Sunday)")
        out["weekdays"] = sorted(days)
    return out


def next_occurrence(reminder, after, tz_name=None) -> datetime:
    """The first instant strictly after `after` (aware UTC) that this reminder is due again."""
    kind = reminder.get("kind") or "once"
    if kind == "interval":
        step = timedelta(minutes=int(reminder.get("every_minutes") or 1))
        due = as_utc(reminder["due"], tz_name)
        if due > after:
            return due
        return due + ((after - due) // step + 1) * step
    if kind in ("daily", "weekly"):
        tz = zone(tz_name or reminder.get("tz"))
        hour, minute = _hhmm(reminder.get("time") or "09:00")
        weekdays = set(reminder.get("weekdays") or range(7))
        day = after.astimezone(tz).date()
        for _ in range(0, 15):
            if kind == "daily" or day.weekday() in weekdays:
                moment = _wall_clock(day, hour, minute, tz)
                if moment > after:
                    return moment
            day += timedelta(days=1)
    return as_utc(reminder["due"], tz_name)


def last_occurrence(reminder, at, tz_name=None) -> datetime:
    """The most recent instant at or before `at` (aware UTC) this reminder was due: what a missed fire means for a
    repeat, where the file only remembers the next one."""
    kind = reminder.get("kind") or "once"
    due = as_utc(reminder["due"], tz_name or reminder.get("tz"))
    if due > at:
        return due
    if kind == "interval":
        step = timedelta(minutes=int(reminder.get("every_minutes") or 1))
        return due + ((at - due) // step) * step
    if kind in ("daily", "weekly"):
        tz = zone(tz_name or reminder.get("tz"))
        hour, minute = _hhmm(reminder.get("time") or "09:00")
        weekdays = set(reminder.get("weekdays") or range(7))
        day = at.astimezone(tz).date()
        for _ in range(0, 8):
            if kind == "daily" or day.weekday() in weekdays:
                moment = _wall_clock(day, hour, minute, tz)
                if moment <= at:
                    return max(moment, due)
            day -= timedelta(days=1)
    return due


def local_label(due, tz_name=None) -> str:
    """A due instant in the zone it was set in, as a person reads a clock: "Thu 10 Dec 08:00"."""
    return as_utc(due, tz_name).astimezone(zone(tz_name)).strftime("%a %d %b %H:%M")


def describe(reminder, tz_name=None) -> str:
    """A reminder's rhythm in a few words, for the page and for her list."""
    kind = reminder.get("kind") or "once"
    if kind == "interval":
        return f"every {int(reminder.get('every_minutes') or 0)} min"
    if kind == "daily":
        return f"every day at {reminder.get('time')}"
    if kind == "weekly":
        days = ", ".join(WEEKDAY_LABELS[i] for i in (reminder.get("weekdays") or []) if 0 <= i <= 6)
        return f"every {days} at {reminder.get('time')}"
    return local_label(reminder["due"], tz_name or reminder.get("tz"))
