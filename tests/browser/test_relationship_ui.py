"""The relationship level: on her page only the news of a new level; the settings section does the rest."""


def test_her_page_has_no_badge_but_tells_a_new_level(app, watched):
    w = watched()
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    assert page.locator("#bond, #bond-badge").count() == 0
    page.evaluate("fetch('/api/relationship').then((r) => r.json()).then((d) => turnHandler(null)({...d, type: 'relationship'}))")
    page.wait_for_selector("#toast.show")
    assert page.inner_text("#toast") == "New level: Stranger"
    assert w.problems == []


def test_the_settings_section_fixes_pauses_and_disables(app, watched):
    w = watched()
    page = w.page
    page.goto(app.url + "/settings#relation", wait_until="networkidle")
    page.wait_for_function("() => document.getElementById('bond-explain').innerText.includes('Stranger')")
    page.select_option("#bond-fixed", label="Acquaintance")
    page.wait_for_function("() => document.getElementById('bond-explain').innerText.includes('Acquaintance.')")
    page.check("#bond-paused")
    page.wait_for_function("() => document.getElementById('bond-paused').checked")
    page.uncheck("#bond-enabled")
    page.wait_for_function("() => !document.getElementById('bond-enabled').checked")
    assert w.problems == []
