"""A second tab takes the dialog over instead of being refused.

The QA run's behaviour ("Hearthside is open in another tab", the second tab refused) is gone: the newest tab wins,
the older one is told (`{"type": "evicted", "reason": "other_tab"}`), closed with code 4001, and its own handler
cleans up. A reload of the same tab (same sessionStorage tab id) is not an eviction: no message the page would show.
The gateway is lifted by AST because importing web/control.py pulls in torch through voice.dialog.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace

from tests._gateway_sources import SOURCE

ROOT = Path(__file__).resolve().parents[1]
SRC = SOURCE.read_text(encoding="utf-8")
TREE = ast.parse(SRC)

_NAMES = {"_gate", "_dialog_refusal", "_evict", "ws_dialog"}
_CHUNKS = []
for node in TREE.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _NAMES:
        _CHUNKS.append(ast.get_source_segment(SRC, node))
    elif isinstance(node, ast.Assign) and any(getattr(t, "id", None) in ("_gate", "_admission")
                                                for t in node.targets):
        _CHUNKS.append(ast.get_source_segment(SRC, node))


class FakeWS:
    """One page's WebSocket: records what the server sends, and blocks in receive() until it is closed."""

    def __init__(self, tab=""):
        self.query_params = {"tab": tab} if tab else {}
        self.client = SimpleNamespace(host="127.0.0.1", port=41000)
        self.sent = []
        self.closed = None
        self.accepted = False
        self._wake = asyncio.Event()

    async def accept(self):
        self.accepted = True

    async def send_json(self, obj):
        self.sent.append(obj)

    async def close(self, code=1000):
        if self.closed is None:
            self.closed = code
        self._wake.set()

    async def receive(self):
        await self._wake.wait()
        return {"type": "websocket.disconnect"}


class FakeSession:
    def __init__(self, ws, tag):
        self.ws, self.tag = ws, tag

    async def _send(self, obj):
        self.ws.sent.append(obj)


def gateway():
    """The lifted gateway namespace, fresh per test: _start_session/_end_session are the small fakes below."""
    sessions, counter = {}, {"n": 0}

    async def start(ws):
        counter["n"] += 1
        session = FakeSession(ws, f"s{counter['n']}")
        sessions[session.tag] = session
        await ws.send_json({"type": "ready", "sample_rate": 16000})
        return session

    async def end(session):
        sessions.pop(session.tag, None)

    async def never(session, msg):
        return False

    namespace = {"SimpleNamespace": SimpleNamespace, "asyncio": asyncio, "logger": logging.getLogger("test"),
                 "WebSocketDisconnect": type("WebSocketDisconnect", (Exception,), {}), "json": json,
                 "_dialog_sessions": set(sessions.values()), "_session_busy": lambda session: False,
                 "_start_session": start, "_end_session": end, "_refuse_during_control": never,
                 "_handle_page_message": lambda session, msg: asyncio.sleep(0)}
    exec("\n\n\n".join(_CHUNKS), namespace)
    return namespace


async def open_first(namespace, ws):
    task = asyncio.create_task(namespace["ws_dialog"](ws))
    for _ in range(20):
        await asyncio.sleep(0)
        if namespace["_gate"].dialog is not None:
            return task
    raise AssertionError("the first dialog was never admitted")


async def takeover(first_tab, second_tab):
    namespace = gateway()
    ws1 = FakeWS(first_tab)
    t1 = await open_first(namespace, ws1)
    first = namespace["_gate"].dialog

    ws2 = FakeWS(second_tab)
    t2 = asyncio.create_task(namespace["ws_dialog"](ws2))
    for _ in range(20):
        await asyncio.sleep(0)
        if namespace["_gate"].dialog is not None and namespace["_gate"].dialog is not first:
            break
    second = namespace["_gate"].dialog
    assert second is not None and second is not first, "the newest tab did not take the dialog"

    await asyncio.sleep(0)                  # let the evicted tab's handler finish its cleanup
    t1.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await t1
    # the evicted handler must never clear the gate of the tab that now owns the dialog
    assert namespace["_gate"].dialog is second
    t2.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await t2
    return namespace, ws1, ws2


def test_a_second_tab_takes_the_dialog_and_the_old_one_is_told():
    namespace, old, new = asyncio.run(takeover("tab-a", "tab-b"))
    assert old.accepted and old.closed == 4001
    assert {"type": "evicted", "reason": "other_tab"} in old.sent
    assert new.sent[0]["type"] == "ready"
    assert namespace["_dialog_refusal"]() == ""       # a live dialog is no longer a reason to refuse


def test_a_reload_of_the_same_tab_is_closed_silently_not_shown_as_an_eviction():
    _namespace, old, new = asyncio.run(takeover("same-tab", "same-tab"))
    assert old.closed == 4001
    assert {"type": "evicted", "reason": "reload"} in old.sent   # the page reloaded: nothing to show
    assert new.sent[0]["type"] == "ready"


def test_a_control_in_progress_is_still_refused():
    namespace = gateway()
    namespace["_gate"].control_in_progress = True
    assert "service control is in progress" in namespace["_dialog_refusal"]()


def test_the_refusal_message_for_a_second_tab_is_gone():
    assert "open in another tab" not in (ROOT / "web" / "control.py").read_text(encoding="utf-8")


def test_the_page_sends_its_tab_id_and_never_reconnects_after_eviction():
    """The page half: a stable per-tab id (sessionStorage survives a reload) and the evicted branch."""
    script = (ROOT / "web" / "static" / "js" / "use" / "socket.js").read_text(encoding="utf-8")
    assert 'sessionStorage.getItem(TAB_KEY)' in script
    assert '"?tab="' in script and "encodeURIComponent(id)" in script
    assert 'msg.type === "evicted"' in script
    assert "use.power.evicted" in script
    evicted_branch = script.split('if (evicted) {', 1)[1].split("return;", 1)[0]
    assert "setPowerUI(\"Offline\"" in evicted_branch
    assert "setTimeout(connect" not in evicted_branch       # no ping-pong between two tabs
