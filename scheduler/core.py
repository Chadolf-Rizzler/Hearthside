"""The reminders themselves: what is set, what is due, what fired, what was missed while the stack was off.

Everything here is clock-injected (`clock=` returns an aware datetime) so the tests run without waiting, and the
delivery is injected too (`deliver(entry) -> "stage" | "telegram" | "wait"`), so this module never touches a socket.
"""


from __future__ import annotations

import re
import threading
import unicodedata
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from scheduler import config, recur, store

DEFAULT_SNOOZE_MINUTES = 10
MAX_TEXT = 500
KEPT = 20                    # missed / fired entries kept for the page


def _utc(moment) -> datetime:
    return moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


# Words that carry no reminder: articles and one-letter elisions ("m'étirer" -> "etirer").
_JOINERS = frozenset({
    "a", "an", "the", "le", "la", "les", "un", "une", "des", "du", "de", "d", "pour", "for", "to",
    "my", "me", "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses", "s", "m", "t", "c",
    "j", "qu",
})


def _words(text) -> list:
    """The comparable words of a reminder or a token: casefolded, accents and apostrophes removed. Joiners are
    dropped before accents are ("thé" must not become the English article "the")."""
    raw = re.sub(r"['\u2019`]", " ", str(text or "").casefold())
    raw = re.sub(r"[^0-9a-z\u00e0-\u00ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]+", " ", raw)
    kept = [word for word in raw.split() if word not in _JOINERS]
    return ["".join(char for char in unicodedata.normalize("NFD", word)
                    if not unicodedata.combining(char)) for word in kept]


def _same_word(one: str, other: str) -> bool:
    """One word identifies another: same spelling, a shared stem, or a near miss (typo)."""
    if one == other:
        return True
    if len(one) < 4 or len(other) < 4:
        return False
    if one.startswith(other) or other.startswith(one):
        return True
    prefix = 0
    for left, right in zip(one, other):
        if left != right:
            break
        prefix += 1
    if prefix >= 4:                    # a shared stem: "etirer" / "etirement"
        return True
    return SequenceMatcher(None, one, other).ratio() >= 0.82


