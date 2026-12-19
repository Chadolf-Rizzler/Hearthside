"""Every page opens with no console error, no uncaught exception and no 4xx/5xx response."""

import pytest


@pytest.mark.parametrize("path", ["/", "/settings", "/errors", "/offline"])
def test_a_page_opens_cleanly(app, watched, path):
    w = watched()
    w.page.goto(app.url + path, wait_until="networkidle")
    w.page.wait_for_timeout(500)  # the setup steps after the texts
    assert w.problems == []


def test_the_welcome_page_leads_home(fresh_app, watched):
    """First launch: / goes to /welcome; Start saves the settings and opens her page."""
    w = watched()
    w.page.goto(fresh_app.url + "/", wait_until="networkidle")
    assert w.page.url == fresh_app.url + "/welcome"
    w.page.fill("#settings-form [name=user_name]", "Adam")
    with w.page.expect_navigation():
        w.page.click("#settings-form [type=submit]")
    assert w.page.url == fresh_app.url + "/"
    w.page.goto(fresh_app.url + "/", wait_until="networkidle")
    assert w.page.url == fresh_app.url + "/"  # no second welcome
    assert w.problems == []


def test_the_header_language_picker_translates_the_page(app, watched):
    w = watched()
    w.page.goto(app.url + "/", wait_until="networkidle")
    with w.page.expect_navigation():
        w.page.select_option("#navLang", "fr")
    w.page.wait_for_load_state("networkidle")
    assert w.page.get_attribute("html", "lang") == "fr"
    assert w.page.inner_text("#t-reminders") == "Rappels"
    assert w.page.input_value("#navLang") == "fr"
    nodes = w.page.locator("[data-i18n]")
    keys = [nodes.nth(i).get_attribute("data-i18n") for i in range(nodes.count())]
    untranslated = [k for i, k in enumerate(keys) if nodes.nth(i).inner_text().strip() == k]
    assert untranslated == []
    assert w.problems == []
