"""The deep prompt (her real voice) and the surface prompt (the instant triage): the four ways a
turn can open, the per-turn slots, and the parsers that read each tier's answer back."""


from __future__ import annotations

import re

from hearthside import config as app_config
from brain import state as live
from brain.prompt_context import _fill_static_context, _warn_leftovers, build_picks_block
from brain.prompt_history import (
    _is_interrupt_user_msg,
    _user_for_llm,
    build_deep_history,
    build_surface_history,
    _clean_hint_piece,
    build_thinking_history,
)
from brain.prompt_history import load_surface_template, load_template, load_thinking_template
from contract import emotions, markers, templates


DEEP_INSTRUCTION_NORMAL = "Reply with what you want to say (if you want to say anything): put the spoken words in quotes with a [register_emotion] tone tag in front, and include your thoughts and actions."
DEEP_INSTRUCTION_NORMAL_BLURT = "Picking up from what you just blurted out, keep replying with what you want to say (if you want to keep going): put the spoken words in quotes with a [register_emotion] tone tag in front, and include your thoughts and actions."
DEEP_INSTRUCTION_INTERRUPT = "Answer his sudden interruption (if you want to): you may follow the interruption, or finish the thought you had started but did not get to say; put the spoken words in quotes with a [register_emotion] tone tag in front, and include your thoughts and actions."
DEEP_INSTRUCTION_INTERRUPT_BLURT = "Picking up from what you just blurted out, answer his sudden interruption (if you want to keep going): you may follow the interruption, or finish the thought you had started but did not get to say; put the spoken words in quotes with a [register_emotion] tone tag in front, and include your thoughts and actions."

# the four cases' user_content (sent to the LLM as the user role). The language is not stated here:
# {language_line} at the end of the prompt is the only language instruction
USER_CONTENT_NORMAL = "Reply with what you want to say (if you want to say anything), put the spoken words in quotes, and include your thoughts and actions."
USER_CONTENT_NORMAL_BLURT = "Picking up from what you just blurted out (it was not necessarily right), keep replying with what you want to say (if you want to keep going), put the spoken words in quotes, and include your thoughts and actions. You do not repeat what you just blurted out."
USER_CONTENT_INTERRUPT = "Answer his sudden interruption (if you want to): you may follow the interruption, or finish the thought you had started but did not get to say; put the spoken words in quotes, and include your thoughts and actions."
USER_CONTENT_INTERRUPT_BLURT = "Picking up from what you just blurted out (it was not necessarily right), answer his sudden interruption (if you want to keep going): you may follow the interruption, or finish the thought you had started but did not get to say; put the spoken words in quotes, and include your thoughts and actions. You do not repeat what you just blurted out."


def _pending_mind_instruction(pending: str) -> str:
    """The pending thought: tell the deep what it is already thinking about, so it does not raise its hand twice."""
    return (
        f'What you had already decided to think about, and will have thought through in a moment, is this — {pending}. '
        f'You are on it already and the result is coming soon, so there is no need to fret over it now. '
        f'If you are happy to keep thinking along these lines, you do not have to write anything or pay it any attention. '
        f'But if something new and different comes up to think about, or you find that direction was not quite right '
        f'and needs changing, write that new bit down and put [[THINK_MORE]] at the end. '
        f'Everyday things you can answer off the cuff can just pass naturally as usual.'
    )


def _pending_mind_block() -> str:
    """{pending_mind}: that reminder while a [[THINK_MORE]] from last turn is still out; empty otherwise.
    The static [[THINK]] rules stay in the cached prefix; this adds only this turn's state."""
    with live._think_state_lock:
        pending = live._pending_think
    return _pending_mind_instruction(pending) if pending else ""


def _make_parts(static_prefix: str, dynamic_filled: str, user_content: str) -> dict:
    """The shared parts shape: the system message and the static and dynamic halves that build it."""
    return {
        "system_static": static_prefix,
        "system_dynamic": dynamic_filled,
        "system": static_prefix + dynamic_filled,
        "user_content": user_content,
    }


