"""My tools through the gateway: the page never calls the brain cross-origin, so the builder's routes are proxied
by web/status.py and web/control.py like the reminders' and the documents' — same header guard, same body ceiling.

The gateway modules are lifted by AST (importing web/control.py pulls in torch through voice.dialog, which the
offline suite does not have): the functions run for real, their globals are the small stubs below.
"""
from __future__ import annotations

import ast
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers

from tests._gateway_sources import SOURCE

ROOT = Path(__file__).resolve().parents[1]
SRC = SOURCE.read_text(encoding="utf-8")
_TREE = ast.parse(SRC)

ORIGIN = "http://127.0.0.1:53000"
URL = SimpleNamespace(scheme="http", netloc="127.0.0.1:53000")

_FUNCTIONS = {"_forward_control", "brain_mcp_builder", "mcp_builder_generate", "mcp_builder_save",
              "mcp_builder_check", "mcp_builder_approve", "mcp_builder_disable", "mcp_builder_delete"}
_CONSTANTS = {"_BUILDER_FIELDS", "_gate"}

_CHUNKS = []
for node in _TREE.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _FUNCTIONS:
        _CHUNKS.append(ast.get_source_segment(SRC, node))
    elif isinstance(node, ast.Assign) and any(getattr(target, "id", None) in _CONSTANTS for target in node.targets):
        _CHUNKS.append(ast.get_source_segment(SRC, node))

GATEWAY = {"json": __import__("json"), "asyncio": asyncio, "aiohttp": aiohttp, "HTTPException": HTTPException,
           "BRAIN_URL": "http://127.0.0.1:5202", "_dialog_sessions": [], "_session_busy": lambda session: False,
           "app_config": SimpleNamespace(persona_name=lambda: "Companion"), "SimpleNamespace": SimpleNamespace}
exec("\n\n\n".join(_CHUNKS), GATEWAY)   # the real _forward_control and the real route handlers


def route_of(name):
    """(method, path) from the handler's own @router decorator, which the AST lift leaves out of the segment."""
    for node in _TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            for decorator in node.decorator_list:
                match = re.search(r'router\.(get|post)\(\s*"([^"]+)"', ast.get_source_segment(SRC, decorator) or "")
                if match:
                    return match.group(1).upper(), match.group(2)
    raise AssertionError(f"{name} has no /api route")


class FakeResponse:
    def __init__(self, payload, code=200):
        self.payload, self.status = payload, code

    async def json(self):
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """The brain's side of the proxy: records every call and answers with the payload and status the test set."""

    calls = []
    reply = {"ok": True}
    status = 200

    def __init__(self, timeout=None):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        FakeSession.calls.append(("GET", url, dict(kwargs)))
        return FakeResponse(FakeSession.reply, FakeSession.status)

    def post(self, url, **kwargs):
        FakeSession.calls.append(("POST", url, dict(kwargs)))
        return FakeResponse(FakeSession.reply, FakeSession.status)


class FakeRequest:
    def __init__(self, payload, headers=None):
        self._body = GATEWAY["json"].dumps(payload).encode("utf-8")
        self.headers = Headers(headers or {})
        self.url = URL

    async def body(self):
        return self._body


def page_headers(action):
    return {"origin": ORIGIN, "x-hearthside-action": action, "content-type": "application/json"}


@pytest.fixture(autouse=True)
def fake_brain(monkeypatch):
    FakeSession.calls = []
    FakeSession.reply = {"ok": True}
    FakeSession.status = 200
    monkeypatch.setattr(aiohttp, "ClientSession", FakeSession)
    GATEWAY["_gate"].control_in_progress = False
    yield
    GATEWAY["_gate"].control_in_progress = False


def test_the_status_route_is_reachable_through_the_gateway():
    FakeSession.reply = {"ok": True, "servers": [{"name": "demo"}], "model_ready": False,
                         "servers_dir": "servers", "limits": {"description": 600}, "secret": "not forwarded"}
    body = asyncio.run(GATEWAY["brain_mcp_builder"]())
    assert set(body) == set(GATEWAY["_BUILDER_FIELDS"])
    assert body["servers"][0]["name"] == "demo"
    method, url, _kwargs = FakeSession.calls[0]
    assert method == "GET" and url.endswith("/api/mcp-builder")
    assert route_of("brain_mcp_builder") == ("GET", "/api/mcp-builder")


