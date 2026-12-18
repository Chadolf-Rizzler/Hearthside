import asyncio
import base64
import builtins
import io
import json
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside import check_voice
from hearthside.app import create_app
from hearthside.content import Content
from hearthside.expression import cut_to_heard
from hearthside.voice import Recognizer, VoiceError

from test_chat import CONSIDERED, KEY, PORT, SAME, SERVER, chunk, drain, make_chat, two_roles

TTS = {"tts": {"url": "http://tts.test", "key": KEY, "timeout": 5}}


def wav(seconds: float, rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(b"\0\0" * int(seconds * rate))
    return buf.getvalue()


def write_voice(content: Content, voice: dict, files: dict[str, bytes]) -> None:
    folder = content.content_dir / "voices" / "mine"
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    (content.content_dir / "voices" / "mine.json").write_text(json.dumps(voice))
    content.reload()


GOOD = {"name": "Mine", "reference": {"audio": "main.wav", "text": "Hello there, this is me."},
        "per_emotion": {"joy": {"audio": "joy.wav", "text": "Ha, this is great!"}}}


@pytest.fixture
def content(tmp_path):
    return Content(tmp_path / "content")


# --- voice pack -------------------------------------------------------------

def test_complete_pack_passes_the_check(content):
    write_voice(content, GOOD, {"main.wav": wav(6), "joy.wav": wav(5)})
    assert not [i for i in content.issues if "voices" in i.file]
    lines, ok = check_voice.check(content.content_dir)
    assert ok, lines
    assert any("uses the main reference" in line and "neutral" in line for line in lines)


def test_incomplete_pack_is_reported_and_still_loads(content):
    voice = {"name": "Mine", "per_emotion": {
        "joy": {"audio": "joy.wav", "text": "Ha!"}, "jealousy": {"audio": "short.wav", "text": "Hm."},
        "sadness": {"audio": "broken.wav", "text": "Oh."}, "gone": {"audio": "absent.wav", "text": "x"},
    }}
    write_voice(content, voice, {"joy.wav": wav(5, rate=8000), "short.wav": wav(1), "broken.wav": b"not audio"})
    found = {(i.field, i.message.split(":")[0].split(" ")[0]) for i in content.issues if "voices" in i.file}
    assert ("reference", "missing") in found
    assert ("per_emotion.jealousy", "unknown") in found and ("per_emotion.gone", "unknown") in found
    assert ("per_emotion.jealousy.audio", "1.0") in found  # too short
    assert ("per_emotion.joy.audio", "sample") in found
    assert ("per_emotion.sadness.audio", "not") in found
    assert ("per_emotion.gone.audio", "file") in found  # not found
    assert content.get("voices", "mine").name == "Mine"  # warnings only: the item loads
    lines, ok = check_voice.check(content.content_dir)
    assert not ok and any("broken.wav" in line or "sadness" in line for line in lines)


def test_invalid_pack_falls_back_with_named_fields(content):
    write_voice(content, {"name": "Mine", "reference": {"audio": "main.mp3", "text": ""}}, {})
    fields = {i.field for i in content.issues if i.level == "error"}
    assert {"reference.audio", "reference.text"} <= fields
    assert content.get("voices", "mine").name == "No voice"  # the category's fallback
    assert check_voice.check(content.content_dir)[1] is False


# --- synthesis ----------------------------------------------------------------

def tts_server(seen: list, reply=None):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "llm.test":
            return httpx.Response(200, content=chunk("Hi.") + b"data: [DONE]\n\n")
        seen.append(request)
        return reply(request) if reply else httpx.Response(200, content=wav(1), headers={"content-type": "audio/wav"})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def voice_app(content, tmp_path, http):
    write_voice(content, GOOD, {"main.wav": wav(6), "joy.wav": wav(5)})
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=http), base_url=SAME)
    client.put("/api/settings", json={**SERVER, **TTS, "voice": "mine"})
    return client


