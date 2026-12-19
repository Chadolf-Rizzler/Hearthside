"""Browser tests: the real app (routes.create_app) on a temporary data folder, in a thread, with its HTTP client
answered by a fake model server; Chromium drives the real web/ folder.

Skipped when Playwright or its Chromium is missing: `uv run --no-sync playwright install chromium`."""

import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest

pytest.importorskip("playwright.sync_api")

import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from content.loader import Content  # noqa: E402
from routes import create_app  # noqa: E402

MODEL_URL = "http://model.test/v1"
REPLY = "Apples are lovely."


def fake_model(request: httpx.Request) -> httpx.Response:
    """An OpenAI-compatible server that streams REPLY; anything else (speech server, ...) is not there."""
    if request.url.path.endswith("/chat/completions"):
        chunk = {"choices": [{"delta": {"content": REPLY}}]}
        return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
                              headers={"content-type": "text/event-stream"})
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "fake"}]})
    raise httpx.ConnectError("not reachable in tests", request=request)


class Server:
    """One app on a free loopback port; `settings` None leaves the first launch (no settings.json)."""

    def __init__(self, root: Path, settings: dict | None):
        self.data = root / "data"
        self.data.mkdir(parents=True)
        if settings is not None:
            (self.data / "settings.json").write_text(json.dumps(settings))
        (root / "content").mkdir()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        http = httpx.AsyncClient(transport=httpx.MockTransport(fake_model))
        app = create_app(Content(root / "content"), self.port, self.data, http=http, watch_interval=0.2)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                                    timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> "Server":
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("the app did not start")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


ONBOARDED = {"user_name": "Adam", "roles": {"fast": {"url": MODEL_URL, "model": "fake"}}}


@pytest.fixture
def app(tmp_path):
    """The app as after the welcome page, with a model server set."""
    server = Server(tmp_path, ONBOARDED).start()
    yield server
    server.stop()


@pytest.fixture
def fresh_app(tmp_path):
    """The app at its first launch."""
    server = Server(tmp_path, None).start()
    yield server
    server.stop()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except Exception as error:  # noqa: BLE001 - the browser binary may be absent
            pytest.skip(f"chromium is not installed: {error}")
        yield instance
        instance.close()


class Watched:
    """A page that records what must never happen: console errors, uncaught exceptions, 4xx/5xx responses."""

    def __init__(self, browser, **context):
        self.context = browser.new_context(**context)
        self.page = self.context.new_page()
        self.problems: list[str] = []
        self.page.on("console", lambda m: self.problems.append(f"console {m.type}: {m.text}")
                     if m.type in ("error", "warning") else None)
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.on("response", lambda r: self.problems.append(f"HTTP {r.status} {r.request.method} {r.url}")
                     if r.status >= 400 else None)

    def close(self) -> None:
        self.context.close()


@pytest.fixture
def watched(browser):
    """watched() opens a fresh context; the test ends with `assert w.problems == []` where it matters."""
    opened: list[Watched] = []

    def open_(**context) -> Watched:
        opened.append(Watched(browser, **context))
        return opened[-1]

    yield open_
    for w in opened:
        w.close()
