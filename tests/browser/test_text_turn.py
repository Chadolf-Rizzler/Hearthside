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
    w.page.on("dialog", lambda d: d.accept())
    w.page.click("#chat-clear")
    w.page.wait_for_function("() => !document.getElementById('messages').innerText.includes('Remember this.')")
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
    assert w.problems == []