class Scheduler:
    """The reminder list, the due check and the missed-reminder policy; one instance per brain process."""

    def __init__(self, root, clock=None, config_fn=None, tz_name=None, deliver=None, log=print):
        self.root = root
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._config = config_fn or (lambda: config.current(root))
        self._tz_name = tz_name or (lambda: config.app_timezone(root))
        self._deliver = deliver or (lambda entry: "wait")
        self._log = log
        self._lock = threading.RLock()
        self._creates = deque()
        self.doc = store.read(root)

    # ── what the rest of the brain reads ──
    def now(self) -> datetime:
        return _utc(self._clock())

    def tz_name(self) -> str:
        return str(self._tz_name() or "UTC")

    def local_now(self) -> datetime:
        return self.now().astimezone(recur.zone(self.tz_name()))

    def config(self) -> dict:
        return self._config()

    def reminders(self) -> list:
        with self._lock:
            return list(self.doc["reminders"])

    def missed(self) -> list:
        with self._lock:
            return list(self.doc.get("missed") or [])[-KEPT:]

    def public_one(self, reminder, now=None) -> dict:
        """One reminder as the page and the tool results show it (local time in its own zone)."""
        tz = reminder.get("tz") or self.tz_name()
        due = recur.as_utc(reminder["due"], tz)
        return {"id": reminder["id"], "text": reminder["text"], "kind": reminder.get("kind") or "once",
                "due": reminder["due"], "due_local": due.astimezone(recur.zone(tz)).strftime("%Y-%m-%d %H:%M"),
                "label": recur.describe(reminder, tz), "tz": tz, "fires": int(reminder.get("fires") or 0),
                "pending": bool(reminder.get("pending_since")), "overdue": due <= (now or self.now())}

    def public(self) -> list:
        now = self.now()
        with self._lock:
            return [self.public_one(reminder, now) for reminder in self.doc["reminders"]]

    # ── creating ──
    @staticmethod
    def _text(value) -> str:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text:
            raise ValueError("a reminder needs something to say")
        if len(text) > MAX_TEXT:
            raise ValueError(f"a reminder may be at most {MAX_TEXT} characters")
        return text

    def _gate(self, moment, settings):
        """The two brakes on creation: the hard cap, and a rate limit so a looping model cannot fill the file."""
        window = moment - timedelta(hours=1)
        while self._creates and self._creates[0] < window:
            self._creates.popleft()
        if len(self.doc["reminders"]) >= int(settings.get("max_active") or 0):
            raise ValueError(f"there are already {len(self.doc['reminders'])} reminders — cancel one first "
                             f"(the cap is {settings.get('max_active')})")
        if len(self._creates) >= int(settings.get("max_creates_per_hour") or 0):
            raise ValueError("too many reminders created in the last hour — wait a little before setting more")

    def add(self, text, when=None, recurrence=None, now=None, source="user") -> dict:
        """Set one reminder: `when` (absolute, relative or plain words) or `recurrence`, never both required."""
        settings = self._config()
        if not settings.get("enabled"):
            raise ValueError("reminders are switched off (settings.json → scheduler)")
        clean = self._text(text)
        moment = now or self.now()
        with self._lock:
            self._gate(moment, settings)
            tz_name = self.tz_name()
            reminder = {"id": f"r-{uuid.uuid4().hex[:8]}", "text": clean, "source": source, "tz": tz_name,
                        "created_at": moment.isoformat(), "fires": 0, "last_fired": None}
            if recurrence:
                reminder.update(recur.parse_recurrence(recurrence))
                if reminder["kind"] == "interval":
                    reminder["anchor"] = moment.isoformat()
                    reminder["due"] = (moment + timedelta(minutes=reminder["every_minutes"])).isoformat()
                else:
                    probe = dict(reminder, due=moment.isoformat())
                    reminder["due"] = recur.next_occurrence(probe, moment, tz_name).isoformat()
            else:
                reminder["kind"] = "once"
                reminder["due"] = recur.parse_when(when, moment, tz_name).isoformat()
            self.doc["reminders"].append(reminder)
            self._creates.append(moment)
            self._save()
        return dict(reminder)

    # ── list, cancel, snooze ──
    def matches(self, token) -> list:
        """Every reminder an id or a word from its text points at (accents, apostrophes and typos included)."""
        raw = str(token or "").strip()
        needle = _words(raw)
        if not raw:
            return []
        with self._lock:
            exact = [r for r in self.doc["reminders"] if r["id"] == raw]
            if exact:
                return exact
            if not needle:
                return []
            found = []
            for reminder in self.doc["reminders"]:
                hay = _words(reminder.get("text"))
                if all(any(_same_word(word, other) for other in hay) for word in needle):
                    found.append(reminder)
        return found

    def find(self, token):
        """The reminder a word from it, or its id, points at: the most recent match wins."""
        found = self.matches(token)
        return found[-1] if found else None

    def cancel(self, token) -> dict:
        """Cancel a reminder by id or by words from its text. ValueError when nothing matches, or when several do:
        asking which one is safer than guessing."""
        found = self.matches(token)
        if not found:
            raise ValueError(f"no reminder matches {str(token or '').strip()!r}")
        if len(found) > 1:
            names = "; ".join(f"{row['id']} ({row['text'][:40]})" for row in found)
            raise ValueError(f"several reminders match {str(token or '').strip()!r}: {names} — which one?")
        reminder = found[0]
        with self._lock:
            self.doc["reminders"] = [r for r in self.doc["reminders"] if r["id"] != reminder["id"]]
            self.doc["pending"] = [p for p in self.doc.get("pending") or [] if p.get("id") != reminder["id"]]
            self._save()
        return dict(reminder)

    def snooze(self, token=None, minutes=None, now=None) -> dict:
        """Snooze: the most recent reminder (or the one named) again, `minutes` from now."""
        try:
            minutes = int(minutes if minutes is not None else DEFAULT_SNOOZE_MINUTES)
        except (TypeError, ValueError):
            raise ValueError("snooze minutes must be a whole number") from None
        if not 1 <= minutes <= recur.MAX_INTERVAL_MINUTES:
            raise ValueError(f"snooze minutes must be between 1 and {recur.MAX_INTERVAL_MINUTES}")
        moment = now or self.now()
        target = self.find(token) if token else None
        if target is None:
            last = self.doc.get("last") or {}
            if not str(last.get("text") or "").strip():
                raise ValueError("there is nothing to snooze yet")
            text = last["text"]
        else:
            text = target["text"]
            if target.get("kind") == "once":
                # it has not fired yet: move it, do not duplicate it
                with self._lock:
                    target["due"] = (moment + timedelta(minutes=minutes)).isoformat()
                    target.pop("pending_since", None)
                    self._save()
                return dict(target)
        with self._lock:
            # the same reminder must not also go out from an older delivery still waiting
            self.doc["pending"] = [p for p in self.doc.get("pending") or [] if p.get("text") != text]
            reminder = self._one_shot(text, moment + timedelta(minutes=minutes), source="snooze")
            self.doc["reminders"].append(reminder)
            self._save()
        return dict(reminder)

    def _one_shot(self, text, due, source="snooze") -> dict:
        return {"id": f"r-{uuid.uuid4().hex[:8]}", "text": text, "source": source, "tz": self.tz_name(),
                "created_at": self.now().isoformat(), "fires": 0, "last_fired": None, "kind": "once",
                "due": _utc(due).isoformat()}

    # ── firing ──
    def _remember(self, entry, moment) -> None:
        self.doc["last"] = {"text": entry["text"], "id": entry.get("id"), "at": moment.isoformat()}

    def _fired_entry(self, reminder, moment, late=False, asked_at=None) -> dict:
        entry = {"id": reminder["id"], "text": reminder["text"], "tz": reminder.get("tz"),
                 "due": reminder["due"], "late": bool(late)}
        if asked_at:
            entry["asked_at"] = asked_at
        return entry

    def _take_due(self, moment) -> list:
        """Every reminder due at `moment`, taken out of the list (repeats are advanced, never fired twice)."""
        out = []
        with self._lock:
            if not any(recur.as_utc(row["due"], row.get("tz")) <= moment for row in self.doc["reminders"]):
                return out                     # nothing due: no file write on a quiet tick
            keep = []
            for reminder in self.doc["reminders"]:
                if recur.as_utc(reminder["due"], reminder.get("tz")) > moment:
                    keep.append(reminder)
                    continue
                out.append(self._fired_entry(reminder, moment))
                reminder["fires"] = int(reminder.get("fires") or 0) + 1
                reminder["last_fired"] = moment.isoformat()
                if reminder.get("kind") == "once":
                    self.doc["fired"] = (self.doc.get("fired") or [] + [dict(out[-1])])[-KEPT:]
                else:
                    reminder["due"] = recur.next_occurrence(reminder, moment, reminder.get("tz")).isoformat()
                    keep.append(reminder)
            self.doc["reminders"] = keep
            for entry in out:
                self._remember(entry, moment)
            self._save()
        return out

    def tick(self, now=None) -> list:
        """Fire what is due and retry what is still waiting; one delivery attempt per reminder per call."""
        moment = now or self.now()
        if not self._config().get("enabled"):
            return []
        due = self._take_due(moment)
        with self._lock:
            pending = list(self.doc.get("pending") or [])
            if not due and not pending:
                return []                      # nothing happened: no write, no delivery attempt
            waiting = pending + due
            self.doc["pending"] = []
            self._save()
        still = []
        for entry in waiting:
            try:
                where = self._deliver(entry) or "wait"
            except Exception as error:
                self._log(f"[scheduler] could not deliver a reminder: {error}")
                where = "wait"
            if where == "wait":
                entry["pending_since"] = entry.get("pending_since") or moment.isoformat()
                still.append(entry)
            else:
                entry["where"] = where
                self.doc["fired"] = (self.doc.get("fired") or [] + [dict(entry)])[-KEPT:]
        with self._lock:
            self.doc["pending"] = still
            self._save()
        return due

    def startup(self, now=None) -> list:
        """What came due while the stack was off: a young one fires once now, an old one is dropped and listed.

        Nothing is delivered here: the entries go to the pending queue, so the first tick sends them the moment a
        page (or the chat channel) is there. A repeat keeps running; only the occurrence that was missed is lost.
        """
        moment = now or self.now()
        settings = self._config()
        if not settings.get("enabled"):
            return []
        limit = timedelta(minutes=int(settings.get("missed_age_minutes") or 0))
        caught = []
        with self._lock:
            keep = []
            changed = False
            for reminder in self.doc["reminders"]:
                due = recur.as_utc(reminder["due"], reminder.get("tz"))
                if due > moment:
                    keep.append(reminder)
                    continue
                changed = True
                # a repeat remembers only its next time: the occurrence that was missed is the latest one before now
                missed_at = due if reminder.get("kind") == "once" else recur.last_occurrence(
                    reminder, moment, reminder.get("tz"))
                if moment - missed_at <= limit:
                    asked_at = missed_at.astimezone(recur.zone(reminder.get("tz"))).strftime("%H:%M")
                    caught.append(self._fired_entry(reminder, moment, late=True, asked_at=asked_at))
                    reminder["fires"] = int(reminder.get("fires") or 0) + 1
                    reminder["last_fired"] = moment.isoformat()
                else:
                    self.doc["missed"] = (self.doc.get("missed") or [] + [{
                        "text": reminder["text"], "due": reminder["due"], "at": moment.isoformat()}])[-KEPT:]
                if reminder.get("kind") == "once":
                    continue                      # fired or missed, a one-shot is finished either way
                reminder["due"] = recur.next_occurrence(reminder, moment, reminder.get("tz")).isoformat()
                keep.append(reminder)
            if not changed:
                return caught                     # nothing was due: a start-up writes nothing
            self.doc["reminders"] = keep
            self.doc["pending"] = (self.doc.get("pending") or []) + caught
            for entry in caught:
                self._remember(entry, moment)
            self._save()
        return caught

    def _save(self) -> None:
        store.write(self.root, self.doc)
