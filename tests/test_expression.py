import asyncio
import json
import subprocess
import sys

import httpx
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.check_languages import check
from hearthside.content import DEFAULTS_DIR, Content, EmotionSet
from hearthside.expression import ReplyParser, closest_emotion, spoken, vocabulary

from test_chat import CONSIDERED, PORT, SAME, SERVER, chunk, drain, make_chat, two_roles

EMOTIONS = EmotionSet.model_validate({
    "emotions": [{"id": "neutral"}, {"id": "joy"}, {"id": "sadness"}],
    "registers": {"calm": ["neutral"], "low": ["sadness"]},
    "sounds": {"laugh": "", "sigh": ""},
})


def parse(*chunks, languages=("en", "fr")):
    p = ReplyParser(EMOTIONS, list(languages))
    events = [e for c in chunks for e in p.feed(c)] + p.feed("", final=True)
    return p, events


def test_unknown_emotion_maps_to_the_closest_never_refused():
    assert closest_emotion("JOY", EMOTIONS) == "joy"
    assert closest_emotion(" joyful ", EMOTIONS) == "joy"
    assert closest_emotion("sadnes", EMOTIONS) == "sadness"
    assert closest_emotion("low", EMOTIONS) == "sadness"  # a register name: its first emotion
    assert closest_emotion("xylophone", EMOTIONS) == "neutral"  # nothing close: the set's default


def test_reply_separates_said_thought_emotion_and_sounds():
    p, events = parse("[joy] Hi there! {laugh} <thought>she seems tired</thought>[emotion: sadnes] Rest well.")
    assert p.text == "Hi there!   Rest well."
    assert p.thoughts == ["she seems tired"]
    assert p.emotion == "sadness"
    assert [e for e in events if e["type"] != "delta"] == [
        {"type": "emotion", "emotion": "joy"}, {"type": "sound", "sound": "laugh"},
        {"type": "emotion", "emotion": "sadness"},
    ]


def test_parser_tolerates_model_deviations():
    p, _ = parse("No tags at all.")
    assert (p.text, p.emotion) == ("No tags at all.", "neutral")
    p, _ = parse("<think>reasoning model output</think>Hello")  # reasoning servers put this in content
    assert p.text == "Hello" and p.thoughts == ["reasoning model output"]
    p, _ = parse("Said. <thought>never closed [joy]")
    assert p.text == "Said." and p.emotion == "neutral"
    p, events = parse("See [the docs](http://x) {unknown_noise_xyz} a < b")  # links stay, unknown sounds go
    assert p.text == "See [the docs](http://x)  a < b"
    assert all(e["type"] == "delta" for e in events)


def test_tags_split_across_chunks_never_reach_the_page():
    p, events = parse("Hel", "lo [jo", "y] wor", "ld <tho", "ught>secret</th", "ought> end")
    said = "".join(e["text"] for e in events if e["type"] == "delta")
    assert said == "Hello  world  end" and "[" not in said and "secret" not in said
    assert p.emotion == "joy"


def test_language_tag_only_accepts_known_languages():
    p, events = parse("[lang:EN] Sure. [lang:klingon]")
    assert p.language == "en" and {"type": "language", "language": "en"} in events
    assert p.text == "Sure."


def test_new_emotion_works_without_code(tmp_path):
    """Adding an emotion to the JSON is enough: it is in the prompt and the parser uses it."""
    content = Content(tmp_path / "content")
    path = content.content_dir / "emotions" / "default.json"
    data = json.loads(path.read_text())
    data["emotions"].append({"id": "melancholy", "description": "quiet sadness"})
    path.write_text(json.dumps(data))
    content.reload()
    assert content.issues == []
    emotions = content.get("emotions")
    doc = vocabulary(emotions, {"en": "English"}, "en")
    assert "melancholy (quiet sadness)" in doc
    p = ReplyParser(emotions, ["en"])
    p.feed("[Melancholy] Oh well.", final=True)
    assert p.emotion == "melancholy"