def _tidy_dynamic(text: str) -> str:
    """Keep an empty per-turn slot (no pending reminder, no blurt) from leaving a run of blank lines."""
    return re.sub(r"\n{3,}", "\n\n", text)


def _voice_reply_note() -> str:
    """VOICE_REPLY_NOTE when this turn's reply will be spoken (the stage with her voice on), else ""."""
    return live.VOICE_REPLY_NOTE if not live._CURRENT_CHANNEL and live._CURRENT_VOICE else ""


def _deep_instruction(is_interrupt: bool, has_blurt: bool) -> tuple:
    """The instruction and user line of the four ways a turn can open (interrupt × blurt)."""
    if is_interrupt and has_blurt:
        return DEEP_INSTRUCTION_INTERRUPT_BLURT, USER_CONTENT_INTERRUPT_BLURT
    if is_interrupt:
        return DEEP_INSTRUCTION_INTERRUPT, USER_CONTENT_INTERRUPT
    if has_blurt:
        return DEEP_INSTRUCTION_NORMAL_BLURT, USER_CONTENT_NORMAL_BLURT
    return DEEP_INSTRUCTION_NORMAL, USER_CONTENT_NORMAL


def build_messages(user_message: str, blurted_reply: str = None, reply_lang: str = None,
                   reply_lang_reason: str = "setting") -> dict:
    """Build the deep's prompt: the template splits at {current_time} into the byte-identical cached prefix and the
    per-turn part. blurted_reply=None means the deep runs alone; a string means the surface already spoke."""
    static_template, dynamic_template = templates.split_static(load_template())

    has_blurt = bool(blurted_reply)
    instruction, user_content = _deep_instruction(_is_interrupt_user_msg(user_message), has_blurt)
    instruction = _voice_reply_note() + instruction

    blurt_block = ""
    if has_blurt:
        blurt_block = (
            f'I blurted out "{blurted_reply}" '
            '(that was just my first reaction, not necessarily right; I might keep going with it, '
            'or I might need to think a moment and turn the conversation another way. What I blurted out has already been said, so there is no need to repeat it)'
        )
    language_line = emotions.language_line(reply_lang, reply_lang_reason)
    slots = {
        # pending thought: a [[THINK_MORE]] went out last turn and has not come back
        "pending_mind": _pending_mind_block(),
        "blurt_block": blurt_block,
        "say_marker": live.DEEP_TEMPLATE_SAY_MARKER_BLURT if has_blurt else live.DEEP_TEMPLATE_SAY_MARKER,
        "deep_instruction": instruction,
        "language_line": language_line,
    }
    history = build_deep_history()
    static_prefix = _fill_static_context(static_template)
    dynamic = _tidy_dynamic(live.ctx.fill_deep_defaults(dynamic_template, picks_block=build_picks_block(),
                                                history_override=history, slots=slots))
    _warn_leftovers("deep", static_prefix + dynamic)
    parts = _make_parts(static_prefix, dynamic, user_content)
    # this round's extra context (_with_round_context) goes after the history and before {pending_mind};
    # the language line is always last
    parts["_history_text"] = history
    return parts


# the dictionaries' "_meta" names (config.py LANGUAGES), uppercased for the surface template.

_SURFACE_LANG_NAMES = {code: name.upper() for code, name in app_config.LANGUAGE_NAMES.items()}


def user_language() -> str:
    """config/settings.json → app "Language you speak": one of config.py USER_LANGUAGES. The context holds it
    (hot-applied on save), so her prompts follow a change without a restart."""
    return str(getattr(live.ctx, "user_language", "") or "en").strip().lower()


def configured_language_name() -> str:
    """The surface's {detected_lang}: the configured language, under the name the surface template knows."""
    return _SURFACE_LANG_NAMES.get(user_language(), "ENGLISH")


