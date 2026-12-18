"""The model's untrusted text, both ways: text quoted into a prompt as data, JSON operations read
out of a reply, and the check that a quote really is the person's own words of this turn."""

import json

from ..conversation.expression import strip_reasoning

MIN_QUOTE = 3


def first_json(reply: str):
    """The first JSON object or list in the model's reply, found in prose or code fences; None if absent."""
    text = strip_reasoning(reply)
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    try:
        return json.JSONDecoder().raw_decode(text[min(starts):])[0] if starts else None
    except ValueError:
        return None


def operations(reply: str):
    """The model's {"operations": [...]} (or bare list); None if absent."""
    data = first_json(reply)
    return data.get("operations") if isinstance(data, dict) else data


def data(text: str) -> str:
    """A memory as quoted data: JSON string (no line breaks to escape the note), no format tags."""
    return json.dumps(text.translate(str.maketrans("[]{}<>", "()()‹›")), ensure_ascii=False)


def turn_words(said: list[tuple[str, str]]) -> list[str]:
    """The person's message(s) of this turn, from (role, text) pairs: the user messages after the last
    companion message before the newest one. A steward's quote must come from these: an earlier request,
    already handled, must not ground a duplicate when the companion merely confirms it again."""
    roles = [r for r, _ in said]
    end = len(roles) - next((i for i, r in enumerate(reversed(roles)) if r == "user"), len(roles))
    start = end
    while start > 0 and roles[start - 1] == "user":
        start -= 1
    return [t for _, t in said[start:end]]


def quoted(quote: str, words: list[str]) -> bool:
    """An exact quote of the person's own words, long enough to mean something."""
    quote = quote.strip()
    return len(quote) >= MIN_QUOTE and any(quote in w for w in words)
