"""What her prompt says about right now: the day, its weekday, the time of day, the memories of earlier
today, and the identity values that never change within a turn. Also the one placeholder pass."""


from __future__ import annotations

from datetime import datetime, timedelta

from brain import state as live
from brain.prompt_history import build_deep_history
from contract import templates


def _city_text() -> str:
    """{city}, the city she and he live in (settings.json → app city); a neutral wording until config/settings.json → app fills it in."""
    return (live.CITY or "").strip() or "this city"


def _persona_text() -> str:
    """{persona_name}, the name she answers to (config/settings.json → app); the shipped name until then."""
    return str(getattr(live.ctx, "persona_name", "") or templates.PERSONA_NAME or "")


def _period(hour: int) -> tuple:
    """(name, in_phrase) of the time of day, from the wall clock."""
    hour = hour % 24
    if 5 <= hour < 8:
        return "early morning", "in the early morning"
    if 8 <= hour < 12:
        return "morning", "in the morning"
    if 12 <= hour < 14:
        return "midday", "at midday"
    if 14 <= hour < 17:
        return "afternoon", "in the afternoon"
    if 17 <= hour < 19:
        return "evening", "in the evening"
    if 19 <= hour < 22:
        return "night", "at night"
    if 22 <= hour or hour < 1:
        return "late night", "late at night"
    return "the small hours", "in the small hours"


def build_picks_block() -> str:
    return ""


def _static_context(overrides: dict = None) -> dict:
    """The values that do not change within a turn ({persona_name} / {user_name} / {city});
    {danmaku_picks} is always empty and is cleared from the template."""
    values = {"danmaku_picks": "",
              "persona_name": _persona_text(),
              "user_name": live.USER_NAME or "User",
              "city": _city_text()}
    if overrides:
        values.update(overrides)
    return values


def _fill_placeholders(template: str, values: dict) -> str:
    """Replace known placeholders in one pass: filled-in text is never scanned again. A placeholder with no
    value is left as is, for the leftover check to report."""
    return templates._PLACEHOLDER_RE.sub(
        lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def _fill_static_context(template: str, overrides: dict = None) -> str:
    """Fill only the fixed placeholders of the cached prefix (byte-identical on every call)."""
    return _fill_placeholders(template, _static_context(overrides))


def _warn_leftovers(kind: str, text: str) -> None:
    """Known placeholders left after filling mean the template and the code disagree: warn and carry on."""
    left = templates.leftover_placeholders(text)
    if left:
        print(f"[PO] {kind} prompt still has placeholders after filling: {left}")


def _deep_time(context_hour: int = None) -> dict:
    """The turn's clock: the weekday and the time of day her prompts speak in."""
    now = datetime.now(live.LOCAL_TZ)
    hour = now.hour
    logical_day = now - timedelta(days=1) if hour < live.SESSION_BOUNDARY_HOUR else now
    weekday_idx = logical_day.weekday()
    weekday = _WEEKDAYS[weekday_idx]
    yesterday_idx = (weekday_idx - 1) % 7
    weekday_yesterday = _WEEKDAYS[yesterday_idx]
    if context_hour is not None:
        _, phrase = _period(context_hour)
        display = context_hour % 24
        display = 0 if display == 0 else (display if display <= 12 else display - 12)
        time_str = f"It is around {display} o'clock {phrase}."
    else:
        time_str = _local_time_str()
    if hour < live.SESSION_BOUNDARY_HOUR:
        actual_weekday = _WEEKDAYS[now.weekday()]
        weekday_note = (f"{weekday} (or really {actual_weekday} by now — the hours slipped past midnight "
                        "without me noticing and the date has rolled over)")
    else:
        weekday_note = weekday
    return {"now": now, "hour": hour, "logical_day": logical_day, "weekday_idx": weekday_idx,
            "weekday": weekday, "weekday_yesterday": weekday_yesterday, "weekday_note": weekday_note,
            "time_str": time_str}


def _fill_deep_defaults(template: str, *,
                        memories_override: str = None,
                        history_override: str = None,
                        picks_block: str = "",
                        context_hour: int = None,
                        slots: dict = None) -> str:
    """The placeholder filling shared by the deep, surface and reflection prompts; `slots` carries this turn's
    values, and memory and history are only built when the template has a placeholder for them."""
    clock = _deep_time(context_hour)
    values = _static_context()
    values.update({
        "current_time": clock["time_str"],
        # the picks are injected only into a live deep turn (build_messages passes picks_block)
        "danmaku_picks": picks_block,
    })
    if "{memories_block}" in template:
        values["memories_block"] = (memories_override if memories_override is not None
                                    else live.ctx.memory_block())
    if "{conversation_history}" in template:
        values["conversation_history"] = (history_override if history_override is not None
                                          else build_deep_history())
    if slots:
        values.update(slots)
    return _fill_placeholders(template, values)


_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _local_time_str() -> str:
    now = datetime.now(live.LOCAL_TZ)
    label = _period(now.hour)[0]
    if now.hour < live.SESSION_BOUNDARY_HOUR:
        logical_weekday = _WEEKDAYS[(now - timedelta(days=1)).weekday()]
        actual_weekday = _WEEKDAYS[now.weekday()]
        return (f"It is now {logical_weekday} {label}, {now.hour:02d}:00 "
                f"(or really {actual_weekday} by now — the hours slipped past midnight without me noticing "
                "and the date has rolled over).")
    weekday = _WEEKDAYS[now.weekday()]
    return f"It is now {weekday} {label}, {now.hour:02d}:00."