def build_surface_messages(user_message: str) -> dict:
    """The surface template: the deep's fixed context, time and memory filling (on the surface
    budget), history limited to what was said out loud, plus the surface's own {detected_lang}."""
    static_template, dynamic_template = templates.split_static(load_surface_template())
    clean_user = _user_for_llm(user_message)
    lang = configured_language_name()
    static_prefix = _fill_static_context(static_template)
    # Only what was said out loud: the deep's planning would anchor the fast, weak surface on the old topic.
    history = build_surface_history()
    dynamic = live.ctx.fill_deep_defaults(dynamic_template, history_override=history,
                                  slots={"detected_lang": lang})
    _warn_leftovers("surface", static_prefix + dynamic)
    parts = _make_parts(static_prefix, dynamic, clean_user)
    parts["_history_text"] = history
    return parts


def _openai_messages(parts: dict, no_think: bool = False) -> list:
    """The messages in OpenAI shape: one system, one user."""
    user_content = parts["user_content"]
    if no_think:
        user_content = user_content + " /no_think"
    return [{"role": "system", "content": parts.get("system", "")},
            {"role": "user", "content": user_content}]


def _pick_stream(p, cfg, api_key=None):
    """roles installs the one metered transport on the context (config/settings.json → llm)."""
    stream = live.ctx.pick_stream
    if stream is None:
        raise RuntimeError("No model server is configured: set one up in config/settings.json → llm.")
    return stream(p, cfg, api_key)


def _with_round_context(parts: dict, context: str) -> dict:
    """This round's extra context (a benchmark or an outside injection), after the dialogue history and before
    {pending_mind} so {language_line} stays last; with no history anchor (the surface) it goes at the end."""
    if not context:
        return parts
    parts = dict(parts)
    block = "\n\n[Context supplied for this turn]\n" + context + "\n[/Context]"
    dynamic = parts.get("system_dynamic")
    anchor = parts.get("_history_text") or ""
    if dynamic is not None and anchor:
        idx = dynamic.rfind(anchor)
        if idx != -1:
            cut = idx + len(anchor)
            parts["system_dynamic"] = dynamic[:cut] + block + dynamic[cut:]
            parts["system"] = parts.get("system_static", "") + parts["system_dynamic"]
            return parts
    parts["system"] = parts.get("system", "") + block + "\n"
    if "system_dynamic" in parts:
        parts["system_dynamic"] += block + "\n"
    return parts


def _with_capabilities(parts: dict, voice: str = "self") -> dict:
    """[Your tools] (tools.capability_block), before the dialogue history. Unchanged with nothing enabled;
    voice="third" gives [Her tools] for the reflection tier, or an open would invent a "found it"."""
    builder = live.ctx.tools_capabilities
    if builder is None:
        return parts
    try:
        block = builder(voice) if voice != "self" else builder()
    except Exception as error:
        print(f"[tools] capability block skipped: {error}")
        return parts
    if not block:
        return parts
    parts = dict(parts)
    dynamic = parts.get("system_dynamic")
    anchor = parts.get("_history_text") or ""
    if dynamic is not None and anchor:
        idx = dynamic.rfind(anchor)
        if idx != -1:
            parts["system_dynamic"] = dynamic[:idx] + block + "\n\n" + dynamic[idx:]
            parts["system"] = parts.get("system_static", "") + parts["system_dynamic"]
            return parts
    text = "\n\n" + block + "\n"
    parts["system"] = parts.get("system", "") + text
    if "system_dynamic" in parts:
        parts["system_dynamic"] += text
    return parts


# ── The reflection tier's prompt and its tolerant parser: the channel names may arrive in variant spellings.
def build_thinking_messages(deep_request: str = "") -> dict:
    """The reflection tier's prompt: the deep's fixed context, time and memory filling, plus {thinking_history} and
    {deep_request}; split static from dynamic at {current_time} (every rule sits in the cached prefix)."""
    static_template, dynamic_template = templates.split_static(load_thinking_template())
    static_prefix = _fill_static_context(static_template)
    # history_override="" keeps _fill_deep_defaults from building the deep history (the reflection tier has its own)
    dynamic = live.ctx.fill_deep_defaults(dynamic_template, history_override="", slots={
        "thinking_history": build_thinking_history(),
        "deep_request": deep_request.strip() or "(No particular request this time: you are just coming back to look in on her and think about what comes next.)",
    })
    _warn_leftovers("thinking", static_prefix + dynamic)
    # Must match thinking.txt (guidance first, [ANALYSIS] last), or the model answers with a preamble whose
    # literal markers derail the parser.
    user_content = ("Output in the format agreed above: write the guidance first ([GUIDANCE_MODE] + "
                    "[GUIDANCE]), and put [ANALYSIS] last.")
    return _make_parts(static_prefix, dynamic, user_content)


