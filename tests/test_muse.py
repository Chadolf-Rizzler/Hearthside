import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from hearthside import muse as mu
from hearthside.chat import TERMINAL, Chat
from hearthside.content import Content
from hearthside.settings import SettingsStore

THOUGHT = {"thought": "She seemed tired.", "hints": ["ask about her sleep [joy]"], "plan": "Check in gently.", "speak": None}


def scripted(replies: list, seen: list):
    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        reply = replies.pop(0)
        if callable(reply):
            reply = await reply()
        chunk = json.dumps({"choices": [{"delta": {"content": reply}}]})
        return httpx.Response(200, content=f"data: {chunk}\n\ndata: [DONE]\n\n".encode())
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def chat_for(tmp_path):
    def make(replies, seen, **extra):
        settings = SettingsStore(tmp_path / "data" / "settings.json")
        role = {"url": "http://llm.test/v1", "model": "m"}
        settings.update({"roles": {"fast": role, "muse": role}})
        settings.update(extra)  # deep-merged
        return Chat(Content(tmp_path / "content"), settings, scripted(replies, seen), tmp_path / "data")
    return make


def later(minutes=10) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


async def turn(chat, text) -> list[dict]:
    q, events = await chat.send(text), []
    while not events or events[-1]["type"] not in TERMINAL:
        events.append(await asyncio.wait_for(q.get(), 5))
    return events


def test_waits_for_silence_and_never_runs_while_busy_or_speaking(chat_for):
    chat = chat_for([], [])
    m = chat.muse
    assert not m.due(later())  # nothing said yet
    chat._add("user", "I slept badly")
    chat._add("assistant", "Oh no.")
    assert not m.due() and m.due(later())  # 5 minutes of silence by default
    chat.settings.update({"muse_frequency": "rare"})
    assert not m.due(later(10)) and m.due(later(31))
    chat.settings.update({"muse_frequency": "off"})
    assert not m.due(later(600))
    chat.settings.update({"muse_frequency": "normal"})
    chat.heard_speaking(True)
    assert not m.due(later())  # the page is playing her voice
    chat.heard_speaking(False)
    chat._task = asyncio.Future(loop=asyncio.new_event_loop())  # a turn in progress
    assert not m.due(later())
    chat._task = None
    chat.settings.update({"roles": {"muse": {"url": "", "model": ""}}})
    assert not m.due(later())  # no muse role: off


def test_thinks_once_then_waits_for_the_person(chat_for):
    seen = []

    async def run():
        chat = chat_for([json.dumps(THOUGHT), "[joy] How did you sleep?"], seen)
        chat._add("user", "I slept badly")
        chat._add("assistant", "Oh no.")
        entry = await chat.muse.think()
        assert not chat.muse.due(later())  # no new word from the person: no second run
        await turn(chat, "anyway, what's up?")
        return chat, entry

    chat, entry = asyncio.run(run())
    assert entry.thought == "She seemed tired." and chat.muse.journal.entries == [entry]
    assert seen[0]["messages"][-1]["content"] == mu.THINK
    note = seen[1]["messages"][-1]["content"]
    assert mu.NOTE in note and "Check in gently." in note
    assert "[joy]" not in note  # its words are data too
    # Hints go with one reply only, and never into the history.
    assert chat.muse.note() == "" and all("tired" not in m.content for m in chat.history)
    assert chat.muse.due(later())  # the person spoke again
    assert (chat.settings.path.parent / "muse.json").exists()


def test_urge_to_speak_first_then_no_repeated_nudge(chat_for):
    seen = []

    async def run():
        chat = chat_for([json.dumps({**THOUGHT, "speak": "ask how the interview went"}), "So, the interview?"], seen)
        chat._add("user", "I have an interview today")
        entry = await chat.muse.think()
        await asyncio.wait([chat._task])
        await asyncio.sleep(0)
        return chat, entry

    chat, entry = asyncio.run(run())
    assert entry.spoken and chat.history[-1].content == "So, the interview?"
    assert "ask how the interview went" in seen[1]["messages"][-1]["content"]
    assert not chat.muse.due(later(600))  # she spoke up and got no answer: she does not nudge again


def test_stale_urge_is_dropped(chat_for):
    async def run():
        chat = chat_for([], [])

        async def slow():
            chat._add("user", "actually, never mind")  # the person spoke while it thought
            return json.dumps({**THOUGHT, "speak": "bring up the trip"})
        chat.http = scripted([slow], [])
        chat.muse.http = chat.http
        chat._add("user", "I'm back")
        return chat, await chat.muse.think()

    chat, entry = asyncio.run(run())
    assert entry.speak and not entry.spoken and chat._task is None


def test_unreadable_or_failing_muse_does_not_loop(chat_for):
    async def run():
        chat = chat_for(["no json here"], [])
        chat._add("user", "hello")
        return chat, await chat.muse.think()

    chat, entry = asyncio.run(run())
    assert entry is None and not chat.muse.due(later())


def test_considered_reply_can_ask_for_more_thought(chat_for):
    async def run():
        chat = chat_for(["Hmm.", "[PASS] [muse]"], [], roles={"considered": {"url": "http://llm.test/v1", "model": "m"}})
        await turn(chat, "I'm thinking of quitting my job")
        return chat

    chat = asyncio.run(run())
    assert chat.muse._now and chat.muse.due()  # no silence needed
    assert [m.content for m in chat.history] == ["I'm thinking of quitting my job", "Hmm."]


def test_the_persons_message_stops_a_muse_run(chat_for):
    seen, gate = [], None

    async def run():
        nonlocal gate
        gate = asyncio.Event()
        chat = chat_for([], seen)

        async def slow():
            await gate.wait()  # a slow local model, still thinking
            return json.dumps(THOUGHT)
        chat.http = chat.muse.http = scripted([slow, "Hi!"], seen)
        chat._add("user", "hello")
        chat.muse.kick()
        loop = asyncio.create_task(chat.muse.run())
        while not seen:
            await asyncio.sleep(0.01)
        events = await turn(chat, "are you there?")
        cancelled = chat.muse._run.cancelled()
        loop.cancel()
        return chat, events, cancelled

    chat, events, cancelled = asyncio.run(run())
    assert cancelled and events[-1]["type"] == "done" and chat.history[-1].content == "Hi!"
    assert chat.timings[-2]["role"] == "muse" and chat.timings[-2]["status"] == "interrupted"
    assert chat.muse.journal.entries == []
