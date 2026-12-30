"""The common reply format: what is said, what is thought, the emotion, sound effects, a language switch.

  [joy] said text {laugh} more said text <thought>private, never shown or spoken</thought> [lang:fr]

An emotion moves the avatar's face and body, never the voice. The vocabulary given to the model is generated from the
emotion set (user-content/emotions). The parser tolerates the model's deviations:
case, spaces, near-miss spellings, `[emotion: joy]`, `<think>` blocks, tags split across chunks.
An unknown emotion maps to the closest one, never refused; a sound without a recording is dropped."""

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
RESERVED = (*ENGINE_TAGS, "lang", "language", "emotion")  # what an emotion cannot be called

# A reasoning server's thinking (unclosed: up to the end), not the companion's own <thought>.
REASONING = re.compile(r"<\s*think(?:ing)?\s*>.*?(?:<\s*/\s*think(?:ing)?\s*>|$)", re.I | re.S)


def strip_reasoning(text: str) -> str:
    """Kept in history, but never re-sent: it would fill the model's context within a few turns."""
    return REASONING.sub("", text)


def closest_emotion(name: str, emotions: EmotionSet) -> str:
    """The emotion with this id or this other name, else the closest spelling, else the default (the first one)."""
    names = {n: e.id for e in emotions.emotions for n in e.also} | {e.id: e.id for e in emotions.emotions}
    match = difflib.get_close_matches(name.strip().lower(), names, n=1, cutoff=0.6)  # an exact one comes first
    return names[match[0]] if match else emotions.emotions[0].id


def recorded(emotions: EmotionSet) -> list[str]:
    """The sound effects that can be heard."""
    return [name for name, file in emotions.sounds.items() if file]


class ReplyParser:
    """Incremental: feed() each streamed chunk, then feed("", final=True). Returns page events:
    delta (said text), emotion (the first tag, then on change), sound, language. Thoughts are kept, never emitted."""

    def __init__(self, emotions: EmotionSet, languages: list[str]):
        self.emotions, self.languages = emotions, languages
        self.buf, self.thinking = "", False
        self.said: list[str] = []
        self.thoughts: list[str] = []
        self.emotion = emotions.emotions[0].id  # no tag at all: the default emotion
        self.tagged = False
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
        if sound:  # never read out as text; some models write unasked ones
            if found := difflib.get_close_matches(sound.lower(), recorded(self.emotions), n=1, cutoff=0.6):
                out.append({"type": "sound", "sound": found[0]})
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
        if emotion != self.emotion or not self.tagged:  # the first is always told: the avatar still shows the last reply's
            self.emotion, self.tagged = emotion, True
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
    default = emotions.emotions[0].id
    doc = [
        "How to write your replies (the engine reads this format):",
        "- Write what you say out loud as plain text.",
        "- Start with your emotion in square brackets, and write a new one only when it really changes, "
        f"for example: [{default}] ... [{emotions.emotions[-1].id}] ... It shows on your face; it is never read out.",
        "- Emotions (use these exact words): "
        + ", ".join(f"{e.id} ({e.description})" if e.description else e.id for e in emotions.emotions) + ".",
        f"  Feel what the moment calls for, no more: in an ordinary exchange, stay {default}.",
    ]
    if sounds := recorded(emotions):
        doc.append("- Sound effects go in curly braces where they happen in your speech, now and then: "
                   + ", ".join(f"{{{s}}}" for s in sounds) + ". No others, and no stage directions such as *laughs*.")
    else:
        doc.append("- No sound effects or stage directions such as *laughs*: put them into words or leave them out.")
    doc.append("- Private thoughts the person never sees or hears go in <thought>...</thought>.")
    if len(languages) > 1:
        doc.append(
            "- If the person asks you to speak another language, write [lang:<code>] once, then reply in that "
            "language from then on. Languages: "
            + ", ".join(f"{code} ({name})" for code, name in languages.items())
            + f". You are speaking: {current}."
        )
    return "\n".join(doc)