# The channel tags and section headers live in contract.markers (English, with the old Chinese
# spellings accepted as alternatives). The internal keys are hint / plan / speak.
_THINK_TAGS = markers.CHANNELS
_THINK_TAG_ANY_RE = re.compile(r"</?(?:HINT|PLAN|SPEAK)>")


def _norm_think_text(raw: str) -> str:
    """Variant brackets and stray spaces inside markers become the canonical English spelling
    (`<HINT>…</HINT>`, `[ANALYSIS]`); the old Chinese names are mapped there too."""
    return markers.normalize_thinking(raw)


def _extract_think_tag(text: str, tag: str) -> str:
    """<TAG>…</TAG>; unclosed, it runs to the next tag or section header, or the end. Alone, a
    closing </TAG> takes the text before it since the previous tag or header (minus its Channel: line)."""
    name = markers.channel_tag(tag)
    m = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    if m:
        return m.group(1).strip()
    m = re.search(rf"<{name}>", text)
    if m:
        rest = text[m.end():]
        b = markers.SECTION_OR_CHANNEL_RE.search(rest)
        return (rest[:b.start()] if b else rest).strip()
    m = re.search(rf"</{name}>", text)
    if m:
        before = text[:m.start()]
        bounds = list(markers.SECTION_OR_CHANNEL_RE.finditer(before))
        piece = before[bounds[-1].end():] if bounds else before
        return markers.CHANNEL_DECL_RE.sub("", piece).strip()
    return ""


def _guidance_body(text: str) -> str:
    """The body between [GUIDANCE] and the last [ANALYSIS], tags stripped. It is the fallback when
    exactly one channel was declared but no tag could be parsed."""
    start = text.find(markers.GUIDANCE_TAG)
    if start == -1:
        return ""
    start += len(markers.GUIDANCE_TAG)
    end = text.rfind(markers.ANALYSIS_TAG)
    if end < start:
        end = len(text)
    return _THINK_TAG_ANY_RE.sub("", text[start:end]).strip()


def parse_thinking_response(raw: str) -> dict:
    """Parse the reflection tier's output leniently: the channel, <HINT>/<PLAN>/<SPEAK> and [ANALYSIS].
    [ANALYSIS] is the last one (the template puts it last), so a mention in a preamble is skipped."""
    text = _norm_think_text(raw)
    found = {name: _extract_think_tag(text, name) for name in _THINK_TAGS}

    analysis = ""
    a_idx = text.rfind(markers.ANALYSIS_TAG)
    if a_idx != -1:
        rest = text[a_idx + len(markers.ANALYSIS_TAG):]
        b = markers.SECTION_OR_CHANNEL_RE.search(rest)
        analysis = (rest[:b.start()] if b else rest).strip()

    channels = []
    chm = markers.CHANNEL_DECL_RE.search(text)
    if chm:
        channels = markers.channel_keys(chm.group(1))
    if len(channels) == 1 and not _clean_hint_piece(found[channels[0]]):
        body = _guidance_body(text)
        if body:
            found[channels[0]] = body
    if not channels:
        # no "Channel:" declaration was parsed (or a preamble hid it): infer it from the tags that have content, so it is not lost
        channels = [name for name in _THINK_TAGS if _clean_hint_piece(found[name])]

    return {
        "analysis": analysis,
        "channels": channels,
        "hint": found["hint"],
        "plan": found["plan"],
        "speak": found["speak"],
    }
