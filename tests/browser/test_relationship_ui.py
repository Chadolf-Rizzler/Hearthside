"""The relationship level in the page: the stage's badge and the settings section."""


def test_the_badge_names_the_level_and_the_next_one(app, watched):
    w = watched()
    w.page.goto(app.url + "/", wait_until="networkidle")
    w.page.wait_for_selector("#bond:not([hidden])")
    assert w.page.inner_text("#bond-badge") == "Stranger"
    assert "Acquaintance" in w.page.inner_text("#bond-next")
    assert w.problems == []


def test_the_settings_section_fixes_pauses_and_disables(app, watched):
    w = watched()
    page = w.page
    page.goto(app.url + "/settings", wait_until="networkidle")
    page.wait_for_function("() => document.getElementById('bond-explain').innerText.includes('Stranger')")
    page.select_option("#bond-fixed", label="Acquaintance")
    page.wait_for_function("() => document.getElementById('bond-explain').innerText.includes('Acquaintance.')")
    page.check("#bond-paused", force=True)
    page.wait_for_function("() => document.getElementById('bond-paused').checked")
    page.uncheck("#bond-enabled", force=True)
    page.goto(app.url + "/", wait_until="networkidle")
    assert page.is_hidden("#bond")  # switched off: no badge on her page
    assert w.problems == []
