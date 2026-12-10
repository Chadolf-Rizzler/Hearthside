#!/usr/bin/env python3
"""Hearthside's safety net: no model and no GPU (imports, templates, parsers, deep prompt, language).
Exit code 0 when everything passes, 1 otherwise."""

from __future__ import annotations

import importlib
import json
import re
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SKIP_PARTS = {".git", "__pycache__", "vendor", "envs", ".ruff_cache", "node_modules"}

# Every parser is checked on a fabricated answer in the English marker format.
DEEP_SAMPLE = (
    '[casual_happy]"Haha, way too funny.[[SFX:Laugh]]Okay, give me a sec."'
    '[casual_shy]"I-I was not paying attention to what you said."\n'
    "[[THINK]] He is teasing me again. [[THINK_MORE]]"
)
SURFACE_SAMPLE = "status: ok\ntone: casual_happy\nmode: say\nreply: Hi there, nice weather today.[[SFX:Laugh]]\n"

REFLECTION_SAMPLE = (
    "[GUIDANCE_MODE]\nChannel: HINT, PLAN, SPEAK\n\n"
    "[GUIDANCE]\n<HINT>Let her finish first.</HINT>\n<PLAN>1. Answer, then ask about her day.</PLAN>\n"
    "<SPEAK>Hey, take your time.</SPEAK>\n\n"
    "[ANALYSIS]\nShe is tired after work.\n"
)
# A repeated opening: the surface already spoke it, so the deep must not say it again.
BLURT_LINE = "Booking every minute, huh…"
DEEP_BLURT_SAMPLE = (
    '[casual_neutral]"Booking every minute, huh… That sounds exhausting."\n[[THINK]] Mm.'
)


class CheckFailed(Exception):
    """A check failed."""