def test_emotion_ids_must_be_usable_as_tags(tmp_path):
    content = Content(tmp_path / "content")
    (content.content_dir / "emotions" / "bad.json").write_text(json.dumps({"emotions": [{"id": "Big Joy"}]}))
    content.reload()
    assert [i.field for i in content.issues if i.file.endswith("bad.json")] == ["emotions.0.id"]


def test_prompt_documents_the_format_from_content(tmp_path):
    content = Content(tmp_path / "content")
    chat = make_chat(content, tmp_path, None)
    system = chat.prompt()[0]["content"]
    assert "[lang:<code>]" in system and "fr (Français)" in system and "{laugh}" in system
    assert "calm: neutral (calm, attentive)" in system


def fake(*parts):
    async def handler(request):
        return httpx.Response(200, content=b"".join(chunk(p) for p in parts) + b"data: [DONE]\n\n")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_speak_english_switches_and_keeps_the_language(tmp_path):
    content = Content(tmp_path / "content")

    async def run():
        chat = make_chat(content, tmp_path, fake("[lang:", "fr] [joy] D'accord, je parle français."))
        return chat, await drain(await chat.send("parle-moi en français"))

    chat, events = asyncio.run(run())
    assert chat.settings.value.speech_language == "fr"
    assert "Parle un français naturel" in chat.prompt()[0]["content"]  # the next turns use French
    assert [e["type"] for e in events if e["type"] != "delta"] == ["language", "emotion", "replied", "done"]
    assert events[-2]["emotion"] == "joy"
    # History keeps the raw reply for the model, and the said text for display.
    assert chat.history[-1].content.startswith("[lang:fr]")
    assert spoken(chat.history[-1].content, content.get("emotions")) == "D'accord, je parle français."


def test_considered_pass_after_a_tag_is_a_pass(tmp_path):
    content = Content(tmp_path / "content")

    async def run():
        chat = make_chat(content, tmp_path, two_roles("[neutral] [PASS]"))
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        return chat, await drain(await chat.send("hi"))

    chat, events = asyncio.run(run())
    assert "considered" not in [e["type"] for e in events] and chat.timings[-1]["status"] == "passed"


def test_completeness_script(tmp_path):
    lines, ok = check(DEFAULTS_DIR)
    assert ok and lines == ["en: complete", "fr: complete"]
    langs = tmp_path / "languages"
    langs.mkdir()
    (langs / "de.json").write_text(json.dumps(
        {"name": "Deutsch", "ui": {"nav.home": "Start", "nav.hom": "typo"}, "speech": {"instructions": "x"}}))
    lines, ok = check(tmp_path)
    assert not ok
    assert any(line.startswith("  missing ui:") and "settings.title" in line for line in lines)
    assert "  extra ui: nav.hom" in lines
    run = subprocess.run([sys.executable, "-m", "hearthside.check_languages", str(tmp_path)], capture_output=True)
    assert run.returncode == 1


def test_history_and_format_routes(tmp_path):
    content = Content(tmp_path / "content")
    app = create_app(content, PORT, tmp_path / "data", http=fake("[joy] Hi! {laugh}"))
    with TestClient(app, base_url=SAME) as client:
        client.put("/api/settings", json=SERVER)
        with client.stream("POST", "/api/chat", json={"text": "hi"}) as r:
            list(r.iter_lines())
        assert [m["said"] for m in client.get("/api/history").json()] == ["hi", "Hi!"]
        assert client.get("/api/format").text.startswith("How to write your replies")


def test_reasoning_blocks_are_never_sent_back_to_the_model(tmp_path):
    content = Content(tmp_path / "content")
    chat = make_chat(content, tmp_path, None)
    chat._add("user", "hi")
    chat._add("assistant", "<think>long reasoning</think>[joy] Hello <thought>mine</thought>")
    chat._add("user", "again")
    chat._add("assistant", "Sure. <think>cut off mid-reasoning")
    sent = [m["content"] for m in chat.prompt()[1:]]
    assert sent == ["hi", "[joy] Hello <thought>mine</thought>", "again", "Sure. "]
