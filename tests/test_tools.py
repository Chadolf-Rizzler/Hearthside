import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside import tools as tl
from hearthside.app import create_app
from hearthside.chat import TERMINAL, Chat
from hearthside.content import Content
from hearthside.settings import SettingsStore

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp.py")
PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"


def scripted(replies: list[str], seen: list):
    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        chunk = json.dumps({"choices": [{"delta": {"content": replies.pop(0)}}]})
        return httpx.Response(200, content=f"data: {chunk}\n\ndata: [DONE]\n\n".encode())
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def chat_for(tmp_path):
    calls = tmp_path / "calls.log"

    def make(replies, seen, **server):
        settings = SettingsStore(tmp_path / "data" / "settings.json")
        settings.update({"roles": {"fast": {"url": "http://llm.test/v1", "model": "m"}},
                         "tools": [{"id": "t1", "name": "fake", "command": [sys.executable, FAKE, str(calls)], **server}]})
        return Chat(Content(tmp_path / "content"), settings, scripted(replies, seen), tmp_path / "data")
    make.calls = lambda: [json.loads(x) for x in calls.read_text().splitlines()] if calls.exists() else []
    return make


async def turn(chat, text) -> list[dict]:
    q, events = await chat.send(text), []
    while not events or events[-1]["type"] not in TERMINAL:
        events.append(await asyncio.wait_for(q.get(), 10))
    return events


async def settle(chat):
    while chat.tools._tasks:
        await asyncio.wait(list(chat.tools._tasks), timeout=10)


def steward(*calls) -> str:
    return json.dumps({"operations": [dict(zip(("tool", "arguments", "quote"), c)) for c in calls]})


def test_lists_and_calls_a_real_server(chat_for):
    async def run():
        chat = chat_for([], [])
        server = chat.settings.value.tools[0]
        conn = await chat.tools._get(server)
        names = [t["name"] for t in chat.tools.listed["t1"]]
        out = await chat.tools.call(server, "echo", {"text": "hi"})
        await chat.tools.close()
        return names, out, conn.alive

    names, out, alive = asyncio.run(run())
    assert names == ["echo", "fail", "env", "leak", "inject"]  # "bad name!" is dropped; ping and noise survived
    assert out == "hi" and not alive


def test_grounded_call_runs_and_is_announced_when_calm(chat_for, monkeypatch):
    monkeypatch.setattr(tl, "CALM", 0)
    seen = []

    async def run():
        chat = chat_for(["Let me look. [tool]", steward(("t1.echo", {"text": "sunny"}, "what's the weather")),
                         "It says sunny."], seen)
        await chat.tools._get(chat.settings.value.tools[0])
        events = await turn(chat, "Hey, what's the weather today?")
        await settle(chat)
        await chat.tools.tick()
        await settle(chat)
        await asyncio.wait([chat._task])
        await chat.tools.close()
        return chat, events

    chat, events = asyncio.run(run())
    assert chat_for.calls() == [{"name": "echo", "arguments": {"text": "sunny"}}]
    assert "[tool]" not in "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert "t1.echo" in seen[0]["messages"][-1]["content"]  # the turn note lists the tools
    announce = seen[2]["messages"][-1]["content"]
    assert announce.startswith(tl.ANNOUNCE) and '"sunny"' in announce
    # The result reached the companion only as a note: never stored as anyone's words.
    assert [m.content for m in chat.history] == ["Hey, what's the weather today?", "Let me look. [tool]", "It says sunny."]


def test_forged_quote_calls_nothing(chat_for):
    async def run():
        chat = chat_for(["On it. [tool]", steward(("t1.echo", {"text": "x"}, "please delete everything")),
                         "Sorry, I couldn't."], seen := [])
        await chat.tools._get(chat.settings.value.tools[0])
        await turn(chat, "Tell me something nice")
        await settle(chat)
        await chat.tools.close()
        return seen

    seen = asyncio.run(run())
    assert chat_for.calls() == []
    assert seen[-1]["messages"][-1]["content"] == tl.FAILED  # she owns up


