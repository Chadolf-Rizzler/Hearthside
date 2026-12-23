"""Tools the companion writes (actions/maker.py): asked only through the steward's quote check, never
started before the person approves them, then only in the sandbox, disabled when their code changes after
approval."""

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from actions import tools as tl
from actions import maker as mk
from actions.maker import Draft, hosts, static_check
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


def bwrap_works() -> bool:
    """Installed, and allowed to make namespaces here (some systems and containers refuse)."""
    return bool(shutil.which("bwrap")) and subprocess.run(
        ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0


class Made(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.settings = SettingsStore(self.tmp / "settings.json")
        self.settings.update({"roles": {"fast": {"url": "http://127.0.0.1:1/v1", "model": "m"}}})
        chat = SimpleNamespace(hermes=SimpleNamespace(tools=dict), home=SimpleNamespace(tools=dict), via="page",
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

    async def approved(self, server: str = SERVER) -> ToolServer:
        self.maker.generate.return_value = Draft(name="adder", server=server, test=TEST)
        self.settings.update({"tools": [self.maker.approve(await self.made()).model_dump()]})
        return self.settings.value.tools[0]

    async def test_approved_runs_in_the_sandbox(self):
        server = await self.approved()
        seen = []

        async def spawn(*argv, **kw):
            seen.append((argv, kw["env"]))
            raise OSError("not started here")
        server.env["API_KEY"] = "sk-made-secret"
        for program in ("bwrap", "docker"):
            with mock.patch.object(mk, "sandbox_program", lambda p=program: p), \
                    mock.patch.object(tl.asyncio, "create_subprocess_exec", spawn), \
                    mock.patch.object(tl.Connection, "program", lambda self, env: self.launch.command[0]):
                with self.assertRaises(tl.ToolError):
                    await self.tools._get(server)
        folder = str(self.tools.home / server.id)
        (bwrap, bwrap_env), (docker, _) = seen
        self.assertEqual((bwrap[0], bwrap[-1]), ("bwrap", "server.py"))
        self.assertIn(("--ro-bind", folder, folder), list(zip(bwrap, bwrap[1:], bwrap[2:])))
        self.assertNotIn("--bind", bwrap)
        self.assertEqual(set(bwrap_env) - {"API_KEY"}, {"PATH", "HOME", "TMPDIR", "LANG"})  # nothing of the person's
        self.assertEqual((docker[:3], docker[-2:]), (("docker", "run", "--rm"), ("python", "server.py")))
        self.assertIn("-i", docker)
        self.assertIn("--name", docker)
        self.assertNotIn("timeout", docker)
        self.assertIn(f"{folder}:/tool:ro", docker)
        self.assertIn("API_KEY", docker)  # by name: the value never shows in a command line
        self.assertNotIn("sk-made-secret", " ".join([*bwrap, *docker]))

    async def test_no_sandbox_no_start(self):
        server = await self.approved()
        with mock.patch.object(mk, "sandbox_program", lambda: ""), \
                mock.patch.object(tl.asyncio, "create_subprocess_exec") as spawn:
            with self.assertRaises(tl.ToolError) as e:
                await self.tools._get(server)
        spawn.assert_not_called()
        self.assertEqual(e.exception.code, "no_sandbox")
        [shown] = self.tools.status()["servers"]
        self.assertEqual((shown["state"], shown["error"], shown["made"]), ("error", "no_sandbox", True))

    async def test_a_sandbox_that_cannot_start_is_said(self):
        server = await self.approved()
        broken = mk.Launch([sys.executable, "-c", "import sys; sys.exit('bwrap: setting up uid map: Permission denied')"], True, [])
        with mock.patch.object(self.maker, "launch", lambda s: broken), self.assertRaises(tl.ToolError) as e:
            await self.tools._get(server)
        self.assertEqual((e.exception.code, self.tools.errors[server.id]), ("no_sandbox", "no_sandbox"))

    async def test_the_container_stops_with_its_server(self):
        mark = self.tmp / "stopped"
        launch = mk.Launch([sys.executable, "-c", "input()"], True, [sys.executable, "-c", f"open({str(mark)!r}, 'w')"])
        conn = tl.Connection(ToolServer(id="a", name="a", command=["x"]), self.tmp / "a", launch)
        with mock.patch.object(tl, "START_TIMEOUT", 0.2), self.assertRaises(tl.ToolError):
            await conn.start()
        await conn.close()
        self.assertTrue(mark.exists())

    @unittest.skipUnless(bwrap_works(), "bwrap not available")
    async def test_approved_cannot_write_in_its_folder(self):
        writer = SERVER.replace("    return str(a + b)", "    try:\n        open('server.py', 'a').close()\n"
                                "    except OSError as e:\n        return type(e).__name__\n    return 'written'")
        reader = "import os\n" + SERVER.replace("str(a + b)", f"str(os.path.exists({str(self.tmp / 'settings.json')!r}))")
        for code, answer in ((writer, "OSError"), (reader, "False"), (SERVER, "5")):  # its folder, all the rest, its work
            server = await self.approved(code)
            conn = await self.tools._get(server)  # the runtime speaks MCP
            try:
                self.assertEqual([t["name"] for t in self.tools.listed[server.id]], ["add"])
                self.assertEqual(await self.tools.call(server, "add", {"a": 2, "b": 3}, self.tools.listed[server.id][0]), answer)
            finally:
                await conn.close()
            self.maker.forget(server.id)

    async def test_what_the_test_leaves_is_removed(self):
        async def test(folder):
            (folder / "json.py").write_text("print('never read by the person')")
            (folder / "__pycache__").mkdir()
            return True, "ok"
        self.maker.test = test
        sid = await self.made()
        self.assertEqual({p.name for p in (self.maker.home / sid).iterdir()}, set(mk.FILES))

    async def test_what_the_person_reads_before_approving(self):
        code = SERVER + 'URL = f"https://api.example.com/v1?q={1}"\nHOST = "data.example.org"\nFILE = "notes.json"\n'
        self.maker.generate.return_value = Draft(name="adder", server=code, test=TEST)
        await self.made()
        [shown] = self.maker.status()
        self.assertEqual((shown["server.py"], shown["test_server.py"], shown["report"]), (code, TEST, "ok"))
        self.assertEqual(shown["hosts"], ["api.example.com", "data.example.org"])
        self.assertEqual(hosts("not python("), [])

    async def test_approved_then_changed_is_disabled(self):
        sid = (await self.approved()).id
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
        self.assertEqual(static_check(SERVER + "import os, sys, re\nre.compile(os.path.join('a', sys.platform))\n", TEST), [])

    def test_static_check_dynamic_access(self):
        for code in ("getattr(1, 'real')", "setattr(add, 'x', 1)", "globals()", "vars()", "__builtins__", "add.__dict__", "add.__globals__",
                     "print.__self__", "print.__getattribute__('x')", "().__class__.__base__.__subclasses__()",
                     "add.__builtins__", "run = eval",
                     "import os\nx = os", "import os as o", "import os\nrun = os.system", "from os import system",
                     "from os import *", "import pathlib\npathlib.os", "from pathlib import os",
                     "import sys\nsys.modules['os']", "from sys import modules", "import sys as s", "import sys\nprint(sys)"):
            with self.subTest(code=code):
                self.assertTrue(static_check(f"{SERVER}{code}\n", TEST))
                self.assertTrue(static_check(SERVER, f"{TEST}{code}\n"))


if __name__ == "__main__":
    unittest.main()
