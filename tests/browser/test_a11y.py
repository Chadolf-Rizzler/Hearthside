"""Axe-core (WCAG 2.1 A and AA) on every page, at desk and phone width and in each shipped template; no page scrolls
sideways at 390 or 1440 pixels.

The axe build is the reference project's (tests/browser/vendor/axe.min.js, MPL-2.0, see axe.LICENSE)."""

from pathlib import Path

import pytest

AXE = Path(__file__).parent / "vendor" / "axe.min.js"
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]
TEMPLATES = ["console", "game", "zen"]


def opened(watched, url, width, template="console", height=800):
    w = watched(viewport={"width": width, "height": height}, is_mobile=width < 900, has_touch=width < 900)
    w.context.add_init_script(f"localStorage.setItem('hearthside-template', '{template}')")
    w.page.goto(url, wait_until="networkidle")
    w.page.wait_for_timeout(300)  # the setup steps after the texts
    return w


def violations(page):
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("(tags) => axe.run(document, {runOnly: {type: 'tag', values: tags}})", TAGS)
    return [(v["id"], [n["target"] for n in v["nodes"]]) for v in result["violations"]]


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("width", [1280, 360])
@pytest.mark.parametrize("path", ["/", "/settings", "/settings#avatar", "/errors", "/offline"])
def test_axe_reports_no_violation(app, watched, path, width, template):
    w = opened(watched, app.url + path, width, template)
    assert violations(w.page) == []


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("width", [1280, 360])
def test_axe_reports_no_violation_with_the_reminders_open(app, watched, width, template):
    w = opened(watched, app.url + "/", width, template)
    w.page.click("#reminders-open")
    w.page.wait_for_selector("#reminders[open]")
    w.page.wait_for_timeout(400)  # past the sliding-in, which starts transparent
    assert violations(w.page) == []


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("path", ["/", "/settings", "/settings#voix", "/errors", "/offline"])
def test_no_page_scrolls_sideways(app, watched, path, width, template):
    w = opened(watched, app.url + path, width, template, height=844 if width == 390 else 900)
    assert w.page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


@pytest.mark.parametrize("width", [390, 1440])
def test_the_welcome_page_does_not_scroll_sideways(fresh_app, watched, width):
    w = opened(watched, fresh_app.url + "/welcome", width)
    assert w.page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


@pytest.mark.parametrize("width", [360, 390])
def test_on_a_phone_nothing_on_her_page_overlaps(app, watched, width):
    """The header, the scene, the thread and the field are stacked, each inside the screen."""
    w = opened(watched, app.url + "/", width, height=844)
    boxes = w.page.evaluate("""() => ['.hs-head', '#scene', '#thread', '#chat-form'].map((s) => {
        const r = document.querySelector(s).getBoundingClientRect(); return [r.top, r.bottom, r.left, r.right]; })""")
    for (_, bottom, *_), (top, *_) in zip(boxes, boxes[1:]):
        assert bottom <= top + 1
    assert all(left >= 0 and right <= width for *_, left, right in boxes)
    assert boxes[-1][1] <= 844
