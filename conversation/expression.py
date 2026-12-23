"""The common reply format: what is said, what is thought, the emotion, sound effects, a language switch.

  [joy] said text {laugh} more said text <thought>private, never shown or spoken</thought> [lang:fr]

The vocabulary and the format's documentation given to the model are generated from the emotion set,
so a new emotion in the JSON is usable without code. The parser tolerates the model's deviations:
case, spaces, near-miss spellings, `[emotion: joy]`, `<think>` blocks, tags split across chunks.
An unknown emotion maps to the closest one, never refused."""

import difflib
import re

from content.schemas import EmotionSet

_NAME = r"[A-Za-z][\w-]*"
_THINK = r"think|thinking|thought|thoughts"
# A complete tag. `[text](url)` is a markdown link, not a tag.
TAG = re.compile(
    rf"\[\s*({_NAME})\s*(?:[:=]\s*({_NAME})\s*)?\](?!\()"
    rf"|\{{\s*({_NAME})\s*\}}"
    rf"|<\s*(/?)\s*(?:{_THINK})\s*>",
    re.I,
)
# The start of a tag at the very end of the text: held back until the next chunk completes or breaks it.
PARTIAL = re.compile(rf"(?:\[\s*(?:{_NAME}\s*(?:[:=]\s*[\w-]*\s*)?)?|\{{\s*[\w-]*\s*|<\s*/?\s*[A-Za-z]*\s*)$")


TERMINAL = {"done", "interrupted", "error"}  # the last event of a turn's stream (chat.py)
ENGINE_TAGS = ("remind", "tool", "muse")  # reminders.HOW, tools.NOTE, chat.CONSIDER; never emotions

# A reasoning server's thinking (unclosed: up to the end), not the companion's own <thought>.
REASONING = re.compile(r"<\s*think(?:ing)?\s*>.*?(?:<\s*/\s*think(?:ing)?\s*>|$)", re.I | re.S)


def strip_reasoning(text: str) -> str:
    """Kept in history, but never re-sent: it would fill the model's context within a few turns."""
    return REASONING.sub("", text)


def _closest(name: str, choices: list[str]) -> str | None:
    match = difflib.get_close_matches(name, choices, n=1, cutoff=0.6)
    return match[0] if match else None


def closest_emotion(name: str, emotions: EmotionSet) -> str:
    """Exact id, else the closest spelling, else the first emotion of a register named so,
    else the set's default (its first emotion)."""
    ids = [e.id for e in emotions.emotions]
    name = name.strip().lower()
    if name in ids:
        return name
    if found := _closest(name, ids):
        return found
    if (register := _closest(name, list(emotions.registers))) and emotions.registers[register]:
        return emotions.registers[register][0]
    return ids[0]