def _expect(condition, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def _repo_modules() -> list[str]:
    """Every Python module of the repository, as an importable dotted name."""
    modules = []
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT)
        if any(part in SKIP_PARTS for part in rel.parts):
            continue
        parts = list(rel.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.append(".".join(parts))
    return modules


def _inject_example_app_config() -> bool:
    """Without config/settings.json, brain.server cannot import: lend it the example "app" section.
    Nothing is written to disk; when a real settings.json exists it is used untouched."""
    from hearthside import config as app_config

    if app_config.read_section("app") is not None:
        return False
    example = json.loads((ROOT / "config" / "settings.example.json").read_text(encoding="utf-8"))
    app_section = dict(example.get("app") or {})
    original = app_config.read_section

    def read_section(name, root=None):
        if name == "app":
            return app_section
        return original(name, root)

    app_config.read_section = read_section
    return True


def _missing_dependency(error: Exception, repo_top: set[str]) -> str:
    """The third-party module an import error is missing, or "" when it is a repository module."""
    missing = None
    if isinstance(error, ModuleNotFoundError):
        missing = error.name
    if not missing:
        match = re.search(r"No module named '([^']+)'", str(error))
        missing = match.group(1) if match else None
    if missing and missing.split(".")[0] not in repo_top:
        return missing
    return ""


def _import_entrypoint(name: str) -> bool:
    """Import a `__main__` module without running it (some call main() at import time, and one of those
    starts a server that never returns): the function it imports is stubbed for the import, so the module's
    own imports are still checked and no port is ever opened."""
    path = ROOT / Path(*name.split(".")).with_suffix(".py")
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        importlib.import_module(name)
        return False
    stubs = []
    for owner_name, attribute in re.findall(r"(?m)^\s*from\s+([\w.]+)\s+import\s+(\w+)", source):
        if not re.search(rf"(?m)^{re.escape(attribute)}\(\)\s*$", source):
            continue                     # imported but not called by the entry point itself
        owner = importlib.import_module(owner_name)
        original = getattr(owner, attribute, None)
        if callable(original):
            setattr(owner, attribute, lambda *args, **kwargs: None)
            stubs.append((owner, attribute, original))
    try:
        importlib.import_module(name)
    finally:
        for owner, attribute, original in stubs:
            setattr(owner, attribute, original)
    return bool(stubs)


def check_imports() -> str:
    modules = _repo_modules()
    repo_top = {name.split(".")[0] for name in modules}
    imported, skips, failures = 0, [], []
    neutralized = []
    for name in modules:
        try:
            if name.rsplit(".", 1)[-1] == "__main__" and _import_entrypoint(name):
                neutralized.append(name)
            else:
                importlib.import_module(name)
            imported += 1
        except Exception as error:
            missing = _missing_dependency(error, repo_top)
            if missing:
                skips.append((name, missing))
            else:
                failures.append((name, f"{type(error).__name__}: {error}"))
    for name, missing in skips:
        print(f"  SKIP {name} (third-party dependency missing: {missing})")
    for name, detail in failures:
        print(f"  FAIL {name}: {detail}")
    if failures:
        raise CheckFailed(f"{len(failures)} module(s) failed to import")
    deps = sorted({missing for _, missing in skips})
    suffix = f", SKIP {len(skips)} (missing dependencies: {', '.join(deps)})" if skips else ""
    entrypoint = (f" ({', '.join(neutralized)} imported with main() stubbed)" if neutralized else "")
    return f"{imported} module(s) imported{entrypoint}{suffix}"


def check_templates() -> str:
    from contract.templates import check_template_dir

    result = check_template_dir(ROOT / "brain" / "persona_default")
    problems = {name: items for name, items in result.items() if items}
    for name, items in problems.items():
        for item in items:
            print(f"  FAIL template {name}: {item}")
    if problems:
        raise CheckFailed(f"{len(problems)} invalid template(s)")
    return f"{len(result)} valid template(s) ({', '.join(result)})"


def _canon_tags(text: str) -> str:
    """Sound-effect tags compare as one placeholder."""
    return re.sub(r"\[\[\s*SFX\s*:[^\]\n]*\]\]", "<tag>", text)


def _deep_contract(raw: str, blurt: str = None) -> dict:
    """extract_deep's answer with the effect tags canonised."""
    from contract import parsing

    d = parsing.extract_deep(raw, blurt)
    return {"segments": [{"text": _canon_tags(s["text"]), "tone": s["tone"]} for s in d["segments"]],
            "speech": _canon_tags(d["speech"]), "thought": d["thought"],
            "needs_help": d["needs_help"]}


def _deep_stream(raw: str) -> list:
    from voice.parser_deep import DeepSpeechExtractor

    stream = DeepSpeechExtractor()
    for start in range(0, len(raw), 7):
        stream.feed(raw[start:start + 7])
    stream.flush()
    return [{"text": _canon_tags(s["text"]), "tone": s["tone"]} for s in stream.segments]


def check_deep_parser() -> str:
    new = _deep_contract(DEEP_SAMPLE)
    segments = new["segments"]
    _expect(len(segments) == 2, f"expected 2 segments, got {len(segments)}")
    _expect([s["tone"] for s in segments] == ["casual_happy", "casual_shy"],
            f"unexpected tones: {[s['tone'] for s in segments]}")
    _expect("<tag>" in segments[0]["text"], "the sound tag is not kept in the segment")
    _expect("<tag>" not in new["speech"] and "Haha" in new["speech"], f"unexpected speech: {new['speech']!r}")
    _expect("I-I was not" in new["speech"], f"the second segment is missing from the speech: {new['speech']!r}")
    _expect(new["thought"] == "He is teasing me again.", f"unexpected thought: {new['thought']!r}")
    _expect(new["needs_help"] is True, "[[THINK_MORE]] is not recognized")
    _expect(_deep_stream(DEEP_SAMPLE) == segments, "the streaming parser differs from parsing.extract_deep")
    return (f"deep: {len(segments)} segments, {segments[0]['tone']} -> {segments[1]['tone']}, "
            "thought and [[THINK_MORE]] recognized, identical streaming")


def check_deep_untagged() -> str:
    new = _deep_contract('[[SAY]] "Sure, I can hear you."\n[[THINK]] Unlike some loner.')
    _expect([s["text"] for s in new["segments"]] == ["Sure, I can hear you."],
            f"untagged reply badly extracted: {new['segments']}")
    _expect(new["thought"] == "Unlike some loner.", f"unexpected thought: {new['thought']!r}")
    return "untagged deep: [[SAY]] and [[THINK]] separate speech from thought"


def check_deep_blurt() -> str:
    new = _deep_contract(DEEP_BLURT_SAMPLE, BLURT_LINE)
    _expect([s["text"] for s in new["segments"]] == ["That sounds exhausting."],
            f"blurt badly deduplicated: {new['segments']}")
    return "blurt: the surface's echo is removed"


def _surface_parts(sample: str) -> tuple:
    from voice.parser import SurfaceSpeechExtractor

    stream = SurfaceSpeechExtractor()
    parts = []
    for line in sample.splitlines(keepends=True):
        parts.extend(stream.feed(line))
    parts.extend(stream.flush())
    return stream, parts


def _sfx_names(parts) -> list:
    from voice.sfx import parse_sfx_delta

    return [parse_sfx_delta(val) for _tone, val in parts if parse_sfx_delta(val)]


def check_surface_parser() -> str:
    from contract import parsing

    parsed = parsing.parse_surface(SURFACE_SAMPLE)
    _expect(parsed.get("status") == "ok", f"unexpected status: {parsed.get('status')!r}")
    _expect(parsed.get("tone") == "casual_happy", f"unexpected tone: {parsed.get('tone')!r}")
    _expect(parsed.get("mode") == "say", f"unexpected mode: {parsed.get('mode')!r}")
    expected = "Hi there, nice weather today.<tag>"
    _expect(_canon_tags(parsed.get("reply", "")) == expected, f"unexpected reply: {parsed.get('reply')!r}")

    stream, parts = _surface_parts(SURFACE_SAMPLE)
    _expect(_canon_tags(stream.reply_text) == expected, f"unexpected streaming reply: {stream.reply_text!r}")
    _expect(stream.current_emotion_key == parsed.get("tone"),
            f"unexpected streaming tone: {stream.current_emotion_key!r}")
    _expect(_sfx_names(parts) == ["Laugh"], f"unexpected sound events: {_sfx_names(parts)}")
    return f"surface: status ok, mode say, reply and sound extracted ({expected!r})"


def check_reflection_parser() -> str:
    from brain.prompts import parse_thinking_response

    new = parse_thinking_response(REFLECTION_SAMPLE)
    _expect(new["channels"] == ["hint", "plan", "speak"], f"unexpected channels: {new['channels']}")
    _expect(new["hint"] == "Let her finish first.", f"unexpected hint: {new['hint']!r}")
    _expect(new["plan"].startswith("1. Answer"), f"unexpected plan: {new['plan']!r}")
    _expect(new["speak"] == "Hey, take your time.", f"unexpected speak: {new['speak']!r}")
    _expect(new["analysis"] == "She is tired after work.", f"unexpected analysis: {new['analysis']!r}")

    from brain.prompt_history import _render_thinking_note

    note = _render_thinking_note({"analysis": "a", "hint": "h", "plan": "p", "speak": "s"})
    _expect(all(part in note for part in ("a", "h", "p", "s")),
            f"the renamed hint/plan/speak keys are not rendered: {note!r}")
    return "reflection: hint/plan/speak channels and [ANALYSIS] recognized"


def check_sfx_markers() -> str:
    from contract import emotions
    from voice.sfx import SfxScanner

    def events(chunks):
        scanner = SfxScanner()
        out = []
        for chunk in chunks:
            out.extend(scanner.feed(chunk))
        out.extend(scanner.flush())
        return out

    new = events(["Haha, too fun", "ny.[[SFX:Can_t", "_help_laughing]]No", "[[SFX:Yawn]]",
                  "[[SFX:Na", "me]]ok[[SFX:Nope]]"])
    names = [val for kind, val in new if kind == "sfx"]
    _expect(names == ["Can_t_help_laughing", "Yawn"], f"unexpected sounds: {names}")
    _expect(emotions.canonical_sfx("Name") is None, "the [[SFX:Name]] placeholder is not rejected")
    _expect(emotions.strip_sfx("a[[SFX:Laugh]]b") == "a b", "strip_sfx does not remove the tag")
    return "sfx: [[SFX:X]] read, placeholders and unknown names rejected"


def check_language_label() -> str:
    from contract import parsing

    for raw in ("(English) Hello.", "(English) Hello.", "(Japanese)Hello."):
        _expect(parsing.sanitize_speech(raw) == "Hello.", f"language label not removed: {raw!r}")
    _expect(parsing.sanitize_speech("Hi [[THINK]] there") == "Hi there",
            "a non-sound marker leaks into the speech")
    _expect(parsing.sanitize_speech("Hi [[SFX:Laugh]] there") == "Hi [[SFX:Laugh]] there",
            "the sound tag must stay in the speech")
    return "language: (English)/(English) and leaked markers handled, sound tag kept"


def check_deep_prompt() -> str:
    from contract import templates
    import brain.state as live

    live._pending_think = None
    live.THINKING_LOG[:] = []
    live.USER_NAME = "Smoke User"
    live.CITY = "Ville-test"
    live.CONVERSATION_HISTORY[:] = [
        {"turn_id": "smoke-1", "user": "Salut, tu es là ?", "surface_reply": "Oui, je suis là.",
         "deep_raw": '[casual_happy]"Oui, je suis là."\n[[THINK]] Il est enfin arrivé.'},
        {"turn_id": "smoke-2", "user": "Tu as passé une bonne journée ?",
         "surface_reply": "", "deep_raw": ""},
    ]

    from brain.prompts import build_messages

    parts = build_messages("Smoke User: Tu as passé une bonne journée ?", reply_lang="en")
    system = parts.get("system") or ""
    _expect(system, "the deep prompt is empty")
    leftovers = templates.leftover_placeholders(system)
    unresolved = sorted(set(re.findall(r"\{[a-z_]+\}", system)))
    _expect(not leftovers and not unresolved,
            f"unresolved placeholders: {leftovers or unresolved}")
    _expect("Reply with what you want to say" in system, "the deep instruction is missing")
    _expect("[Language]" in system, "the language line is missing")
    _expect("Tu as passé une bonne journée" in system, "the fabricated history does not appear")
    _expect(live.DEEP_TEMPLATE_SAY_MARKER == "[[SAY]]\n[[THINK]]",
            f"{{say_marker}} unexpected: {live.DEEP_TEMPLATE_SAY_MARKER!r}")
    _expect(live.DEEP_TEMPLATE_SAY_MARKER_BLURT == "[[SAY_CONTINUE]]\n[[THINK]]",
            f"{{say_marker}} blurt unexpected: {live.DEEP_TEMPLATE_SAY_MARKER_BLURT!r}")
    return f"deep prompt: {len(system)} characters, 0 unresolved placeholder, history and markers included"


def check_user_language_prompt() -> str:
    """config/settings.json → app "Language you speak": fr and en force the language line and {detected_lang}."""
    from contract import emotions, templates
    import brain.state as live
    from brain.prompts import build_messages, build_surface_messages

    original = getattr(live.ctx, "user_language", "en")
    # setting, his line, what language_line must say, what {detected_lang} must say
    cases = (("fr", "Tu es là ?", "He speaks French", "FRENCH"),
             ("en", "Are you there?", "He speaks English", "ENGLISH"))
    lines = []
    try:
        for setting, text, expected, surface_name in cases:
            live.ctx.user_language = setting
            lang, reason = emotions.reply_lang(forced=setting)
            system = build_messages(f"Smoke User: {text}", reply_lang=lang,
                                    reply_lang_reason=reason).get("system") or ""
            _expect(not templates.leftover_placeholders(system), f"{setting}: unresolved placeholder")
            language_lines = [line.strip() for line in system.splitlines() if line.startswith("[Language]")]
            _expect(language_lines, f"{setting}: the language line is missing")
            line = language_lines[-1]
            _expect(expected in line, f"{setting}: unexpected language line {line!r}")
            name = emotions.LANG_NAMES[setting]
            _expect(f"in {name}" in line, f"{setting}: the spoken language is not enforced {line!r}")
            _expect(reason == "setting", f"{setting}: unexpected reason {reason!r}")
            surface = build_surface_messages(f"Smoke User: {text}").get("system") or ""
            _expect(f"language is {surface_name}" in surface,
                    f"{setting}: {{detected_lang}} should be {surface_name}")
            lines.append(f"{setting} -> {line}")
    finally:
        live.ctx.user_language = original
    return " | ".join(lines)


def _run(name: str, check) -> bool:
    try:
        detail = check()
    except CheckFailed as error:
        print(f"[FAIL] {name}: {error}")
        return False
    except Exception:  # a smoke test reports every unexpected failure the same way
        print(f"[FAIL] {name}: unexpected error")
        traceback.print_exc(limit=4)
        return False
    print(f"[OK]   {name}: {detail}")
    return True


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError, ValueError):
        pass
    print("Hearthside smoke test (no model, no GPU)")
    if _inject_example_app_config():
        print('  note: config/settings.json is absent, the "app" section of settings.example.json '
              "was injected in memory")
    checks = (
        ("imports", check_imports),
        ("templates", check_templates),
        ("deep parser", check_deep_parser),
        ("untagged deep", check_deep_untagged),
        ("blurt", check_deep_blurt),
        ("surface parser", check_surface_parser),
        ("reflection parser", check_reflection_parser),
        ("sfx", check_sfx_markers),
        ("language label", check_language_label),
        ("deep prompt", check_deep_prompt),
        ("user language", check_user_language_prompt),
    )
    passed = failed = 0
    for name, check in checks:
        if _run(name, check):
            passed += 1
        else:
            failed += 1
    print(f"\nResult: {passed} OK, {failed} FAIL, {len(checks)} checks")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
