import asyncio
import json
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.chat import Chat
from hearthside.content import DEFAULTS_DIR, Content, parse_markdown
from hearthside.settings import SettingsStore

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"
KEY = "sk-secret-123"
SERVER = {"roles": {"fast": {"url": "http://llm.test/v1", "key": KEY, "model": "m1"}}}


def chunk(text: str) -> bytes:
    return f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n".encode()


def fake_server(seen: list | None = None, gate: asyncio.Event | None = None, delay: float = 0):
    """OpenAI-compatible fake. With a gate, streams "Hel" then waits for it before "lo"."""

    async def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m2"}, {"id": "m1"}]})
        await asyncio.sleep(delay)

        async def body():
            yield b": keep-alive comment\n\n" + chunk("Hel")
            if gate:
                await gate.wait()
            yield chunk("lo") + b"data: [DONE]\n\n"

        return httpx.Response(200, content=body())

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def content(tmp_path):
    return Content(tmp_path / "content")


def make_chat(content, tmp_path, http, **role):
    store = SettingsStore(tmp_path / "data" / "settings.json")
    store.update({"roles": {"fast": {**SERVER["roles"]["fast"], **role}}})
    return Chat(content, store, http, tmp_path / "data" / "history.json")


async def drain(events: asyncio.Queue) -> list[dict]:
    out = []
    while not out or out[-1]["type"] == "delta":
        out.append(await asyncio.wait_for(events.get(), 5))
    return out


def test_streaming_endpoint_persists_history_and_timings(content, tmp_path):
    seen = []
    app = create_app(content, PORT, tmp_path / "data", http=fake_server(seen))
    with TestClient(app, base_url=SAME) as client:
        client.put("/api/settings", json=SERVER)
        with client.stream("POST", "/api/chat", json={"text": "  hi  "}) as r:
            events = [json.loads(line) for line in r.iter_lines() if line]
        assert [e["text"] for e in events if e["type"] == "delta"] == ["Hel", "lo"]
        assert events[-1]["type"] == "done" and events[-1]["timing"]["first_token"] is not None
        assert seen[0].headers["authorization"] == f"Bearer {KEY}"
        assert [(m["role"], m["content"]) for m in client.get("/api/history").json()] == [("user", "hi"), ("assistant", "Hello")]
        [timing] = client.get("/api/timings").json()
        assert timing["status"] == "done" and timing["model"] == "m1"

    saved = json.loads((tmp_path / "data" / "history.json").read_text())
    assert saved[1]["content"] == "Hello"
    # Restart: history comes back from disk.
    again = TestClient(create_app(content, PORT, tmp_path / "data", http=fake_server()), base_url=SAME)
    assert len(again.get("/api/history").json()) == 2


def test_stop_interrupts_and_keeps_what_was_said(content, tmp_path):
    async def run():
        chat = make_chat(content, tmp_path, fake_server(gate=asyncio.Event()))
        events = await chat.send("tell me a story")
        assert (await events.get())["text"] == "Hel"
        assert await chat.stop()
        assert (await drain(events))[-1]["type"] == "interrupted"
        return chat

    chat = asyncio.run(run())
    assert chat.history[-1].content == "Hel" and chat.history[-1].interrupted
    assert chat.timings[-1]["status"] == "interrupted"


def test_newest_message_preempts_the_reply_in_progress(content, tmp_path):
    async def run():
        gate = asyncio.Event()
        chat = make_chat(content, tmp_path, fake_server(gate=gate))
        first = await chat.send("one")
        await first.get()
        second = await chat.send("two")
        assert (await drain(first))[-1]["type"] == "interrupted"
        gate.set()
        assert (await drain(second))[-1]["type"] == "done"
        return chat

    chat = asyncio.run(run())
    assert [(m.role, m.content, m.interrupted) for m in chat.history] == [
        ("user", "one", False), ("assistant", "Hel", True), ("user", "two", False), ("assistant", "Hello", False),
    ]
    assert chat.prompt()[-1] == {"role": "assistant", "content": "Hello"}


def test_unreachable_server_is_an_error_event(content, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    async def run():
        async with httpx.AsyncClient() as http:
            chat = make_chat(content, tmp_path, http, url=f"http://127.0.0.1:{closed_port}/v1")
            return await drain(await chat.send("hi"))

    [end] = asyncio.run(run())
    assert end["type"] == "error" and end["code"] == "unreachable"
    assert KEY not in json.dumps(end)


def test_slow_server_times_out(content, tmp_path):
    async def run():
        chat = make_chat(content, tmp_path, fake_server(delay=5), timeout=0.2)
        return await drain(await chat.send("hi"))

    [end] = asyncio.run(run())
    assert end["type"] == "error" and end["code"] == "timeout" and end["timing"]["total"] < 2


def test_http_error_does_not_echo_the_body(content, tmp_path):
    http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}})))

    async def run():
        chat = make_chat(content, tmp_path, http)
        return await drain(await chat.send("hi")), chat

    [end], chat = asyncio.run(run())
    assert end["code"] == "auth" and KEY not in json.dumps(end)
    # A failed turn leaves the chat usable: the user message is kept, no task is left running.
    assert chat.history[-1].role == "user" and not asyncio.run(chat.stop())


def test_not_configured(content, tmp_path):
    async def run():
        chat = make_chat(content, tmp_path, fake_server(), url="")
        return await drain(await chat.send("hi"))

    assert asyncio.run(run())[0]["code"] == "not_configured"


def test_invalid_personality_falls_back_to_default(content, tmp_path):
    (content.content_dir / "personalities" / "luna.md").write_text("---\nname: Luna\n")  # no closing ---
    content.reload()
    chat = make_chat(content, tmp_path, fake_server())
    chat.settings.update({"personality": "luna"})
    default_text = parse_markdown((DEFAULTS_DIR / "personalities" / "default.md").read_text())["text"]
    assert chat.prompt()[0]["content"].startswith(default_text)
    assert any(i.file.endswith("luna.md") for i in content.issues)


def test_settings_never_return_the_key(content, tmp_path):
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=fake_server()), base_url=SAME)
    assert KEY not in client.put("/api/settings", json=SERVER).text
    # Saving without a key keeps the saved one.
    r = client.put("/api/settings", json={"roles": {"fast": {"model": "m2"}}})
    assert r.json()["roles"]["fast"] == {"url": "http://llm.test/v1", "model": "m2", "timeout": 120.0, "has_key": True}
    assert KEY not in client.get("/api/settings").text
    bad = client.put("/api/settings", json={"roles": {"fast": {"url": "ftp://x", "key": KEY}}})
    assert bad.status_code == 422 and KEY not in bad.text
    assert "default" in client.get("/api/settings").json()["personalities"]


def test_model_detection_sends_the_saved_key_only_to_the_saved_address(content, tmp_path):
    seen = []
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=fake_server(seen)), base_url=SAME)
    client.put("/api/settings", json=SERVER)
    assert client.post("/api/models", json={}).json() == {"models": ["m1", "m2"]}
    assert seen[-1].headers["authorization"] == f"Bearer {KEY}"
    client.post("/api/models", json={"url": "http://other.test/v1"})
    assert "authorization" not in seen[-1].headers


def test_corrupt_data_files_are_quarantined(content, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "history.json").write_text("[{broken")
    (data / "settings.json").write_text('{"personality": 3}')
    client = TestClient(create_app(content, PORT, data, http=fake_server()), base_url=SAME)
    assert client.get("/api/history").json() == []
    assert client.get("/api/settings").json()["personality"] == "default"
    assert len(list(data.glob("*.corrupt-*"))) == 2
