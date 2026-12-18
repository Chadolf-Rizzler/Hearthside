import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.chat import Chat
from hearthside.content import Content
from hearthside.settings import SettingsStore

TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw0"
ME, STRANGER = 1111, 2222
PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"


class Fake:
    """The Bot API and a model server behind one transport."""

    def __init__(self, replies=(), fail: int = 0):
        self.replies, self.fail = list(replies), fail
        self.sent, self.updates, self.calls = [], [], []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.telegram.org":
            method = request.url.path.rsplit("/", 1)[1]
            body = json.loads(request.content or b"{}")
            self.calls.append(method)
            if self.fail:
                return httpx.Response(self.fail, json={"ok": False, "error_code": self.fail,
                                                       "description": f"error for {request.url}"})
            if method == "sendMessage":
                self.sent.append(body)
            result = {"getMe": {"username": "herbot"}, "getUpdates": self.updates}.get(method, True)
            if method == "getUpdates":
                self.updates = []
            return httpx.Response(200, json={"ok": True, "result": result})
        chunk = json.dumps({"choices": [{"delta": {"content": self.replies.pop(0)}}]})
        return httpx.Response(200, content=f"data: {chunk}\n\ndata: [DONE]\n\n".encode())

    def texts(self) -> list[str]:
        return [m["text"] for m in self.sent]


def message(text="hello", uid=ME, update_id=1, **extra) -> dict:
    msg = {"message_id": 5, "from": {"id": uid, "is_bot": False, "first_name": "Sam"},
           "chat": {"id": uid, "type": "private"}, "date": 0, **extra}
    if text is not None:
        msg["text"] = text
    return {"update_id": update_id, "message": msg}


@pytest.fixture
def make(tmp_path):
    def build(fake: Fake, **telegram) -> Chat:
        settings = SettingsStore(tmp_path / "data" / "settings.json")
        settings.update({"roles": {"fast": {"url": "http://llm.test/v1", "model": "m"}}, "timezone": "Europe/Paris",
                         "telegram": {"enabled": True, "token": TOKEN, "allowed": [ME], **telegram}})
        http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
        return Chat(Content(tmp_path / "content"), settings, http, tmp_path / "data")
    return build


async def settle(chat):
    while chat.telegram._tasks or chat.busy:
        await asyncio.sleep(0.01)


def test_only_allowed_private_text_reaches_the_conversation(make):
    fake = Fake(["[joy] Hi Sam! See https://example.test"])
    chat = make(fake)

    async def run():
        tg = chat.telegram
        for u in [message(uid=STRANGER),  # a stranger: silent, remembered for the page
                  message(**{"chat": {"id": -5, "type": "group"}}),  # a group
                  message(**{"from": {"id": ME, "is_bot": True}}),  # a bot
                  message(**{"chat": {"id": 9, "type": "private"}})]:  # chat not the sender's own
            await tg.handle(u)
        assert fake.sent == [] and chat.history == []
        assert tg.status()["refused"] == {"id": STRANGER, "name": "Sam"}
        await tg.handle(message(forward_origin={"type": "user"}))  # forwarded: not their own words
        await tg.handle(message(text=None, photo=[{}]))
        await tg.handle(message(via_bot={"id": 3}))
        assert fake.texts() == [tg.text("telegram.text_only")] * 3 and chat.history == []
        await tg.handle(message("hello there"))
        await settle(chat)

    asyncio.run(run())
    assert [m.content for m in chat.history] == ["hello there", "[joy] Hi Sam! See https://example.test"]
    reply = fake.sent[-1]
    assert reply == {"chat_id": ME, "text": "Hi Sam! See https://example.test", "link_preview_options": {"is_disabled": True}}
    assert chat.bonds.bond.messages == 1  # counted like a page message


def test_rate_and_length_limits(make):
    fake = Fake(["ok"] * 5)
    chat = make(fake, per_minute=2, max_length=10)

    async def run():
        tg = chat.telegram
        await tg.handle(message("x" * 11))
        assert fake.texts() == [tg.text("telegram.too_long")]
        for _ in range(5):
            await tg.handle(message("hi"))
            await settle(chat)
        assert fake.texts().count(tg.text("telegram.slow_down")) == 1  # told once, not per message

    asyncio.run(run())
    assert [m.content for m in chat.history if m.role == "user"] == ["hi", "hi"]


def test_offset_saved_before_answering_and_page_sees_the_turn(make, tmp_path):
    fake = Fake(["Hello."])
    chat = make(fake)

    async def run():
        page = chat.reminders.subscribe()
        fake.updates = [message("hey", update_id=41)]
        await chat.telegram._poll()
        assert json.loads((tmp_path / "data" / "telegram.json").read_text())["offset"] == 42
        await settle(chat)
        events = []
        while not page.empty():
            events.append(page.get_nowait())
        return events

    events = asyncio.run(run())
    assert events[0] == {"type": "message", "role": "user", "text": "hey", "via": "telegram"}
    assert events[1] == {"type": "turn", "via": "telegram"} and events[-1]["type"] == "done"
    assert fake.texts() == ["Hello."]


