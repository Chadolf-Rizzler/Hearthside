"""The reminders panel: the bell counts them, the panel adds them, Esc closes it and gives the focus back."""


def test_the_panel_adds_a_reminder_and_the_bell_counts_it(app, watched):
    w = watched(viewport={"width": 1280, "height": 800})
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    assert page.is_hidden("#reminders-count")
    page.click("#reminders-open")
    assert page.evaluate("document.activeElement.closest('#reminders') !== null")  # the focus moved into the panel
    page.fill("#reminder-text", "Call the dentist")
    page.fill("#reminder-due", "2099-01-05T10:00")
    page.click("#reminder-form [type=submit]")
    page.wait_for_selector("#reminder-list li")
    assert "Call the dentist" in page.inner_text("#reminder-list")
    assert page.inner_text("#reminders-count") == "1"
    assert "1" in page.get_attribute("#reminders-open", "aria-label")
    page.keyboard.press("Escape")
    page.wait_for_selector("#reminders:not([open])", state="attached")
    assert page.evaluate("document.activeElement.id") == "reminders-open"
    assert w.problems == []


def test_only_the_next_reminder_can_be_postponed_or_cancelled(app, watched):
    w = watched()
    page = w.page
    page.goto(app.url + "/", wait_until="networkidle")
    for text, due in [("First", "2099-01-05T10:00"), ("Second", "2099-02-05T10:00")]:
        page.evaluate("(b) => sendJSON('POST', '/api/reminders', b)", {"text": text, "due": due})
    page.click("#reminders-open")
    page.wait_for_function("() => document.querySelectorAll('#reminder-list li').length === 2")
    assert page.locator("#reminder-list li").nth(0).locator("button").count() >= 2
    assert page.locator("#reminder-list li").nth(1).locator("button").count() == 0
