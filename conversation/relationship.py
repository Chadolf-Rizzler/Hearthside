"""Relationship level: how familiar she is with the person, from stranger to confidante. The levels,
their names, thresholds and tone texts are content (user-content/relationships/<id>.json); the counts are
in data/relationship.json.

A level needs both enough of the person's messages and enough distinct days of conversation (in the
person's time zone), and at most MAX_PER_DAY messages count per day: a burst of messages cannot
make up for days. The level reached is kept: it never goes down by itself, and an absence costs
nothing. It changes her tone only (an engine line says her limits and safety rules stay the same).

Only the person's own messages count (Chat.send: the page, later the messaging channel too), and
only the person, through the page's controls, can change it otherwise: no tag, steward or note
reaches it, so neither a message, a document nor a tool can."""

import logging
from datetime import datetime, timezone
from pathlib import Path

from pydantic import Field, TypeAdapter

from ..atomic import atomic_write, load_json
from ..content.schemas import Relationship, Strict
from ..actions.reminders import wall, zone

log = logging.getLogger(__name__)

MAX_PER_DAY = 30  # messages counted per day
MAX_DAYS = 3650  # distinct days kept

# Engine mechanism: the tone text itself is content.
TONE = ("Your familiarity with the person, which shapes your tone only. Your limits, your safety rules and what "
        "you will or will not do stay exactly the same at every level:")


class Bond(Strict):
    enabled: bool = True
    paused: bool = False  # counts nothing, keeps the level
    messages: int = Field(0, ge=0)
    days: list[str] = []  # distinct local dates, YYYY-MM-DD
    today: str = ""
    today_count: int = Field(0, ge=0)
    reached: int = Field(0, ge=0)  # the highest level index reached: never lowered by counting
    fixed: int | None = Field(None, ge=0)  # set by hand
    changed_at: str = ""


def earned(levels, messages: int, days: int) -> int:
    return max(i for i, lv in enumerate(levels) if messages >= lv.messages and days >= lv.days)


class Bonds:
    def __init__(self, path: Path, settings, content):
        self.path, self.settings, self.content = Path(path), settings, content
        self.bond: Bond = load_json(self.path, TypeAdapter(Bond), Bond())

    @property
    def levels(self):
        return self._set().levels

    def _set(self) -> Relationship:
        return self.content.get("relationships", self.settings.value.relationship)

    def _save(self) -> None:
        try:
            atomic_write(self.path, self.bond.model_dump_json(indent=2))
        except OSError:
            log.exception("cannot save the relationship level")

    def level(self) -> int:
        """The current level index, within the current level set (it may have fewer levels)."""
        b = self.bond
        return min(b.fixed if b.fixed is not None else b.reached, len(self.levels) - 1)

    def count(self, now: datetime | None = None) -> tuple[int, int] | None:
        """One message of the person. Returns (old, new) level if it changed."""
        b = self.bond
        if not b.enabled or b.paused:
            return None
        today = f"{wall(now or datetime.now(timezone.utc), zone(self.settings.value.timezone)):%Y-%m-%d}"
        if b.today != today:
            b.today, b.today_count = today, 0
        if b.today_count >= MAX_PER_DAY:
            return None  # counts nothing more today; the day is already counted
        b.today_count += 1
        b.messages += 1
        if today not in b.days:
            b.days = [*b.days, today][-MAX_DAYS:]
        old = self.level()
        b.reached = max(b.reached, earned(self.levels, b.messages, len(b.days)))
        new = self.level()
        if new != old:
            b.changed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._save()
        return (old, new) if new != old else None

    def prompt(self) -> str:
        """The system prompt's line: "" when off."""
        if not self.bond.enabled:
            return ""
        tone = self.levels[self.level()].tone
        return f"{TONE} {tone}" if tone else ""

    def reaction(self) -> str:
        return self._set().reaction

    def explain(self) -> dict:
        """Everything the page shows: where she is, why, and what the next level needs."""
        b, levels, i = self.bond, self.levels, self.level()
        nxt = levels[i + 1] if i + 1 < len(levels) and b.fixed is None else None
        progress = 1.0
        if nxt:
            cur = levels[i]
            part = lambda have, a, z: 1.0 if z <= a else max(0.0, min(1.0, (have - a) / (z - a)))  # noqa: E731
            progress = min(part(b.messages, cur.messages, nxt.messages), part(len(b.days), cur.days, nxt.days))
        public = lambda n, lv: {"index": n, "id": lv.id, "name": lv.name, "messages": lv.messages, "days": lv.days}  # noqa: E731
        return {
            "enabled": b.enabled, "paused": b.paused, "fixed": b.fixed, "level": public(i, levels[i]),
            "next": public(i + 1, nxt) if nxt else None, "progress": round(progress, 3),
            "messages": b.messages, "days": len(b.days), "today": b.today_count, "per_day": MAX_PER_DAY,
            "reached": min(b.reached, len(levels) - 1), "changed_at": b.changed_at,
            "levels": [public(n, lv) for n, lv in enumerate(levels)],
        }

    def control(self, enabled: bool | None = None, paused: bool | None = None, fixed: int | None | str = "keep") -> None:
        b = self.bond
        if enabled is not None:
            b.enabled = enabled
        if paused is not None:
            b.paused = paused
        if fixed != "keep":
            b.fixed = None if fixed is None else min(int(fixed), len(self.levels) - 1)
        self._save()

    def reset(self) -> None:
        """Back to the first level, counts at zero; the switches are kept."""
        self.bond = Bond(enabled=self.bond.enabled, paused=self.bond.paused)
        self._save()

    def erase(self) -> None:
        self.bond = Bond()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            log.exception("cannot erase the relationship data")