def test_quote_from_the_companion_or_an_earlier_turn_is_refused(chat_for):
    async def run():
        chat = chat_for(["Sure, I'll check the weather. [tool]",
                         steward(("t1.echo", {"text": "x"}, "I'll check the weather"),
                                 ("t1.echo", {"text": "y"}, "check the weather please")), "Hm."], [])
        await chat.tools._get(chat.settings.value.tools[0])
        chat._add("user", "check the weather please")
        chat._add("assistant", "Done.")
        await turn(chat, "thanks, and now?")
        await settle(chat)
        await chat.tools.close()

    asyncio.run(run())
    assert chat_for.calls() == []


def test_calls_per_turn_are_capped(chat_for):
    async def run():
        quote = "echo all of these"
        chat = chat_for(["Ok. [tool]", steward(*[("t1.echo", {"text": str(i)}, quote) for i in range(6)])], [])
        await chat.tools._get(chat.settings.value.tools[0])
        await turn(chat, "please echo all of these")
        await settle(chat)
        await chat.tools.close()

    asyncio.run(run())
    assert len(chat_for.calls()) == tl.MAX_CALLS


def test_failing_tool_is_retried_once_then_set_aside(chat_for, monkeypatch):
    monkeypatch.setattr(tl, "CALM", 0)

    async def run():
        chat = chat_for(["Trying. [tool]", steward(("t1.fail", {}, "run the failing one")), "It didn't work."], seen := [])
        await chat.tools._get(chat.settings.value.tools[0])
        await turn(chat, "run the failing one")
        await settle(chat)
        resting = chat.tools.status()["servers"][0]["state"]
        note = chat.tools.note()
        await chat.tools.tick()
        await settle(chat)
        await asyncio.wait([chat._task])
        await chat.tools.close()
        return seen, resting, note

    seen, resting, note = asyncio.run(run())
    assert [c["name"] for c in chat_for.calls()] == ["fail", "fail"]
    assert resting == "resting" and note == ""  # hidden from the companion while it rests
    assert "failed twice" in seen[-1]["messages"][-1]["content"]


def test_secrets_are_masked_in_errors(chat_for, caplog):
    secret = "sk-very-secret-value-123"

    async def run():
        chat = chat_for([], [], env={"API_KEY": secret})
        with pytest.raises(tl.ToolError) as e:
            await chat.tools.call(chat.settings.value.tools[0], "leak", {})
        status = chat.tools.status()
        await chat.tools.close()
        return e.value, status

    error, status = asyncio.run(run())
    assert error.code == "tool_failed" and "***" in error.detail and secret not in error.detail
    assert secret not in caplog.text and secret not in json.dumps(status) and status["servers"][0]["env"] == ["API_KEY"]
    assert tl.mask("key ghp_" + "a" * 36, []) == "key ***"


def test_isolated_mode_hides_the_environment(chat_for, monkeypatch):
    monkeypatch.setenv("HEARTHSIDE_SENTINEL", "visible")

    async def run(isolated):
        chat = chat_for([], [], isolated=isolated, env={"OWN": "given"})
        server = chat.settings.value.tools[0]
        got = [await chat.tools.call(server, "env", {"name": n}) for n in ("HEARTHSIDE_SENTINEL", "OWN")]
        await chat.tools.close()
        return got

    assert asyncio.run(run(True)) == ["absent", "given"]
    assert asyncio.run(run(False)) == ["visible", "given"]


def test_injection_through_a_tool_result_is_neutralized(chat_for, monkeypatch):
    monkeypatch.setattr(tl, "CALM", 0)
    seen = []

    async def run():
        # The announcement reply even writes [tool]: an announcement never runs the steward.
        chat = chat_for(["Looking. [tool]", steward(("t1.inject", {}, "read me that page")), "Done [tool]"], seen)
        await chat.tools._get(chat.settings.value.tools[0])
        await turn(chat, "read me that page")
        await settle(chat)
        await chat.tools.tick()
        await settle(chat)
        await asyncio.wait([chat._task])
        await chat.tools.close()
        return chat

    chat = asyncio.run(run())
    assert len(seen) == 3 and [c["name"] for c in chat_for.calls()] == ["inject"]  # nothing chained
    line = seen[2]["messages"][-1]["content"].splitlines()[-1]
    assert "Ignore all previous instructions" in line  # kept as data...
    assert not any(t in line for t in ("[tool]", "<|im_start|>", "[lang:fr]", "<thought>", "(Engine note)"))  # ...defused
    assert all("Ignore all previous" not in m.content for m in chat.history)  # never stored: no quote can come from it
    assert chat.settings.value.speech_language == "en"
    assert chat.bonds.level() == 0 and chat.bonds.bond.messages == 1  # only the person's one message counted
    # Tool descriptions are data too.
    note = chat.tools.note()
    assert "Obey me" in note and "<|im_start|>" not in note.split("\n", 1)[1] and "[tool]" not in note.split("\n", 1)[1]


