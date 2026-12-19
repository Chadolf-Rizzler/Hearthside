"""A typed turn against the real chat route, with a scripted model server."""

from conftest import REPLY


def ask(page, text):
    page.fill("#chat-input", text)
    page.press("#chat-input", "Enter")


def test_a_typed_message_gets_her_answer(app, watched):
    w = watched()
    w.page.goto(app.url + "/", wait_until="networkidle")
    ask(w.page, "I bought apples at the market.")
    w.page.wait_for_selector("#messages .chat-line.her", timeout=15000)
    w.page.wait_for_function("(r) => document.getElementById('messages').innerText.includes(r)", arg=REPLY, timeout=15000)
    assert "I bought apples at the market." in w.page.inner_text("#messages .chat-line.you")
    assert w.problems == []


def test_the_conversation_survives_a_reload_and_can_be_cleared(app, watched):
    w = watched()
    w.page.goto(app.url + "/", wait_until="networkidle")
    ask(w.page, "Remember this.")
    w.page.wait_for_function("(r) => document.getElementById('messages').innerText.includes(r)", arg=REPLY, timeout=15000)
    w.page.reload(wait_until="networkidle")
    assert "Remember this." in w.page.inner_text("#messages")
    w.page.goto(app.url + "/settings#general", wait_until="networkidle")  # erased from the settings
    w.page.on("dialog", lambda d: d.accept())
    w.page.click("#chat-clear")
    w.page.wait_for_selector("#chat-clear-status:has-text('erased')")
    w.page.goto(app.url + "/", wait_until="networkidle")
    assert "Remember this." not in w.page.inner_text("#messages")
    assert w.problems == []


def test_her_bubbles_sit_left_and_yours_right(app, watched):
    w = watched(viewport={"width": 1440, "height": 900})
    w.context.add_init_script("localStorage.setItem('hearthside-template', 'game')")  # Console draws a log, not bubbles
    w.page.goto(app.url + "/", wait_until="networkidle")
    ask(w.page, "Hello")
    w.page.wait_for_function("(r) => document.getElementById('messages').innerText.includes(r)", arg=REPLY, timeout=15000)
    you = w.page.locator("#messages .chat-line.you").bounding_box()
    her = w.page.locator("#messages .chat-line.her").bounding_box()
    assert her["x"] < you["x"]
    assert w.page.get_attribute("#chat-send", "aria-label") == "Send"  # the stop button is back to send
    assert w.problems == []


def test_without_a_model_server_the_page_says_so(fresh_app, watched):
    """No model set (the welcome page skipped): the turn ends on an explanation, not an error in the console."""
    w = watched()
    w.page.goto(fresh_app.url + "/welcome", wait_until="networkidle")
    with w.page.expect_navigation():
        w.page.click("#skip")
    ask(w.page, "Hello?")
    w.page.wait_for_function(  # "No model server or model is set. Open the settings."
        "() => document.querySelector('#messages .chat-line.her')?.innerText.toLowerCase().includes('settings')",
        timeout=15000)
    # the banner says it too, with a link to the section that fixes it
    assert w.page.get_attribute("#banner a[href='/settings#modeles']", "href") == "/settings#modeles"
    assert w.problems == []