def test_token_never_logged_or_shown(make, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    fake = Fake(["Hello."])
    chat = make(fake)

    async def run():
        fake.updates = [message("hey")]
        await chat.telegram._poll()
        await settle(chat)
        fake.fail = 401
        with pytest.raises(Exception) as e:
            await chat.telegram._poll()
        assert e.value.code == "auth" and TOKEN not in str(e.value)
        chat.telegram.error = ""
        fake.fail = 500
        assert await chat.telegram.send_all("x") == 0
        return await chat.telegram.test()

    result = asyncio.run(run())
    assert result["ok"] is False and TOKEN not in json.dumps(result)
    assert TOKEN not in caplog.text and TOKEN not in json.dumps(chat.telegram.status())
    assert TOKEN not in json.dumps(chat.settings.public())


def test_she_writes_first_only_when_allowed_with_quiet_hours_and_a_cap(make):
    fake = Fake()
    chat = make(fake, daily_cap=2, quiet_start="22:00", quiet_end="08:00")
    noon = datetime(2027, 6, 1, 10, 0, tzinfo=timezone.utc)  # 12:00 in Paris

    async def run():
        tg = chat.telegram
        assert not await tg.relay(["thinking of you"], noon)  # not allowed by default
        chat.settings.update({"telegram": {"spontaneous": True}})
        assert tg.quiet(datetime(2027, 6, 1, 21, 30, tzinfo=timezone.utc))  # 23:30, across midnight
        assert tg.quiet(datetime(2027, 6, 1, 5, 59, tzinfo=timezone.utc))  # 07:59
        assert not tg.quiet(datetime(2027, 6, 1, 6, 0, tzinfo=timezone.utc))  # 08:00
        assert not await tg.relay(["late"], datetime(2027, 6, 1, 21, 30, tzinfo=timezone.utc))
        assert await tg.relay(["one"], noon) and await tg.relay(["two"], noon)
        assert not await tg.relay(["three"], noon)  # the cap
        assert await tg.relay(["next day"], noon + timedelta(days=1))

    asyncio.run(run())
    assert fake.texts() == ["one", "two", "next day"]


def test_reminders_skip_a_hidden_page_and_always_go_out(make):
    fake = Fake()
    chat = make(fake, daily_cap=0, quiet_start="00:00", quiet_end="23:59")  # caps and quiet hours: not for reminders
    now = datetime.now(timezone.utc)

    async def run():
        rem = chat.reminders
        page = rem.subscribe()
        rem.seen(False)  # a forgotten background tab
        rem.store.add("pills", (now + timedelta(minutes=1)).astimezone(rem.store.tz).replace(tzinfo=None, second=0, microsecond=0))
        await rem.tick(now + timedelta(minutes=2))
        assert rem.store.data.outbox == [] and rem._to_speak == []  # delivered by messaging, nothing to say
        assert page.empty()
        rem.seen(True)
        rem.store.add("water", (now + timedelta(minutes=1)).astimezone(rem.store.tz).replace(tzinfo=None, second=0, microsecond=0))
        await rem.tick(now + timedelta(minutes=2))
        return page.get_nowait()

    event = asyncio.run(run())
    assert len(fake.sent) == 1 and "pills" in fake.texts()[0]
    assert event["type"] == "reminder" and event["text"] == "water"


def test_api_keeps_the_token_and_refuses_bad_input(tmp_path):
    client = TestClient(create_app(Content(tmp_path / "content"), PORT, tmp_path / "data"), base_url=SAME)
    with client:
        body = {"enabled": True, "allowed": [ME], "token": TOKEN}
        assert client.put("/api/telegram", json={**body, "token": "nope"}).status_code == 422
        assert client.put("/api/telegram", json=body, headers={"origin": "http://evil.test"}).status_code == 403
        r = client.put("/api/telegram", json=body)
        assert r.status_code == 200 and r.json()["has_token"] and TOKEN not in r.text
        client.put("/api/telegram", json={**body, "token": "", "daily_cap": 5})  # empty keeps the saved token
        client.put("/api/settings", json={"telegram": {"token": "", "enabled": False}})  # ignored
        conf = client.app.state.chat.settings.value.telegram
        assert conf.token == TOKEN and conf.enabled and conf.daily_cap == 5
        assert TOKEN not in client.get("/api/settings").text and TOKEN not in client.get("/api/telegram").text
        assert client.post("/api/page", json={"visible": False}).json() == {"present": False}


def test_poll_loop_stops_on_a_wrong_token_until_settings_change(make):
    fake = Fake(fail=401)
    chat = make(fake)

    async def run():
        tg = chat.telegram
        loop = asyncio.create_task(tg.run())
        await asyncio.sleep(0.1)
        calls = len(fake.calls)
        await asyncio.sleep(0.2)
        assert len(fake.calls) == calls == 1 and tg.status()["state"] == "error" and tg.error == "auth"
        fake.fail = 0
        tg.changed()  # a new token saved
        await asyncio.sleep(0.1)
        assert tg.status()["state"] == "ok" and tg.bot == "herbot"
        loop.cancel()

    asyncio.run(run())


def test_messages_of_one_batch_keep_their_order(make):
    fake = Fake(["first reply", "second reply"])
    chat = make(fake)

    async def run():
        fake.updates = [message("one", update_id=1), message("two", update_id=2)]
        await chat.telegram._poll()
        await settle(chat)

    asyncio.run(run())
    assert [m.content for m in chat.history if m.role == "user"] == ["one", "two"]


def test_tool_results_asked_from_the_phone_come_back_without_the_spontaneous_limits(make):
    fake = Fake(["The weather is sunny."])
    chat = make(fake, daily_cap=0)  # spontaneous off by default, and no cap left

    async def run():
        page = chat.reminders.subscribe()  # even with a page on screen: the question came from the phone
        events = await chat.speak("(Engine note.) results")
        await chat.reminders.forward(events, "tool", reply=True)
        assert not page.empty()
        events = await chat.speak("(Engine note.) a thought")
        chat.reminders.unsubscribe(page)
        await chat.reminders.forward(events, "muse")  # a thought she starts: still gated

    fake.replies.append("Thinking of you.")
    asyncio.run(run())
    assert fake.texts() == ["The weather is sunny."]