class ReplyParser:
    """Incremental: feed() each streamed chunk, then feed("", final=True). Returns page events:
    delta (said text), emotion (on change), sound, language. Thoughts are kept, never emitted."""

    def __init__(self, emotions: EmotionSet, languages: list[str]):
        self.emotions, self.languages = emotions, languages
        self.buf, self.thinking = "", False
        self.said: list[str] = []
        self.thoughts: list[str] = []
        self.emotion = emotions.emotions[0].id  # no tag at all: the default emotion
        self.language: str | None = None

    @property
    def text(self) -> str:
        return "".join(self.said).strip()

    def feed(self, chunk: str, final: bool = False) -> list[dict]:
        self.buf += chunk
        out: list[dict] = []
        while m := TAG.search(self.buf):
            self._text(self.buf[: m.start()], out)
            self.buf = self.buf[m.end():]
            self._tag(m, out)
        partial = None if final else PARTIAL.search(self.buf)
        cut = partial.start() if partial else len(self.buf)
        self._text(self.buf[:cut], out)
        self.buf = self.buf[cut:]
        return out

    def _text(self, text: str, out: list[dict]) -> None:
        if not text:
            return
        if self.thinking:
            self.thoughts.append(text)
        else:
            self.said.append(text)
            out.append({"type": "delta", "text": text})

    def _tag(self, m: re.Match, out: list[dict]) -> None:
        name, value, sound, closing = m.groups()
        if self.thinking or closing is not None:  # inside a thought, only its end counts
            if closing is not None:
                self.thinking = not closing
            elif self.thinking:
                self.thoughts.append(m.group(0))
            return
        if sound:
            sounds = list(self.emotions.sounds)
            found = sound.lower() if sound.lower() in sounds else _closest(sound.lower(), sounds)
            if found:  # an unknown sound is dropped: it is never read out as text
                out.append({"type": "sound", "sound": found})
            return
        if not value and name.lower() in ENGINE_TAGS:  # engine request, e.g. change reminders (reminders.HOW)
            out.append({"type": name.lower()})
            return
        if value and name.lower() in ("lang", "language"):
            found = next((i for i in self.languages if i.lower() == value.lower()), None)
            if found:  # an unknown language is ignored
                self.language = found
                out.append({"type": "language", "language": found})
            return
        emotion = closest_emotion(value if value and name.lower() == "emotion" else name, self.emotions)
        if emotion != self.emotion:
            self.emotion = emotion
            out.append({"type": "emotion", "emotion": emotion})


def spoken(text: str, emotions: EmotionSet) -> str:
    """The said text of a stored raw reply, for display."""
    parser = ReplyParser(emotions, [])
    parser.feed(text, final=True)
    return parser.text


def _words(text: str) -> str:
    """Without spaces: the page joins what it said with some, where Chinese and Japanese have none."""
    return "".join(text.split())


def cut_to_heard(raw: str, heard: str, emotions: EmotionSet) -> str | None:
    """The shortest start of a raw reply whose said text covers `heard` (all of it if it was all
    heard), or None when `heard` is not how the reply starts (another message)."""
    target, said = _words(heard), _words(spoken(raw, emotions))
    if not target or not said.startswith(target):
        return None
    if len(target) == len(said):
        return raw
    parser = ReplyParser(emotions, [])
    for i, ch in enumerate(raw):  # shortcut: quadratic, fine for replies of a few thousand characters
        parser.feed(ch)
        if len(_words(parser.text)) >= len(target):
            return raw[: i + 1]
    return None


def vocabulary(emotions: EmotionSet, languages: dict[str, str], current: str) -> str:
    """The format's documentation for the model, generated from the content files.
    Engine mechanism, not identity: written in English like the other engine notes."""
    described = {e.id: f"{e.id} ({e.description})" if e.description else e.id for e in emotions.emotions}
    grouped = [m for members in emotions.registers.values() for m in members]
    lines = [f"  {reg}: {', '.join(described[m] for m in members)}" for reg, members in emotions.registers.items()]
    if others := [described[i] for i in described if i not in grouped]:
        lines.append(f"  other: {', '.join(others)}")
    default = emotions.emotions[0].id
    doc = [
        "How to write your replies (the engine reads this format):",
        "- Write what you say out loud as plain text.",
        "- Put your emotion in square brackets before what you say, and a new one whenever it changes, "
        f"for example: [{default}] ... [{emotions.emotions[-1].id}] ...",
        "- Emotions, by register (use these exact words):",
        *lines,
        f"  Without a tag, your emotion is {default}.",
    ]
    if emotions.sounds:
        doc.append("- Sound effects go in curly braces where they happen in your speech: "
                   + ", ".join(f"{{{s}}}" for s in emotions.sounds))
    doc.append("- Private thoughts the person never sees or hears go in <thought>...</thought>.")
    if len(languages) > 1:
        doc.append(
            "- If the person asks you to speak another language, write [lang:<code>] once, then reply in that "
            "language from then on. Languages: "
            + ", ".join(f"{code} ({name})" for code, name in languages.items())
            + f". You are speaking: {current}."
        )
    return "\n".join(doc)
