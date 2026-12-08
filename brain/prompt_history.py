"""Turning a turn into prompt text: the template caches and self-check, and parsing what the model wrote back."""


from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from brain import state as live
from contract import emotions, markers, parsing, templates


def _load(path) -> str:
    """A template file with its shared fragments expanded, ready to fill and cache."""
    return templates.expand_fragments(templates.read_text_bom(path), Path(path).parent).strip()


def load_template() -> str:
    """The cached template, loaded from its file on the first call."""
    if live._template_cache is None:
        reload_template()
    return live._template_cache


def reload_template():
    path = Path(live.TEMPLATE_FILE)
    if not path.exists():
        raise FileNotFoundError(f"template file not found: {live.TEMPLATE_FILE}")

    live._template_cache = _load(path)
    if not live._template_cache:
        raise ValueError(f"{live.TEMPLATE_FILE} is empty")
    print(f"[brain] deep template loaded: {live.TEMPLATE_FILE} ({len(live._template_cache)} characters)")


def load_surface_template() -> str:
    if live._surface_template_cache is None:
        reload_surface_template()
    return live._surface_template_cache


def reload_surface_template():
    path = Path(live.SURFACE_TEMPLATE_FILE)
    if not path.exists():
        raise FileNotFoundError(f"surface template not found: {live.SURFACE_TEMPLATE_FILE}")
    live._surface_template_cache = _load(path)
    print(f"[brain] surface template loaded: {live.SURFACE_TEMPLATE_FILE} ({len(live._surface_template_cache)} characters)")


def load_thinking_template() -> str:
    if live._thinking_template_cache is None:
        reload_thinking_template()
    return live._thinking_template_cache


def reload_thinking_template():
    path = Path(live.THINKING_TEMPLATE_FILE)
    if not path.exists():
        raise FileNotFoundError(f"reflection template not found: {live.THINKING_TEMPLATE_FILE}")
    live._thinking_template_cache = _load(path)
    print(f"[brain] reflection template loaded: {live.THINKING_TEMPLATE_FILE} ({len(live._thinking_template_cache)} characters)")


def run_template_check() -> dict:
    """Each template through contract.templates.check_template, read from disk so a BOM is caught; only logs,
    never refuses to start. The result goes into TEMPLATE_CHECK for the status endpoint."""
    result = {}
    for kind, name in (("deep", live.TEMPLATE_FILE), ("surface", live.SURFACE_TEMPLATE_FILE),
                       ("thinking", live.THINKING_TEMPLATE_FILE)):
        path = Path(name)
        try:
            text = templates.expand_fragments(path.read_bytes().decode("utf-8", errors="replace"), path.parent)
            problems = templates.check_template(kind, text)
        except OSError as e:
            problems = [f"cannot read {name}: {e}"]
        result[name] = problems
        for p in problems:
            print(f"[PO] template check: {name}: {p}")
    if not any(result.values()):
        print("[PO] template check: OK (" + ", ".join(result) + ")")
    live.TEMPLATE_CHECK = result
    live.ctx.set_template_check(result)
    return result


def _parsed_deep(deep_raw: str, blurt: str = None) -> tuple:
    """Parse deep_raw into (speech, thought), tolerant of a partial; [[THINK_MORE]] never reaches the thought, and
    blurt (the surface's line) removes the deep's repeated opening."""
    if not deep_raw:
        return "", ""
    msgs = parse_response(deep_raw, blurt=blurt)
    if not msgs:
        return "", ""
    return msgs[0].get("speech", ""), msgs[0].get("thought", "")


def _turn_deep(t: dict) -> dict:
    """One turn's parsed deep; the surface's line (say+think, or the think filler) comes in as blurt, so
    the deep's repeated opening is not counted twice."""
    raw = t.get("deep_raw", "")
    if not raw:
        return {"speech": "", "thought": "", "segments": [], "needs_help": False}
    return parse_response(raw, blurt=t.get("surface_reply") or None)[0]


def _spoken_text(text: str) -> str:
    """The words to store (history/memory): effect tags were already played and are stripped here."""
    return " ".join(emotions.strip_sfx(text or "").split())


def parse_response(raw: str, blurt: str = None) -> list:
    """Deep output -> the parsed fields, by contract.parsing.extract_deep. segments keep their sound-effect tags
    (the voice side plays them); [[THINK_MORE]] is only the needs_help switch."""
    d = parsing.extract_deep(raw or "", blurt)
    return [{"speech": d["speech"], "thought": d["thought"], "segments": d["segments"],
             "needs_help": d["needs_help"]}]


