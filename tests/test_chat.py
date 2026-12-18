import asyncio
import json
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.chat import TERMINAL, Chat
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
    return Chat(content, store, http, tmp_path / "data")


async def drain(events: asyncio.Queue) -> list[dict]:
    out = []
    while not out or out[-1]["type"] not in TERMINAL:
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
        assert [e["type"] for e in events[-2:]] == ["replied", "done"]
        assert events[-2]["timing"]["first_token"] is not None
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


CONSIDERED = {"url": "http://considered.test/v1", "model": "big"}


def two_roles(considered_reply: str, gate: asyncio.Event | None = None, seen: list | None = None):
    """Fast role streams "Hello"; the considered role answers `considered_reply` (after the gate, if any)."""
    fast = fake_server()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "considered.test":
            if seen is not None:
                seen.append(json.loads(request.content))
            if gate:
                await gate.wait()
            return httpx.Response(200, content=chunk(considered_reply) + b"data: [DONE]\n\n")
        return await fast._transport.handle_async_request(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_considered_reply_follows_the_fast_one(content, tmp_path):
    seen = []

    async def run():
        chat = make_chat(content, tmp_path, two_roles("Also, take care.", seen=seen))
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        return chat, await drain(await chat.send("hi"))

    chat, events = asyncio.run(run())
    assert [e["type"] for e in events if e["type"] != "delta"] == ["replied", "considered", "done"]
    assert [m.content for m in chat.history] == ["hi", "Hello", "Also, take care."]
    # The considered role saw the fast reply, and the two replies are one assistant turn next time.
    assert seen[0]["messages"][-2] == {"role": "assistant", "content": "Hello"}
    assert seen[0]["messages"][-1]["role"] == "user" and "[PASS]" in seen[0]["messages"][-1]["content"]
    assert chat.prompt()[-1]["content"] == "Hello\n\nAlso, take care."
    assert [(t["role"], t["status"]) for t in chat.timings] == [("fast", "done"), ("considered", "done")]


def test_considered_pass_adds_nothing(content, tmp_path):
    async def run():
        chat = make_chat(content, tmp_path, two_roles("[PASS]"))
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        return chat, await drain(await chat.send("hi"))

    chat, events = asyncio.run(run())
    assert "considered" not in [e["type"] for e in events]
    assert len(chat.history) == 2 and chat.timings[-1]["status"] == "passed"


def test_newer_message_abandons_the_considered_draft(content, tmp_path):
    async def run():
        gate = asyncio.Event()
        chat = make_chat(content, tmp_path, two_roles("Late thought", gate=gate))
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        first = await chat.send("one")
        while (await first.get())["type"] != "replied":
            pass
        await asyncio.sleep(0.01)  # the considered request is now waiting on the gate
        second = await chat.send("two")
        assert (await drain(first))[-1]["type"] == "interrupted"
        gate.set()
        await drain(second)
        return chat

    chat = asyncio.run(run())
    assert "Late thought" not in [m.content for m in chat.history[:3]]
    assert [m.content for m in chat.history[:3]] == ["one", "Hello", "two"]
    assert ("considered", "abandoned") in [(t["role"], t["status"]) for t in chat.timings]


def test_consecutive_user_messages_are_merged_for_the_model(content, tmp_path):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))

    async def run():
        chat = make_chat(content, tmp_path, http)
        await drain(await chat.send("first"))  # fails: no reply recorded
        return chat

    chat = asyncio.run(run())
    chat._add("user", "second")
    chat._recalled = ""  # the turn's engine notes (time, reminders) are not under test here
    assert chat.prompt()[1:] == [{"role": "user", "content": "first\n\nsecond"}]


def test_user_name_reaches_the_prompt(content, tmp_path):
    chat = make_chat(content, tmp_path, fake_server())
    chat.settings.update({"user_name": "Alex"})
    assert "Alex" in chat.prompt()[0]["content"]


def test_clear_during_a_reply_leaves_an_empty_history(content, tmp_path):
    async def run():
        chat = make_chat(content, tmp_path, fake_server(gate=asyncio.Event()))
        events = await chat.send("hi")
        await events.get()
        await chat.clear()
        return chat

    chat = asyncio.run(run())
    assert chat.history == [] and json.loads(chat.path.read_text()) == []


def test_timings_survive_a_restart(content, tmp_path):
    async def run(chat):
        await drain(await chat.send("hi"))

    asyncio.run(run(make_chat(content, tmp_path, fake_server())))
    again = make_chat(content, tmp_path, fake_server())
    assert [t["status"] for t in again.timings] == ["done"]


def test_model_change_is_refused_while_busy_unless_forced(content, tmp_path, monkeypatch):
    app = create_app(content, PORT, tmp_path / "data", http=fake_server())
    client = TestClient(app, base_url=SAME)
    client.put("/api/settings", json=SERVER)
    stopped = []

    async def fake_stop():
        stopped.append(True)
        return True

    monkeypatch.setattr(Chat, "busy", property(lambda self: True))
    monkeypatch.setattr(app.state.chat, "stop", fake_stop)
    change = {"roles": {"fast": {"model": "m2"}}}
    assert client.put("/api/settings", json=change).status_code == 409
    assert client.put("/api/settings", json={"user_name": "Alex"}).status_code == 200  # not a model change
    assert not stopped
    r = client.put("/api/settings?force=1", json=change)
    assert r.status_code == 200 and r.json()["roles"]["fast"]["model"] == "m2" and stopped


def test_saved_key_can_be_removed(content, tmp_path):
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=fake_server()), base_url=SAME)
    client.put("/api/settings", json=SERVER)
    r = client.put("/api/settings", json={"roles": {"fast": {"key": ""}}})
    assert r.json()["roles"]["fast"]["has_key"] is False


def test_clear_history_endpoint(content, tmp_path):
    app = create_app(content, PORT, tmp_path / "data", http=fake_server())
    with TestClient(app, base_url=SAME) as client:
        client.put("/api/settings", json=SERVER)
        client.post("/api/chat", json={"text": "hi"})
        assert len(client.get("/api/history").json()) == 2
        assert client.delete("/api/history").status_code == 200
        assert client.get("/api/history").json() == []


def test_first_launch_shows_the_welcome_screen(content, tmp_path):
    client = TestClient(create_app(content, PORT, tmp_path / "data", http=fake_server()), base_url=SAME)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/welcome"
    assert client.get("/api/settings").json()["first_launch"] is True
    client.put("/api/settings", json={})  # "skip" saves the defaults once
    assert client.get("/", follow_redirects=False).status_code == 200


def test_no_considered_stage_after_an_empty_fast_reply(content, tmp_path):
    seen = []
    empty = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: (seen.append(r.url.host), httpx.Response(200, content=b"data: [DONE]\n\n"))[1]))

    async def run():
        chat = make_chat(content, tmp_path, empty)
        chat.settings.update({"roles": {"considered": CONSIDERED}})
        return await drain(await chat.send("hi"))

    assert asyncio.run(run())[-1]["type"] == "done" and seen == ["llm.test"]


def test_context_window_never_starts_with_an_assistant_message(content, tmp_path, monkeypatch):
    monkeypatch.setattr("hearthside.chat.CONTEXT_MESSAGES", 2)
    chat = make_chat(content, tmp_path, fake_server())
    for role, text in [("user", "a"), ("assistant", "b"), ("assistant", "c"), ("user", "d")]:
        chat._add(role, text)
    assert [m["role"] for m in chat.prompt()[1:]] == ["user"]
