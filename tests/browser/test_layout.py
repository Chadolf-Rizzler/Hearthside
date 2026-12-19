"""Her page's handle between the scene and the conversation, and the scene's background."""

import json

import httpx
import pytest

from conftest import ONBOARDED, Server


@pytest.mark.parametrize(("width", "grow"), [(1440, "ArrowLeft"), (390, "ArrowUp")])
def test_the_handle_resizes_the_conversation_and_is_kept(app, watched, width, grow):
    w = watched(viewport={"width": width, "height": 844}, is_mobile=width < 900, has_touch=width < 900)
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    side = "width" if width >= 900 else "height"
    before = page.locator("#talk").bounding_box()[side]
    start = int(page.get_attribute("#talk-grip", "aria-valuenow"))
    page.focus("#talk-grip")
    for _ in range(3):
        page.keyboard.press(grow)
    assert page.locator("#talk").bounding_box()[side] == pytest.approx(before + 60, abs=2)
    assert int(page.get_attribute("#talk-grip", "aria-valuenow")) > start
    page.reload(wait_until="networkidle")
    assert page.locator("#talk").bounding_box()[side] == pytest.approx(before + 60, abs=2)  # kept in this browser
    page.focus("#talk-grip")
    page.keyboard.press("Home")
    assert page.locator("#talk").bounding_box()[side] == pytest.approx(before, abs=2)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
    assert w.problems == []


def test_a_dropped_background_is_kept_then_removed(app, watched):
    w = watched()
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    status = page.evaluate("""async (b64) => (await fetch('/api/background?name=sky.png',
        { method: 'PUT', body: Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)) })).status""", png)
    assert status == 200
    assert (app.data / "background.png").is_file()
    page.reload(wait_until="networkidle")
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--background-image')").startswith("url(")
    assert page.evaluate("fetch('/api/background', { method: 'DELETE' }).then((r) => r.status)") == 200
    assert page.evaluate("fetch('/api/background').then((r) => r.status)") == 204
    assert not list(app.data.glob("background.*"))
    assert w.problems == []


def test_older_settings_are_read_without_the_removed_fields(tmp_path):
    """style, ui_language and relationship are gone: a file that still has them is read, not quarantined."""
    server = Server(tmp_path, {**ONBOARDED, "style": "default", "ui_language": "fr", "relationship": "default",
                               "telegram": {"daily_cap": 7}}).start()
    try:
        s = httpx.get(server.url + "/api/settings").json()
        assert s["user_name"] == "Adam" and "style" not in s and "ui_language" not in s and "relationship" not in s
        # the page no longer sends Telegram's limits: a save keeps the ones on file
        assert httpx.put(server.url + "/api/telegram", json={"enabled": False, "allowed": []}).status_code == 200
        assert json.loads((server.data / "settings.json").read_text())["telegram"]["daily_cap"] == 7
        assert httpx.get(server.url + "/api/relationship").status_code in (404, 405)
        assert httpx.get(server.url + "/api/style").status_code in (404, 405)
        # Live2D's runtime ships with the app: nobody has to drop it in any more
        assert httpx.get(server.url + "/static/vendor/live2d/live2dcubismcore-25ae938.min.js").status_code == 200
        assert httpx.get(server.url + "/api/live2d/core").status_code in (404, 405)
    finally:
        server.stop()


def test_full_screen_opens_the_conversation_as_a_panel(app, watched):
    w = watched(viewport={"width": 1440, "height": 900})
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    assert not page.is_visible("#scene-log")  # only in full screen
    page.hover("#scene")
    page.click("#scene-more")
    page.click("#scene-fullscreen")
    page.wait_for_function("document.fullscreenElement?.id === 'home'")
    assert page.is_visible("#scene-log") and not page.is_visible("#talk")
    page.click("#scene-log")
    assert page.is_visible("#talk") and page.get_attribute("#scene-log", "aria-expanded") == "true"
    assert page.evaluate("document.activeElement.id") == "chat-input"
    page.screenshot(path=str(app.data / "fullscreen.png"))
    page.click("#scene-log")
    assert not page.is_visible("#talk")
    page.evaluate("document.exitFullscreen()")
    page.wait_for_function("!document.fullscreenElement")
    assert page.is_visible("#talk") and not page.is_visible("#scene-log")
    assert w.problems == []
