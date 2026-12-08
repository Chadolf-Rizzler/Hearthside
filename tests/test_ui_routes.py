"""Every /api/… and /ws/… URL her pages call is a route the server really answers: URLs read out of the pages
and their scripts are checked against the brain's Flask and the gateway's FastAPI route tables."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "web" / "static"

# the packages whose modules can register a Flask route on the brain
_BRAIN_PACKAGES = ("brain", "tools", "memory")
# the brain's Flask routes: @app.route, @live.app.route, @ctx.app.route, methods listed or not
_FLASK = re.compile(r'(?m)^\s*@[\w.]+\.route\(\s*(["\'])(?P<path>[^"\']+)\1'
                    r'(?:\s*,\s*methods\s*=\s*\[(?P<methods>[^\]]*)\])?\s*\)')
# the gateway's FastAPI routes: @router.get, @router.post, @router.websocket
_FASTAPI = re.compile(r'(?m)^\s*@router\.(get|post|put|patch|delete|websocket)\(\s*'
                      r'(["\'])(?P<path>[^"\']+)\2')
# the routers web/__main__.py actually mounts on the gateway app
_INCLUDED = re.compile(r"for\s+\w+\s+in\s+\(([^)]*)\)\s*:\s*\n\s*app\.include_router")
# a page URL literal: a quote right before /api/ or /ws/, so comments and stray quotes never pair up
_URL_START = re.compile(r'(["\'`])(?=/api/|/ws/)')
_PARAM = re.compile(r"\$\{[^}]*\}")
_PLUS = re.compile(r"\s*\+\s*")
# a direct call whose first argument is the URL: the method is readable from its name
_CALLERS = re.compile(r"(getJSON|postAction|fetch|new\s+WebSocket|WebSocket)\s*\(")


def _segments(path):
    """A URL or a route as segments; every parameter (Flask, FastAPI or the page's own) is one wildcard."""
    path = path.split("?", 1)[0].strip()
    return ["*" if p.startswith(("<", "{", ":")) or p.endswith(">") else p
            for p in path.strip("/").split("/") if p]


def _same(url, route):
    a, b = _segments(url), _segments(route)
    return len(a) == len(b) and all(x == "*" or y == "*" or x == y for x, y in zip(a, b, strict=False))


def _brain_routes():
    """Path -> methods for every route the brain registers, from the modules of brain/, tools/ and memory/."""
    routes = []
    for package in _BRAIN_PACKAGES:
        for path in sorted((ROOT / package).glob("*.py")):
            for match in _FLASK.finditer(path.read_text(encoding="utf-8")):
                listed = set(re.findall(r'["\'](\w+)["\']', match.group("methods") or ""))
                routes.append((match.group("path"), listed or {"GET"}))
    return routes


# the module each mounted router lives in
_ROUTER_FILES = {"pages": "web/pages.py", "asr": "voice/asr.py", "adapter": "voice/adapter.py", "control": "web/control.py",
                 "status": "web/status.py", "avatar": "web/avatar.py"}


def _speech_routes():
    """Path -> methods for every route the gateway serves, from the routers web/__main__.py mounts."""
    api = (ROOT / "web" / "__main__.py").read_text(encoding="utf-8")
    mounted = re.findall(r"\w+", _INCLUDED.search(api).group(1))
    routes = []
    for name in mounted:
        path = ROOT / _ROUTER_FILES[name]
        for match in _FASTAPI.finditer(path.read_text(encoding="utf-8")):
            verb = match.group(1)
            routes.append((match.group("path"), {"WS" if verb == "websocket" else verb.upper()}))
    return routes


def _term(text, pos):
    """Where the expression at pos ends: at its own top-level +, ; or closing bracket."""
    depth = 0
    while pos < len(text):
        char = text[pos]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                return pos
            depth -= 1
        elif char in "+;\n" and depth == 0:
            return pos
        pos += 1
    return pos


def _close(text, pos):
    """Where the literal opened at pos ends (one past its quote), or None if it is never closed."""
    quote, i = text[pos], pos + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            return i + 1
        if text[i] == "\n" and quote != "`":
            return None
        i += 1
    return None


def _joined(text, pos, body):
    """A URL literal continued with +: a string literal continues it, an expression is one wildcard."""
    pieces = [body]
    while True:
        plus = _PLUS.match(text, pos)
        if not plus:
            return "".join(pieces)
        pos = plus.end()
        end = _close(text, pos) if pos < len(text) and text[pos] in "\"'`" else None
        if end is None:
            pieces.append("{}")             # encodeURIComponent(id), location.host, …
            pos = _term(text, pos)
            continue
        piece = text[pos + 1:end - 1]
        pieces.append(_PARAM.sub("{}", piece) if text[pos] == "`" else piece)
        pos = end


def _method(text, start, end, url):
    """The HTTP method the call site shows, or None when the call keeps it out of sight."""
    call = None
    for match in _CALLERS.finditer(text, max(0, start - 240), start):
        if not text[match.end():start].strip():
            call = match
    if call is None:
        return "WS" if url.startswith("/ws/") else None
    name = call.group(1)
    if name == "postAction":
        return "POST"
    if name == "getJSON":
        return "GET"
    if "WebSocket" in name:
        return "WS"
    stop = text.find(");", end)                     # fetch: GET unless this call's options say otherwise
    option = re.search(r'method:\s*["\'](\w+)["\']', text[end:stop if stop > end else end + 400])
    return option.group(1).upper() if option else "GET"


def _page_urls(text):
    """Every /api/… and /ws/… URL one page file names, with its method when the call site shows it."""
    for match in _URL_START.finditer(text):
        end = _close(text, match.start())
        if end is None:
            continue
        body = text[match.start() + 1:end - 1]
        if match.group(1) == "`":
            body = _PARAM.sub("{}", body)
        yield _joined(text, end, body), _method(text, match.start(), end, body)


class UiRouteTests(unittest.TestCase):
    def test_every_page_url_is_a_registered_route(self):
        routes = _brain_routes() + _speech_routes()
        self.assertTrue(routes, "the route tables are built from the source")
        wrong = []
        for file in sorted(list(UI.glob("*.html")) + list(UI.rglob("*.js"))):
            if file.name == "flow-data.js":          # the harness map describes routes in prose
                continue
            for url, method in _page_urls(file.read_text(encoding="utf-8")):
                where = file.relative_to(ROOT)
                found = [(path, methods) for path, methods in routes if _same(url, path)]
                if not found:
                    wrong.append(f"{where}: {url} is not a registered route")
                elif method and not any(method in methods for _, methods in found):
                    wrong.append(f"{where}: {url} is not a {method} route ({found[0][1]})")
        self.assertEqual(wrong, [], "\n" + "\n".join(wrong))


if __name__ == "__main__":
    unittest.main()
