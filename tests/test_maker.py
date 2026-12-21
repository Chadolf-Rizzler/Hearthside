"""Tools the companion writes (actions/maker.py): asked only through the steward's quote check, never
started before the person approves them, disabled when their code changes after approval."""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from actions import tools as tl
from actions.maker import Draft, static_check
from core.settings import SettingsStore, ToolServer

SERVER = '''from mcp_runtime import tool, serve

@tool("Adds two numbers.", {"a": {"type": "number"}, "b": {"type": "number"}})
def add(a, b):
    return str(a + b)

if __name__ == "__main__":
    serve()
'''
TEST = "import server\nassert server.add(1, 2) == '3'\n"
ASKED = "can you make me a tool that adds numbers"
CREATE = f"{tl.MAKER}.create"


class Made(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.settings = SettingsStore(self.tmp / "settings.json")
        self.settings.update({"roles": {"fast": {"url": "http://127.0.0.1:1/v1", "model": "m"}}})
        chat = SimpleNamespace(hermes=SimpleNamespace(tools=dict), via="page",
                               history=[SimpleNamespace(role="user", content=ASKED)])
        self.tools = tl.Tools(self.settings, None, chat, self.tmp)
        self.maker = self.tools.maker
        self.maker.generate = mock.AsyncMock(return_value=Draft(name="adder", server=SERVER, test=TEST))
        self.maker.test = mock.AsyncMock(return_value=(True, "ok"))  # the sandbox itself is not under test
        self.sandbox = mock.patch("actions.maker.sandbox", return_value=(["true"], 1.0))
        self.sandbox.start()
        self.addCleanup(self.sandbox.stop)

    async def steward(self, quote: str) -> str:
        reply = [{"tool": CREATE, "arguments": {"what": "add two numbers"}, "quote": quote}]
        with mock.patch.object(tl, "ask_steward", mock.AsyncMock(return_value=reply)):
            note = await self.tools.steward(self.tools.chat.history, None)
        await asyncio.gather(*self.tools._tasks)
        return note

    async def made(self) -> str:
        await self.steward("make me a tool that adds numbers")
        (entry,) = self.maker.made
        return entry.id

    async def test_refused_without_quote(self):
        self.assertIn(CREATE, self.tools.available())
        self.assertEqual(await self.steward("write a tool for me"), tl.FAILED)  # not the person's words
        self.maker.generate.assert_not_called()
        self.assertEqual(self.maker.made, [])

    async def test_not_active_without_approval(self):
        sid = await self.made()
        self.assertEqual(self.maker.made[0].status, "pending")
        self.assertNotIn(sid, {s.id for s in self.settings.value.tools})
        self.assertFalse(self.maker.verified(sid))
        server = ToolServer(id=sid, name="adder", command=[sys.executable, "server.py"])  # added by hand
        with self.assertRaises(tl.ToolError) as e:
            await self.tools._get(server)
        self.assertEqual(e.exception.code, "tool_changed")
        self.assertNotIn(sid, self.tools.conns)

    async def test_approved_then_changed_is_disabled(self):
        sid = await self.made()
        self.settings.update({"tools": [self.maker.approve(sid).model_dump()]})
        conn = await self.tools._get(self.settings.value.tools[0])  # the runtime speaks MCP
        try:
            self.assertEqual([t["name"] for t in self.tools.listed[sid]], ["add"])
            self.assertEqual(await self.tools.call(self.settings.value.tools[0], "add", {"a": 2, "b": 3}), "5")
        finally:
            await conn.close()
        (self.tmp / "tools" / sid / "server.py").write_text(SERVER + "\nimport os\n")
        self.tools.refresh()
        self.assertEqual(self.maker.made[0].status, "disabled")
        self.assertFalse(self.settings.value.tools[0].enabled)
        self.assertFalse(json.loads(self.settings.path.read_text())["tools"][0]["enabled"])
        await asyncio.gather(*self.tools._tasks)

    def test_static_check(self):
        self.assertEqual(static_check(SERVER, TEST), [])
        self.assertTrue(static_check(SERVER + "import subprocess\n", TEST))
        self.assertTrue(static_check(SERVER, "import os\nos.system('x')\n"))
        self.assertTrue(static_check("def f(): pass\n", TEST))  # no runtime: no MCP server


if __name__ == "__main__":
    unittest.main()
