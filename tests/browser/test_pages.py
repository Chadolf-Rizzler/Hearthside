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


def test_the_language_setting_translates_the_pages(app, watched):
    w = watched()
    w.page.goto(app.url + "/settings", wait_until="networkidle")
    with w.page.expect_navigation():
        w.page.select_option("#speech_language", "fr")
    w.page.wait_for_load_state("networkidle")
    assert w.page.get_attribute("html", "lang") == "fr"
    assert w.page.text_content("#settings-title") == "Réglages"  # the text, whatever case the template draws
    w.page.goto(app.url + "/", wait_until="networkidle")
    assert w.page.get_attribute("#chat-input", "placeholder") == "Écris-lui…"
    nodes = w.page.locator("[data-i18n]")
    keys = [nodes.nth(i).get_attribute("data-i18n") for i in range(nodes.count())]
    untranslated = [k for i, k in enumerate(keys) if nodes.nth(i).text_content().strip() == k]
    assert untranslated == []
    assert w.problems == []


@pytest.mark.parametrize("section", ["general", "modeles", "voix", "avatar", "documents", "outils", "telegram",
                                     "apparence"])
def test_each_settings_section_opens_from_its_address(app, watched, section):
    w = watched(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    w.page.goto(f"{app.url}/settings#{section}", wait_until="networkidle")
    assert w.page.is_visible(f"#{section} h2")
    assert w.page.locator(".hs-section:visible").count() == 1
    assert w.page.is_hidden("#sections")  # on a phone the list gives way to the section


def test_her_page_offers_only_the_scene_and_the_conversation(app, watched):
    w = watched(viewport={"width": 1440, "height": 900})
    w.page.goto(app.url + "/", wait_until="networkidle")
    controls = w.page.locator("button:visible, a:visible, input:visible, select:visible, textarea:visible")
    assert controls.count() <= 8  # bell, settings, the ⋯ menu, microphone, field, send (and the home link)
    assert w.page.locator("#scene-transcript").count() == 0
    w.page.hover("#scene")
    w.page.click("#scene-more")
    assert w.page.is_visible("#scene-recenter")
    w.page.keyboard.press("Escape")
    assert w.page.is_hidden("#scene-menu")
    assert w.problems == []


@pytest.mark.parametrize("width", [1440, 390])
def test_changing_settings_section_stays_at_the_top(app, watched, width):
    phone = width < 900
    w = watched(viewport={"width": width, "height": 600}, is_mobile=phone, has_touch=phone)
    w.page.goto(app.url + "/settings", wait_until="networkidle")
    for section in ["voix", "modeles", "telegram"]:
        if phone:
            w.page.goto(app.url + "/settings#sections")
        w.page.click(f'#sections a[href="#{section}"]')
        assert w.page.is_visible(f"#{section} h2")
        w.page.wait_for_timeout(100)  # the browser's jump to the #section comes after the click
        assert w.page.evaluate("scrollY") == 0
    assert w.problems == []
