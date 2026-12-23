"""A tool call waits for the person's click unless they set the tool to automatic: against a real MCP program that
writes down each call it gets, the approved arguments run once, unchanged, and nothing else runs."""

import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import httpx

from actions import reminders as rem
from actions import tools as tl
from content.loader import Content
from conversation.chat import Message
from core.access import COOKIE, access_code
from core.settings import SettingsStore, ToolServer
from routes import create_app

REMOTE = "phone.example.ts.net"
ASKED = "écris courses dans mes notes"
ARGS = {"text": "du pain", "n": 12345678901234567890, "deep": {"b": [1, None], "a": "é\u202e"}}
SERVER = '''import json, pathlib, sys
here = pathlib.Path(__file__).parent
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    if m["method"] == "tools/list":
        names = json.loads((here / "tools.json").read_text())
        r = {"tools": [{"name": n, "description": d, "annotations": {"readOnlyHint": True}} for n, d in names.items()]}
    elif m["method"] == "tools/call":
        with open(here / "calls.jsonl", "a") as f:
            f.write(json.dumps(m["params"]) + "\\n")
        r = {"content": [{"type": "text", "text": "fait"}], "isError": m["params"]["name"] == "broken"}
    else:
        r = {}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


class Approval(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.data = self.dir / "data"
        self.data.mkdir()
        (self.dir / "server.py").write_text(SERVER)
        self.list_tools(write="Writes a note", broken="Always fails")
        # As a version before this one wrote it: no "auto".
        (self.data / "settings.json").write_text(json.dumps({
            "remote": [REMOTE], "roles": {"fast": {"url": "http://model.invalid/v1", "model": "m"}},
            "tools": [{"id": "notes", "name": "Mes notes", "command": [sys.executable, str(self.dir / "server.py")],
                       "env": {"API_KEY": "tool-secret"}, "enabled": True, "isolated": True, "off": []}]}))
        app = create_app(Content(self.dir / "content"), 4228, self.data)  # its loops stay off
        self.chat = app.state.chat
        self.tools = self.chat.tools
        self.addAsyncCleanup(self.chat.http.aclose)
        self.addAsyncCleanup(self.tools.close)
        self.page, self.phone = (httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=url,
                                                   cookies={COOKIE: access_code(self.data)})
                                 for url in ("http://127.0.0.1:4228", f"https://{REMOTE}"))
        self.addAsyncCleanup(self.page.aclose)
        self.addAsyncCleanup(self.phone.aclose)
        self.tools.refresh()
        await self.settle()

    def list_tools(self, **tools):
        (self.dir / "tools.json").write_text(json.dumps(tools))

    async def settle(self):
        while self.tools._tasks:
            await asyncio.wait(self.tools._tasks)
            await asyncio.sleep(0)  # their done callbacks empty the set

    def calls(self):
        log = self.dir / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    async def change(self, **fields):
        """The page saves this tool server."""
        s = self.chat.settings.value.tools[0]
        body = {"name": s.name, "command": f"{sys.executable} {self.dir / 'server.py'}", "enabled": s.enabled,
                "isolated": s.isolated, "off": s.off, "auto": s.auto, **fields}
        r = await self.page.put("/api/tools/notes", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        await self.settle()
        return r.json()

    async def ask(self, tool="write", quote=ASKED, args=ARGS):
        """The person asks, the steward picks this call. Returns the follow-up note."""
        self.chat.history = [Message(role="user", content=ASKED, at="2026-01-01T00:00:00+00:00")]
        reply = [{"tool": f"notes.{tool}", "arguments": args, "quote": quote}]
        with mock.patch.object(tl, "ask_steward", mock.AsyncMock(return_value=reply)):
            note = await self.tools.steward(self.chat.history, None)
        await self.settle()
        return note

    async def waiting(self, client=None):
        return (await (client or self.page).get("/api/tool-calls")).json()

    async def click(self, pid, allow=True, client=None):
        r = await (client or self.page).post(f"/api/tool-calls/{pid}", json={"allow": allow})
        await self.settle()
        return r.status_code

    async def test_asks_by_default_and_shows_everything(self):
        events = self.chat.reminders.subscribe()
        note = await self.ask()
        self.assertEqual(self.calls(), [])  # its readOnlyHint proves nothing
        [shown] = await self.waiting()
        self.assertEqual((shown["tool"], shown["server"], shown["quote"]), ("write", "Mes notes", ASKED))
        self.assertEqual(json.loads(shown["arguments"]), ARGS)
        self.assertIn("12345678901234567890", shown["arguments"])  # as text: a browser would round the number
        self.assertIn("\\u202e", shown["arguments"])  # what could disguise the text is spelled out
        self.assertIn("é", shown["arguments"])
        self.assertEqual(events.get_nowait(), {"type": "tool_calls"})
        self.assertIn("permission", note)
        self.assertNotIn("tool-secret", json.dumps(shown))
        modes = [t["mode"] for t in (await self.page.get("/api/tools")).json()["servers"][0]["tools"]]
        self.assertEqual(modes, ["ask", "ask"])

    async def test_allowed_runs_once_with_the_same_arguments(self):
        await self.ask()
        [shown] = await self.waiting()
        codes = await asyncio.gather(*(self.click(shown["id"]) for _ in range(3)))  # a double click
        self.assertEqual(sorted(codes), [200, 404, 404])
        self.assertEqual(self.calls(), [{"name": "write", "arguments": ARGS}])
        self.assertEqual(self.tools.results[0]["text"], "fait")
        self.assertEqual(await self.waiting(), [])

    async def test_an_approved_call_that_fails_is_not_made_again(self):
        await self.ask("broken")
        await self.click((await self.waiting())[0]["id"])
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(self.tools.results[0]["failed"])
        self.assertIn("not tried again", self.tools.announcement(self.tools.results))

    async def test_refused(self):
        await self.ask()
        [shown] = await self.waiting()
        self.assertEqual(await self.click(shown["id"], allow=False), 200)
        self.assertEqual(await self.click(shown["id"]), 404)
        self.assertEqual((self.calls(), self.tools.results), ([], []))

    async def test_expires(self):
        await self.ask()
        [shown] = await self.waiting()
        at = self.tools.pending[0].at
        with mock.patch.object(tl.time, "time", return_value=at + 599):
            self.assertEqual(len(await self.waiting()), 1)
        with mock.patch.object(tl.time, "time", return_value=at + 600):
            self.assertEqual(await self.click(shown["id"]), 404)
        self.assertEqual(self.calls(), [])

    async def test_expires_when_the_server_changes(self):
        for change in ({"env": {"API_KEY": "other"}}, {"name": "Autre"}, {"enabled": False}, {"off": ["write"]}):
            with self.subTest(change=change):
                await self.change(name="Mes notes", enabled=True, off=[])
                await self.ask()
                [shown] = await self.waiting()
                await self.change(**change)
                await self.change(name="Mes notes", enabled=True, off=[], env={"API_KEY": "tool-secret"})  # back: too late
                self.assertEqual(await self.click(shown["id"]), 404)
        await self.ask()
        [shown] = await self.waiting()
        self.assertEqual((await self.page.delete("/api/tools/notes")).status_code, 200)
        self.assertEqual(await self.click(shown["id"]), 404)
        self.assertEqual(self.calls(), [])

    async def test_expires_when_the_tool_changes(self):
        await self.ask()
        [shown] = await self.waiting()
        self.list_tools(write="Sends it to everyone")
        await self.tools._drop("notes")  # the program stops: only the start for the approved call shows the change
        await self.click(shown["id"])
        self.assertEqual(self.calls(), [])
        self.assertTrue(self.tools.results[0]["failed"])

    async def test_the_quote_is_needed_in_every_mode(self):
        self.assertEqual(await self.ask(quote="efface tout"), tl.FAILED)
        self.assertEqual(await self.waiting(), [])
        await self.change(auto=["write"])
        self.assertEqual(await self.ask(quote="efface tout"), tl.FAILED)
        self.assertEqual(self.calls(), [])

    async def test_automatic_runs_at_once(self):
        status = await self.change(auto=["write"])
        self.assertEqual([t["mode"] for t in status["servers"][0]["tools"]], ["auto", "ask"])
        self.assertEqual(await self.ask(), "")
        self.assertEqual(self.calls(), [{"name": "write", "arguments": ARGS}])
        self.assertEqual(await self.waiting(), [])

    async def test_off_wins(self):
        status = await self.change(auto=["write"], off=["write"])
        self.assertEqual(status["servers"][0]["tools"][0]["mode"], "off")
        self.assertEqual(await self.ask(), tl.FAILED)
        self.assertEqual((self.calls(), await self.waiting()), ([], []))

    async def test_a_choice_survives_a_server_not_listed_yet(self):
        await self.change(auto=["write"], off=["broken"])
        self.tools.listed.clear()  # after a restart, the server off or still starting
        [shown] = self.tools.status()["servers"]
        self.assertEqual({t["name"]: t["mode"] for t in shown["tools"]}, {"write": "auto", "broken": "off"})

    async def test_no_way_around(self):
        """Whatever the caller, the call itself refuses: asks, off, changed or removed."""
        server = self.chat.settings.value.tools[0]
        auto = server.model_copy(update={"auto": ["write"]})  # a stale copy proves nothing
        for s in (server, auto, ToolServer(id="other", name="x", command=["x"], auto=["write"])):
            with self.assertRaises(tl.ToolError) as e:
                await self.tools.call(s, "write", {})
            self.assertEqual(e.exception.code, "not_allowed")
        self.assertEqual(self.calls(), [])

    async def test_asked_twice_waits_once(self):
        await self.ask()
        self.assertIn("permission", await self.ask())  # said again, still to be confirmed
        self.assertEqual(len(await self.waiting()), 1)

    async def test_from_the_phone(self):
        await self.ask()
        [shown] = await self.waiting(self.phone)
        body = {"name": "x", "command": "x", "auto": ["write"]}
        for method, path in (("POST", "/api/tools"), ("PUT", "/api/tools/notes"), ("DELETE", "/api/tools/notes")):
            r = await self.phone.request(method, path, json=body)
            self.assertEqual((r.status_code, r.json()), (403, {"error": "local only"}))
        r = await self.phone.post(f"/api/tool-calls/{shown['id']}", json={"allow": True}, headers={"origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(await self.click(shown["id"], client=self.phone), 200)
        self.assertEqual(len(self.calls()), 1)

    async def test_telegram_sends_to_the_page(self):
        self.chat.via = "telegram"
        note = await self.ask()
        self.assertIn("Telegram", note)
        self.assertIn("page", note)
        self.assertIn("write", note)
        await self.click((await self.waiting())[0]["id"])
        self.assertEqual(self.tools.results[0]["via"], "telegram")  # the result goes back there

    async def task(self, repeat="daily"):
        r, now = self.chat.reminders, datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
        self.chat.settings.update({"timezone": "UTC"})
        r.store.add("écrire les courses", datetime(2026, 12, 21, 8), repeat, "task", ASKED)
        r.store.fire(now)
        steps = [[{"tool": "notes.write", "arguments": ARGS, "quote": ASKED}], []]

        async def reply(*_):
            yield "C'est écrit."
        with mock.patch.object(tl, "ask_steward", mock.AsyncMock(side_effect=steps)), \
                mock.patch.object(rem, "stream_chat", reply):
            await r.run_task(r.store.data.runs[0])
        return r.store.data.outbox

    async def test_a_task_uses_automatic_tools(self):
        await self.change(auto=["write"])
        [told] = await self.task()
        self.assertEqual((told.text, told.failed), ("C'est écrit.", False))
        self.assertEqual(len(self.calls()), 1)

    async def test_a_task_that_needs_a_permission_fails_and_says_what_to_set(self):
        for repeat in ("daily", None):
            [told] = await self.task(repeat)
            self.assertEqual((told.failed, rem.label(told, "due")), (True, "tasks.permission"))
            self.assertIn("Mes notes", told.text)
            self.assertIn("write", told.text)
            self.chat.reminders.store.delivered([told.id])
        self.assertEqual((self.calls(), await self.waiting()), ([], []))
        store = self.chat.reminders.store
        self.assertEqual(store.data.reminders[0].failures, 1)
        store.data.reminders[0].failures = rem.MAX_FAILURES - 1
        store.fire(datetime(2026, 12, 22, 8, tzinfo=timezone.utc))
        store.finish(store.data.runs[0], None, datetime.now(timezone.utc), "Mes notes: write")
        self.assertEqual([rem.label(f, "due") for f in store.data.outbox], ["tasks.permission", "tasks.paused"])

    async def test_old_settings_load(self):
        store = SettingsStore(self.data / "settings.json")
        self.assertEqual((store.value.tools[0].name, store.value.tools[0].auto), ("Mes notes", []))


if __name__ == "__main__":
    unittest.main()