def _extract_surface_fields(raw: str) -> dict:
    """The surface's four-field format (contract.parsing.parse_surface), lenient: status is informational and never
    blocks generation. reply comes back with its effects stripped."""
    s = parsing.parse_surface(raw or "")
    return {"status": s["status"], "tone": s["tone"], "tone_raw": s["tone_raw"],
            "mode": s["mode"], "reply": _spoken_text(s["reply"]), "speak_filler": s["speak_filler"]}


def parse_surface_response(raw: str) -> list:
    """The line the surface said aloud (the think-mode filler counts too, since it is spoken as well)."""
    return [{"speech": _extract_surface_fields(raw)["reply"], "thought": ""}]


def _user_for_llm(user_field: str) -> str:
    """The clean user text for the LLM: the interrupt's internal markers are stripped."""
    if user_field.startswith(live.INTERRUPT_MARKER):
        return user_field[len(live.INTERRUPT_MARKER):]
    return user_field


def _is_interrupt_user_msg(user_message: str) -> bool:
    """Whether user_message is the synthesized interrupt form (recognised by its internal marker)."""
    return user_message.startswith(live.INTERRUPT_MARKER)


_INTERRUPT_THEY_RE = re.compile(r'^(When I was saying ".*")they( cut in: ".*")$', re.S)


def _history_user_name() -> str:
    """The other person's name in history, same rule as memory rendering (contract.templates.speaker_name)."""
    return templates.speaker_name("user", live.USER_NAME or "User")


def _render_user_line(user_field: str, user_name: str = None) -> str:
    """One history line for turn['user']: a normal message is '<user_name>：<text>' (settings.json → app's
    user_name); an interrupt keeps its sentence and only swaps the "they" inside it for his name."""
    clean = _user_for_llm(user_field)
    name = user_name or _history_user_name()
    if _is_interrupt_user_msg(user_field):
        return _INTERRUPT_THEY_RE.sub(lambda m: m.group(1) + name + m.group(2), clean)
    return f"{name}：{clean}"


def _history_speech(t: dict) -> str:
    """One line for what she said in a turn: the surface's line plus the deep's speech, its repeated
    opening removed (contract.parsing.dedupe_blurt), with no tone tags and no effects."""
    sr = (t.get("surface_reply") or "").strip()
    speech = (_turn_deep(t)["speech"] or "").strip() if t.get("deep_raw") else ""
    parts = [sr] if sr else []
    if speech and speech != sr:
        parts.append(speech)
    return _spoken_text(" ".join(parts))


def _history_time_notes(turns: list) -> tuple:
    """The sense of time for the turns rendered: (opening line, {i: separator before turn i}, closing line), each
    empty when unused. Time comes from the brain's clock (a frozen one works); no timestamp, no invented time."""
    gap = int(live.HISTORY_GAP_MINUTES or 0)
    if gap <= 0 or not turns:
        return "", {}, ""
    now = templates.parse_when(datetime.now(live.LOCAL_TZ))
    whens = [templates.parse_when(t.get("ts")) for t in turns]
    separators = {}
    prev = None
    for i, when in enumerate(whens):
        if when is not None and prev is not None:
            minutes = (when - prev).total_seconds() / 60.0
            if minutes > gap:
                separators[i] = f"(— a gap of {templates.perceived_span(minutes)} —)"
        prev = when
    opening = closing = ""
    first = next((w for w in whens if w is not None), None)
    last = next((w for w in reversed(whens) if w is not None), None)
    if first is not None and now is not None and (now - first).total_seconds() / 60.0 > gap:
        opening = f"(This next part is a conversation from {templates.when_phrase(first, now)})"
    if last is not None and now is not None and (now - last).total_seconds() / 60.0 > gap:
        closing = f"(The last turn was {templates.when_phrase(last, now)}; this is a new stretch.)"
    return opening, separators, closing


