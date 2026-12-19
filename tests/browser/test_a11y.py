"""Axe-core (WCAG 2.1 A and AA) on every page, at desk and phone width; the keyboard on the divider.

The axe build is the reference project's (tests/browser/vendor/axe.min.js, MPL-2.0, see axe.LICENSE)."""

from pathlib import Path

import pytest

AXE = Path(__file__).parent / "vendor" / "axe.min.js"
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]


@pytest.mark.parametrize("width", [1280, 360])
@pytest.mark.parametrize("path", ["/", "/settings", "/errors", "/offline"])
def test_axe_reports_no_violation(app, watched, path, width):
    w = watched(viewport={"width": width, "height": 800})
    w.page.goto(app.url + path, wait_until="networkidle")
    w.page.add_script_tag(path=str(AXE))
    result = w.page.evaluate("(tags) => axe.run(document, {runOnly: {type: 'tag', values: tags}})", TAGS)
    assert [(v["id"], [n["target"] for n in v["nodes"]]) for v in result["violations"]] == []


@pytest.mark.parametrize("path", ["/", "/settings"])
def test_a_360_pixel_screen_never_scrolls_sideways(app, watched, path):
    w = watched(viewport={"width": 360, "height": 800}, is_mobile=True, has_touch=True)
    w.page.goto(app.url + path, wait_until="networkidle")
    assert w.page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def test_the_divider_moves_with_the_keyboard_and_says_where_it_is(app, watched):
    w = watched(viewport={"width": 1280, "height": 800})
    w.page.goto(app.url + "/", wait_until="networkidle")
    grip = w.page.locator("#splitGrip")
    start = int(grip.get_attribute("aria-valuenow"))
    grip.focus()
    w.page.keyboard.press("ArrowLeft")  # the transcript grows, the stage's share shrinks
    assert int(grip.get_attribute("aria-valuenow")) < start
    w.page.keyboard.press("Home")
    assert int(grip.get_attribute("aria-valuenow")) == start