def test_say_uses_the_emotion_clip_and_hides_the_key(content, tmp_path):
    seen = []
    with voice_app(content, tmp_path, tts_server(seen)) as client:
        r = client.post("/api/voice/say", json={"text": "Great news!", "emotion": "joy"})
        assert r.status_code == 200 and r.content.startswith(b"RIFF")
        client.post("/api/voice/say", json={"text": "Okay.", "emotion": "worry"})
        settings = client.get("/api/settings").json()
        assert settings["tts"]["has_key"] and KEY not in json.dumps(settings)
    joy, worry = (json.loads(r.content) for r in seen)
    assert seen[0].url.path == "/v1/tts" and seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert joy["text"] == "Great news!" and joy["references"][0]["text"] == "Ha, this is great!"
    assert base64.b64decode(joy["references"][0]["audio"]) == wav(5)
    assert worry["references"][0]["text"] == "Hello there, this is me."  # no clip: the main voice
    assert joy["use_memory_cache"] == "on"


@pytest.mark.parametrize("failure, code", [
    (httpx.ConnectError("refused"), "tts_unreachable"),
    (httpx.ReadTimeout("slow"), "tts_timeout"),
    (httpx.Response(401, text=f"bad key {KEY}"), "tts_auth"),
    (httpx.Response(500, text="boom"), "tts_failed"),
    (httpx.Response(200, text="<html>not audio</html>"), "tts_failed"),
])
def test_speech_server_absent_or_broken_never_blocks_the_text(content, tmp_path, failure, code):
    def reply(_request):
        if isinstance(failure, Exception):
            raise failure
        return failure

    with voice_app(content, tmp_path, tts_server([], reply)) as client:
        r = client.post("/api/voice/say", json={"text": "Hello.", "emotion": "joy"})
        assert r.status_code == 502 and r.json() == {"code": code} and KEY not in r.text
        with client.stream("POST", "/api/chat", json={"text": "hi"}) as s:
            events = [json.loads(line) for line in s.iter_lines() if line]
        assert events[-1]["type"] == "done" and events[0] == {"type": "delta", "text": "Hi."}


def test_say_without_server_or_voice(content, tmp_path):
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=tts_server([])), base_url=SAME)
    assert client.post("/api/voice/say", json={"text": "Hi"}).json() == {"code": "tts_not_configured"}
    client.put("/api/settings", json=TTS)  # the default voice has no recording
    r = client.post("/api/voice/say", json={"text": "Hi"})
    assert r.status_code == 503 and r.json() == {"code": "no_voice"}
    assert client.get("/api/voice").json() == {"configured": True, "voice": False}


def test_missing_emotion_clip_falls_back_to_the_main_one(content, tmp_path):
    seen = []
    with voice_app(content, tmp_path, tts_server(seen)) as client:
        (content.content_dir / "voices" / "mine" / "joy.wav").unlink()
        client.post("/api/content/reload")
        assert client.post("/api/voice/say", json={"text": "Yay", "emotion": "joy"}).status_code == 200
    assert json.loads(seen[0].content)["references"][0]["text"] == "Hello there, this is me."


# --- interruption ----------------------------------------------------------------

def test_cut_to_heard_keeps_tags_and_stops_after_the_heard_text(content):
    emotions = content.get("emotions")
    raw = "[joy] First sentence. {laugh} Second  sentence! [worry] Third one."
    assert cut_to_heard(raw, "First sentence. Second sentence!", emotions) == "[joy] First sentence. {laugh} Second  sentence!"
    assert cut_to_heard(raw, "Something else", emotions) is None
    assert cut_to_heard(raw, "First sentence. Second sentence! Third one.", emotions) == raw  # all heard