def test_every_write_is_a_proxied_route_with_its_own_action():
    cases = (
        ("mcp_builder_generate", "mcp-builder-generate", "/api/mcp-builder/generate"),
        ("mcp_builder_save", "mcp-builder-save", "/api/mcp-builder/save"),
        ("mcp_builder_approve", "mcp-builder-approve", "/api/mcp-builder/approve"),
        ("mcp_builder_disable", "mcp-builder-disable", "/api/mcp-builder/disable"),
        ("mcp_builder_delete", "mcp-builder-delete", "/api/mcp-builder/delete"),
    )
    for name, action, route in cases:
        FakeSession.calls = []
        FakeSession.reply = {"ok": True, "manifest": {"name": "demo"}, "status": {"servers": []}}
        asyncio.run(GATEWAY[name](FakeRequest({"name": "demo"}, page_headers(action))))
        method, url, kwargs = FakeSession.calls[0]
        assert method == "POST" and url.endswith(route), name
        assert kwargs["headers"] == {"X-Hearthside-Action": action}
        assert route_of(name) == ("POST", route)


def test_check_keeps_its_own_route_and_returns_the_report():
    FakeSession.reply = {"ok": True, "syntax": None, "warnings": [{"line": 3, "text": "w"}],
                         "tools": [{"name": "add"}], "error": None, "checked_at": 1.0}
    body = asyncio.run(GATEWAY["mcp_builder_check"](FakeRequest({"name": "demo"}, page_headers("mcp-builder-check"))))
    assert body["tools"] == [{"name": "add"}] and body["warnings"][0]["line"] == 3
    assert route_of("mcp_builder_check") == ("POST", "/api/mcp-builder/check")


def test_a_failed_check_is_answered_as_its_report_not_hidden_behind_a_503():
    """ok:false with a reason is a real answer: the page must see the check's own error (QA finding c)."""
    FakeSession.reply = {"ok": False, "syntax": None, "warnings": [], "tools": [],
                         "error": "FileNotFoundError: 'envs/app/bin/python'", "checked_at": 1.0}
    body = asyncio.run(GATEWAY["mcp_builder_check"](FakeRequest({"name": "demo"}, page_headers("mcp-builder-check"))))
    assert body["ok"] is False and "FileNotFoundError" in body["error"]


def test_a_brain_refusal_keeps_its_own_message_and_status():
    FakeSession.reply = {"ok": False, "error": "The check did not pass: it did not answer within 20 s."}
    with pytest.raises(HTTPException) as refused:
        asyncio.run(GATEWAY["mcp_builder_approve"](FakeRequest({"name": "demo"},
                                                             page_headers("mcp-builder-approve"))))
    assert refused.value.status_code == 502
    assert "did not answer within 20 s" in refused.value.detail


def test_a_brain_status_is_passed_through_with_its_message():
    FakeSession.status = 503
    FakeSession.reply = {"ok": False, "error": "the tool layer is not running"}
    with pytest.raises(HTTPException) as refused:
        asyncio.run(GATEWAY["mcp_builder_approve"](FakeRequest({"name": "demo"},
                                                             page_headers("mcp-builder-approve"))))
    assert refused.value.status_code == 503 and refused.value.detail == "the tool layer is not running"


def test_an_unconfirmed_answer_stays_a_503():
    FakeSession.reply = {"something": "else"}
    with pytest.raises(HTTPException) as refused:
        asyncio.run(GATEWAY["mcp_builder_approve"](FakeRequest({"name": "demo"},
                                                             page_headers("mcp-builder-approve"))))
    assert refused.value.status_code == 503


def test_generate_forwards_only_the_whitelisted_fields():
    FakeSession.reply = {"ok": True, "manifest": {"name": "demo"}, "status": {"servers": []}, "extra": "dropped"}
    body = asyncio.run(GATEWAY["mcp_builder_generate"](
        FakeRequest({"name": "demo", "description": "add numbers"}, page_headers("mcp-builder-generate"))))
    assert body == {"ok": True, "manifest": {"name": "demo"}, "status": {"servers": []}}


def test_a_write_without_the_pages_header_is_refused():
    with pytest.raises(HTTPException) as refused:
        asyncio.run(GATEWAY["mcp_builder_approve"](FakeRequest({"name": "demo"},
                                                             {"content-type": "application/json"})))
    assert refused.value.status_code == 403
    assert FakeSession.calls == []


def test_a_body_over_the_route_ceiling_is_refused():
    payload = {"name": "demo", "files": {"server.py": "x" * 300_000}}
    with pytest.raises(HTTPException) as refused:
        asyncio.run(GATEWAY["mcp_builder_save"](FakeRequest(payload, page_headers("mcp-builder-save"))))
    assert refused.value.status_code == 400 and "large" in refused.value.detail
    assert FakeSession.calls == []


def test_builder_js_only_calls_routes_the_gateway_serves():
    urls = set(re.findall(r'"(/api/mcp-builder[^"]*)"', (ROOT / "web/static/js/use/builder.js").read_text()))
    served = {route_of(name)[1] for name in _FUNCTIONS if name.startswith(("brain_mcp_builder", "mcp_builder_"))}
    assert urls and urls <= served, sorted(urls - served)