def build_surface_history() -> str:
    """For the surface: a short second-person transcript of what was said out loud only, no tags and no
    thoughts, with time lines where the gap is long."""
    turns = live.ctx.unconsolidated_turns()
    if not turns:
        return ""
    # an open turn: no line from him, and the cue stays out (it belongs to the deep)
    shown = [t for t in turns
             if t.get("inject_cue") or not t.get("open_cue") or t.get("deep_raw") or t.get("surface_reply")]
    opening, separators, closing = _history_time_notes(shown)
    lines = [opening] if opening else []
    for i, t in enumerate(shown):
        if i in separators:
            lines.append(separators[i])
        speak_verb = "You were about to say" if t.get("interrupted", False) else "You"
        if t.get("inject_cue"):
            # an injected-guidance turn: a bare bracketed line, kept in history as is (the surface sees it too, for continuity)
            lines.append(t["inject_cue"])
        elif not t.get("open_cue"):
            lines.append(_render_user_line(t['user']))
        # The surface only sees what was said out loud: no deep raw text, no thought or think_hint
        # planning. Feeding it planning anchors the fast, weak surface on the old topic.
        speech = _history_speech(t)
        if speech:
            lines.append(f'{speak_verb}: "{speech}"')
    if closing:
        lines.append(closing)
    return "[Recent conversation]\n" + "\n".join(lines)


def _pinned_plan(visible_hints: list) -> str:
    """The reflection tier's plan holds until a new one replaces it: once its turn's think_hint leaves the window,
    the plan is added at the top of the history. visible_hints is the think_hint text this history shows."""
    with live._think_lock:
        entries = list(live.THINKING_LOG)
    for e in reversed(entries):
        plan = _clean_hint_piece(e.get("plan", ""))
        if plan:
            return "" if any(plan in h for h in visible_hints) else plan
    return ""


def build_deep_history() -> str:
    """For the deep: first-person narration including the inner thoughts, over the recent window only, with time
    lines where the gap is long."""
    turns = live.ctx.unconsolidated_turns()
    if not turns:
        return ""
    # The history ends with this turn's own words (or the interrupt / open cue): the surface line
    # already spoken is in {blurt_block}, so history must not repeat it (the deep would echo it).
    current_id = turns[-1].get("turn_id")
    keep = max(0, int(live.HISTORY_THOUGHT_TURNS or 0))
    earlier = turns[:-1]
    thought_ids = {t.get("turn_id") for t in earlier[-keep:]} if keep else set()
    lines = []
    plan = _pinned_plan([t.get("think_hint") or "" for t in earlier if t.get("turn_id") in thought_ids])
    if plan:
        lines.append(f"A plan I worked out earlier and still mean to follow: {plan}")
    opening, separators, closing = _history_time_notes(turns)
    if opening:
        lines.append(opening)
    for i, t in enumerate(turns):
        if i in separators:
            lines.append(separators[i])
        lines.extend(_deep_history_turn(t, current_id, t.get("turn_id") in thought_ids))
    if closing:
        lines.append(closing)
    return "[Earlier conversation]\n" + "\n\n".join(lines)


def _deep_history_turn(t: dict, current_id, shows_thoughts: bool) -> list:
    """One turn of the deep history: the operator cue, or his line and what she said and thought."""
    deep_raw, sr = t.get("deep_raw", ""), t.get("surface_reply", "")
    inject_cue, open_cue = t.get("inject_cue"), t.get("open_cue")
    if inject_cue:
        # an injected-guidance turn: a bare bracketed line that stays in history, no line from him
        lines = [inject_cue]
    elif open_cue:
        # an open turn (she speaks first): never a line from him. The bracketed cue is shown only while
        # she has not spoken; the cue itself is never stored, only what she said.
        if not deep_raw and not sr:
            return [open_cue]
        lines = []
    else:
        lines = [_render_user_line(t['user'])]

    if not deep_raw and t.get("turn_id") == current_id:
        return lines
    if t.get("interrupted", False):
        say_marker = f"{markers.SAY_TAG} (she was cut off)"
    else:
        say_marker = markers.SAY_TAG
    speech = _history_speech(t)
    reply_line = f'{say_marker} "{speech}"' if speech else ""
    if deep_raw and shows_thoughts:
        thought = _turn_deep(t)["thought"]
        if thought:
            reply_line = (reply_line + "\n" if reply_line else "") + f"{markers.THINK_TAG} {thought}"
    hint = t.get("think_hint")
    if hint and shows_thoughts and (deep_raw or sr):
        reply_line = (reply_line + "\n" if reply_line else "") + f"{markers.THINK_TAG} {hint}"
    if reply_line:
        lines.append(reply_line)
    return lines