def test_interruption_mid_sentence_while_streaming(content, tmp_path):
    gate = asyncio.Event()

    async def handler(request):
        async def body():
            yield chunk("[joy] One. Two")
            await gate.wait()
            yield chunk(" three.") + b"data: [DONE]\n\n"
        return httpx.Response(200, content=body())

    async def run():
        chat = make_chat(content, tmp_path, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        events = await chat.send("hello")
        while "Two" not in (await asyncio.wait_for(events.get(), 5)).get("text", ""):
            pass
        assert await chat.interrupt("One.")  # the voice had only said the first sentence
        assert (await drain(events))[-1]["type"] == "interrupted"
        return chat

    chat = asyncio.run(run())
    last = chat.history[-1]
    assert last.role == "assistant" and last.said == "[joy] One." and last.interrupted
    assert chat.prompt()[-1] == {"role": "assistant", "content": "[joy] One."}
    saved = json.loads((tmp_path / "data" / "history.json").read_text())
    # The text stays whole (the memory writer's fingerprint of it still holds); the cut is an offset.
    assert saved[-1]["content"] == "[joy] One. Two" and saved[-1]["heard"] == len("[joy] One.")


def test_interruption_after_the_reply_was_written(content, tmp_path):
    """Written in full, spoken in part: the stop endpoint cuts the stored reply to what was heard."""
    async def handler(request):
        return httpx.Response(200, content=chunk("[joy] One. Two. Three.") + b"data: [DONE]\n\n")

    app = create_app(content, PORT, tmp_path / "data", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with TestClient(app, base_url=SAME) as client:
        client.put("/api/settings", json=SERVER)
        with client.stream("POST", "/api/chat", json={"text": "count"}) as s:
            list(s.iter_lines())
        assert client.post("/api/chat/stop", json={"heard": "One. Two."}).json() == {"stopped": False}
        last = client.get("/api/history").json()[-1]
        assert last["said"] == "One. Two." and last["interrupted"]
        assert client.post("/api/chat/stop", json={"heard": "unrelated"}).status_code == 200
        assert client.post("/api/chat/stop").status_code == 200  # the old body-less call still works
        assert client.get("/api/history").json()[-1]["said"] == "One. Two."


def test_interruption_drops_the_unspoken_follow_up(content, tmp_path):
    """The considered draft is saved while the fast reply is still being spoken: cut in, and the
    model must not believe it said the draft."""
    async def run(heard):
        chat = make_chat(content, tmp_path / str(len(heard)), two_roles("[worry] Also, careful."))
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        await drain(await chat.send("hi"))
        assert [m.content for m in chat.history] == ["hi", "Hello", "[worry] Also, careful."]
        await chat.interrupt(heard)
        return chat

    chat = asyncio.run(run("Hello"))  # the fast reply was heard in full, the draft not at all
    assert [(m.said, m.heard) for m in chat.history[1:]] == [("Hello", None), ("", 0)]
    prompt = chat.prompt()
    assert [m["role"] for m in prompt] == ["system", "user", "assistant"] and prompt[-1]["content"] == "Hello"

    chat = asyncio.run(run("Hel"))  # cut inside the fast reply
    assert [(m.said, m.interrupted) for m in chat.history[1:]] == [("Hel", True), ("", True)]


# --- recognition -------------------------------------------------------------

def test_listen_without_faster_whisper(content, tmp_path, monkeypatch):
    real_import = builtins.__import__

    def no_whisper(name, *args, **kwargs):
        if name.startswith("faster_whisper"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_whisper)
    client = TestClient(create_app(content, PORT, tmp_path / "data"), base_url=SAME)
    r = client.post("/api/voice/listen", content=b"\0\0" * 16000, headers={"content-type": "application/octet-stream"})
    assert r.status_code == 503 and r.json() == {"code": "stt_missing"}


def test_listen_limits_and_errors(content, tmp_path, monkeypatch):
    calls = []

    def fake(self, pcm, language, model, device):
        calls.append((len(pcm), language, model, device))
        if len(pcm) == 2:
            raise VoiceError("stt_failed")
        return "bonjour"

    monkeypatch.setattr(Recognizer, "transcribe", fake)
    client = TestClient(create_app(content, PORT, tmp_path / "data"), base_url=SAME)
    client.put("/api/settings", json={"speech_language": "fr"})
    assert client.post("/api/voice/listen", content=b"\0\0" * 8000).json() == {"text": "bonjour"}
    assert calls == [(16000, "fr", "small", "cpu")]
    assert client.post("/api/voice/listen", content=b"\0\0").json() == {"code": "stt_failed"}
    assert client.post("/api/voice/listen", content=b"\0" * (60 * 32000 + 1)).status_code == 413
    assert client.post("/api/voice/listen", content=b"\0\0", headers={"origin": "http://evil.example"}).status_code == 403