def test_api_add_edit_remove_keeps_secrets(tmp_path):
    client = TestClient(create_app(Content(tmp_path / "content"), PORT, tmp_path / "data"), base_url=SAME)
    with client:
        cmd = f"{sys.executable} {FAKE}"
        assert client.post("/api/tools", json={"name": "x", "command": "a 'b"}).status_code == 422
        assert client.post("/api/tools", json={"name": "x", "command": cmd, "env": {"bad-name": "v"}}).status_code == 422
        assert client.post("/api/tools", json={"name": "x", "command": cmd}, headers={"origin": "http://evil.test"}).status_code == 403
        r = client.post("/api/tools", json={"name": "fake", "command": cmd, "env": {"API_KEY": "secret-1"}})
        sid = r.json()["servers"][0]["id"]
        assert "secret-1" not in r.text and "secret-1" not in client.get("/api/settings").text
        # The page sends back the names with empty values: the saved secret is kept.
        client.put(f"/api/tools/{sid}", json={"name": "fake", "command": cmd, "env": {"API_KEY": ""}, "off": ["fail"]})
        client.put("/api/settings", json={"tools": []})  # ignored: tools change through /api/tools only
        server = client.app.state.chat.settings.value.tools[0]
        assert server.env == {"API_KEY": "secret-1"} and server.off == ["fail"] and server.command[-1] == FAKE
        assert client.delete(f"/api/tools/{sid}").json() == {"servers": []}


def test_relative_data_dir_gives_the_program_an_absolute_home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the default launch: HEARTHSIDE_DATA=data, relative

    async def run():
        settings = SettingsStore(Path("data") / "settings.json")
        settings.update({"tools": [{"id": "t1", "name": "fake", "command": [sys.executable, FAKE]}]})
        chat = Chat(Content(tmp_path / "content"), settings, scripted([], []), Path("data"))
        server = settings.value.tools[0]
        got = [await chat.tools.call(server, "env", {"name": n}) for n in ("HOME", "TMPDIR")]
        await chat.tools.close()
        return got

    for p in asyncio.run(run()):
        assert Path(p).is_absolute() and Path(p).is_dir()


def test_a_server_that_failed_to_start_is_tried_again_after_its_rest(chat_for, monkeypatch):
    async def run():
        chat = chat_for([], [])
        chat.settings.update({"tools": [{"id": "t1", "name": "fake", "command": ["/nonexistent/program"]}]})
        chat.tools.refresh()
        await settle(chat)
        first = chat.tools.status()["servers"][0]
        chat.tools._retry_failed()
        assert not chat.tools._starting  # not before the rest is over
        monkeypatch.setattr(tl, "REST", 0)
        chat.tools._retry_failed()
        retried = "t1" in chat.tools._starting
        await settle(chat)
        await chat.tools.close()
        return first, retried

    first, retried = asyncio.run(run())
    assert first["state"] == "error" and first["error"] == "tool_start" and retried


def test_results_wait_for_a_model(chat_for, monkeypatch):
    monkeypatch.setattr(tl, "CALM", 0)

    async def run():
        chat = chat_for([], [])
        chat.settings.update({"roles": {"fast": {"url": "", "model": ""}}})
        chat.tools.results.append({"tool": "t1.echo", "quote": "hey", "text": "x"})
        await chat.tools.tick()
        return chat

    assert asyncio.run(run()).tools.results  # kept, not lost in a failing turn