def _render_thinking_turn(t: dict, show_thought: bool = True) -> str:
    """One turn as third-person narration for the reflection tier, without the raw [[THINK]] / [TEMPLATE] markers."""
    lines = []
    name = _history_user_name()
    if t.get("inject_cue"):
        # an injected-guidance turn: a situation or instruction from outside (a bare bracketed line), passed to the reflection tier as is
        lines.append(t["inject_cue"])
    elif t.get("open_cue"):
        # an open turn: she spoke first (prompted by the reflection tier's third guidance), with no line from him
        lines.append("(she spoke first)")
    elif _is_interrupt_user_msg(t.get("user", "")) and t.get("f_user_text"):
        # an interrupt turn: the internal wrapper is her first person ("When I was saying…"), so copying
        # it would credit the "I" to him; write it as him interrupting her instead.
        lines.append(f"{name} interrupted her: {t['f_user_text']}")
    else:
        lines.append(_render_user_line(t.get("user", ""), name))
    speech = _history_speech(t)
    if speech:
        say_verb = "She was about to say" if t.get("interrupted") else "She said"
        lines.append(f'{say_verb}: "{speech}"')
    if show_thought and t.get("deep_raw"):
        thought = _turn_deep(t)["thought"]
        if thought:
            lines.append(f"Inside her: {thought}")
    return "\n".join(lines)


def _render_thinking_note(e: dict) -> str:
    """One reflection entry, which only the reflection tier sees: the full loop — why she came to you,
    how you analysed it, what guidance you gave."""
    lines = ["[What you were thinking then (only you can see this)]"]
    req = (e.get("deep_request") or "").strip()
    if req:
        lines.append(f"She came to you: {req}")
    if e.get("analysis"):
        lines.append(f"Analysis: {e['analysis']}")
    if e.get("hint"):
        lines.append(f"The hint you gave: {e['hint']}")
    if e.get("plan"):
        lines.append(f"The plan you set: {e['plan']}")
    if e.get("speak"):
        if e.get("open_delivered") is False:
            # the open did not happen (no active client / she is speaking / opens are disabled): do not let the reflection tier think she spoke
            lines.append(f"You wanted her to say: {e['speak']} (she did not get to say it)")
        else:
            lines.append(f"You had her say: {e['speak']}")
    if len(lines) == 1:
        lines.append("(You looked at it then and gave no guidance.)")
    return "\n".join(lines)


def build_thinking_history() -> str:
    """The timeline as the reflection tier sees it: the dialogue in the third person plus the
    reflection tier's private entries, interleaved by turn."""
    turns = live.ctx.unconsolidated_turns()
    with live._think_lock:
        entries = list(live.THINKING_LOG)
    # A reflection entry hangs under its turn's id; turn_num restarts every session, so only an entry
    # with no id falls back to it (keying by number alone would mix sessions in).
    by_turn: dict = {}
    for e in entries:
        key = ("id", e["after_turn_id"]) if e.get("after_turn_id") else ("num", e.get("after_turn_num"))
        by_turn.setdefault(key, []).append(e)
    if not turns and not entries:
        return "(No conversation yet.)"
    blocks = []
    keep = max(0, int(live.HISTORY_THOUGHT_TURNS or 0))
    thought_ids = {t.get("turn_id") for t in turns[-keep:]} if keep else set()
    opening, separators, closing = _history_time_notes(turns)
    if opening:
        blocks.append(opening)
    for i, t in enumerate(turns):
        if i in separators:
            blocks.append(separators[i])
        blocks.append(_render_thinking_turn(t, show_thought=t.get("turn_id") in thought_ids))
        for e in by_turn.get(("id", t.get("turn_id")), []) + by_turn.get(("num", t.get("turn_num")), []):
            blocks.append(_render_thinking_note(e))
    if closing:
        blocks.append(closing)
    return "\n\n".join(blocks)


_HINT_PLACEHOLDERS = {"", "（无）", "(无)", "无", "none", "n/a", "-", "—", "……", "省略"}


def _clean_hint_piece(s: str) -> str:
    """The reflection tier's placeholders in hint/plan (the zh "none" forms, "-"…) become empty: non-empty text
    with no content would overwrite a real hint on the turn."""
    s = (s or "").strip()
    return "" if s.lower() in _HINT_PLACEHOLDERS else s
