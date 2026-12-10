"""Text her (Telegram), offline: allowlist and default deny, the contract's text, splitting, the Telethon login,
config reload, backoff, and the one brain change a text turn needs (it must still reach memory)."""
import json
import os
import threading

import pytest

from brain import turn as brain_turn
from hearthside import config as her_config
from messengers import config, text
from messengers.brain import BrainError
from messengers.service import MessengerService
from messengers.telegram.adapter import MESSAGES, TelegramChannel, backoff_delay
from messengers.telegram.user import TelegramError, _translate
from tests._telegram_fake import FakeBrain, FakeTelegram

BOT_TOKEN = "123456789:AAHfake-token-value-for-tests-01"
SESSION = "1BVtsOKfake-session-value-for-tests"
CREDENTIALS = {"api_id": 12345, "api_hash": "0123456789abcdef0123456789abcdef", "session": SESSION}


def settings(**telegram):
    """A configured telegram document with one allowed id (7) unless a test says otherwise."""
    values = {"enabled": True, "allowed_user_ids": [7], "messages_per_minute": 10}
    values.update(telegram)
    doc = config.normalize({"enabled": True, "telegram": values})
    doc["credentials"] = dict(CREDENTIALS)
    return doc


def update(user_id=7, content="Hello", chat_type="private", **message):
    body = {"message_id": 1, "date": 0, "chat": {"id": user_id, "type": chat_type},
            "from": {"id": user_id, "is_bot": False}}
    if content is not None:
        body["text"] = content
    body.update(message)
    return {"update_id": 1, "message": body}


def channel(doc=None, brain=None, api=None, **kwargs):
    doc = doc or settings()
    api = api or FakeTelegram()
    return TelegramChannel(lambda: doc, brain or FakeBrain(), api_factory=lambda *credentials: api,
                           log=lambda *_: None, **kwargs), api


# ── default deny and what may reach her at all ──
def test_an_empty_allowlist_lets_nobody_through():
    doc = settings(allowed_user_ids=[])
    channel_, api = channel(doc)
    assert channel_.handle_update(update()) == "denied"
    assert api.sent == []


def test_a_stranger_is_ignored_silently():
    brain = FakeBrain()
    channel_, api = channel(brain=brain)
    assert channel_.handle_update(update(user_id=8)) == "denied"
    assert api.sent == [] and brain.asked == []


@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
def test_only_private_chats_are_read(chat_type):
    brain = FakeBrain()
    channel_, api = channel(brain=brain)
    assert channel_.handle_update(update(chat_type=chat_type)) == "group"
    assert brain.asked == [] and api.sent == []


def test_bots_forwards_and_edited_messages_are_ignored():
    brain = FakeBrain()
    channel_, api = channel(brain=brain)
    assert channel_.handle_update({"update_id": 1, "message": {
        "chat": {"id": 7, "type": "private"}, "from": {"id": 7, "is_bot": True}, "text": "hi"}}) == "bot"
    assert channel_.handle_update(update(forward_origin={"type": "user"})) == "forward"
    assert channel_.handle_update(update(via_bot={"id": 3})) == "forward"
    assert channel_.handle_update({"update_id": 2, "edited_message": {"text": "hi"}}) == "ignored"
    assert brain.asked == [] and api.sent == []


def test_an_allowed_text_message_is_one_turn_of_the_same_conversation():
    brain = FakeBrain()
    channel_, api = channel(brain=brain)
    assert channel_.handle_update(update(content="  Hello  ")) == "handled"
    assert brain.asked == ["Hello"]
    assert api.typing == [7]
    assert [row["text"] for row in api.sent] == ["Hello there."]
    assert api.sent[0]["chat_id"] == 7


def test_non_text_content_gets_one_polite_reply():
    brain = FakeBrain()
    channel_, api = channel(brain=brain)
    assert channel_.handle_update(update(content=None, voice={"file_id": "x"})) == "non-text"
    assert api.sent == [{"chat_id": 7, "text": MESSAGES["non_text"], "silent": False}]
    assert brain.asked == []


def test_a_too_long_message_is_refused_not_truncated():
    brain = FakeBrain()
    channel_, api = channel(settings(max_message_chars=100), brain=brain)
    assert channel_.handle_update(update(content="x" * 101)) == "too-long"
    assert MESSAGES["too_long"].split("{")[0] in api.sent[0]["text"]
    assert brain.asked == []


def test_the_per_user_rate_limit_drops_the_extra_messages():
    brain = FakeBrain()
    channel_, api = channel(settings(messages_per_minute=2), brain=brain)
    results = [channel_.handle_update(update()) for _ in range(3)]
    assert results == ["handled", "handled", "rate-limited"]
    assert brain.asked == ["Hello", "Hello"]
    assert api.sent[-1]["text"] == MESSAGES["rate_limited"]


def test_a_brain_that_is_down_answers_once_instead_of_crashing():
    channel_, api = channel(brain=FakeBrain(error=BrainError("the brain is not answering at http://127.0.0.1:5202")))
    assert channel_.handle_update(update()) == "handled"
    assert api.sent == [{"chat_id": 7, "text": MESSAGES["offline"], "silent": False}]
    assert "not answering" in channel_.status()["last_error"]


# ── her reply, and Telegram's limits ──
def test_the_contract_loses_its_tags_and_keeps_the_speech():
    assert text.reply_text('[casual_happy]"Hey there." [[SFX:Laugh]]') == "Hey there."
    assert text.reply_text("", None, '[[SAY]]"One. Two."\n[[THINK]]a private thought') == "One. Two."
    assert text.reply_text("Let me see.", "", '[[SAY]]"Let me see. It is fine."') == "Let me see. It is fine."
    assert text.reply_text("", "", "") == ""


def test_a_long_reply_is_split_at_sentence_boundaries():
    sentence = "This is one sentence about the evening. "
    body = sentence * 40
    chunks = text.split_message(body, limit=200)
    assert len(chunks) > 1
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == body.replace(" ", "")


def test_an_unbroken_word_is_hard_cut_at_the_limit():
    chunks = text.split_message("x" * 250, limit=100)
    assert [len(chunk) for chunk in chunks] == [100, 100, 50]


# ── the login is a secret everywhere ──
def test_the_session_is_redacted_from_any_text():
    assert SESSION not in config.redact(f"login failed for {SESSION}", SESSION)
    assert config.redact("nothing secret here", SESSION) == "nothing secret here"
    # a Telegram bot token is also scrubbed, even when no session was passed (older configs, pasted text)
    assert BOT_TOKEN not in config.redact(f"failed on bot{BOT_TOKEN}", "")


def test_a_flood_wait_keeps_its_retry_after_without_the_session():
    error = type("FloodWaitError", (Exception,), {"seconds": 17})("wait")
    translated = _translate(error)
    assert translated.retry_after == 17 and translated.code == 429
    assert SESSION not in str(translated)


def test_a_telethon_failure_never_carries_the_session():
    error = type("RPCError", (Exception,), {})(f"AUTH_KEY_UNREGISTERED {SESSION}")
    assert SESSION not in str(_translate(error, SESSION))


def test_the_public_config_never_includes_the_login():
    view = config.public(settings())
    assert "credentials" not in view and "credentials" not in view["telegram"]
    assert SESSION not in json.dumps(view)
    assert view["session_set"] is True


# ── config: defaults, hot reload, last good ──
def test_the_shipped_shape_is_off_by_default():
    doc = config.normalize({"enabled": False, "telegram": {"enabled": False, "allowed_user_ids": []}})
    assert doc["enabled"] is False and doc["telegram"]["enabled"] is False
    assert doc["telegram"]["allowed_user_ids"] == []
    assert config.channel_enabled({**doc, "credentials": CREDENTIALS}) is False
    assert config.channel_enabled({**config.normalize({"enabled": True, "telegram": {"enabled": True}}),
                                   "credentials": {"api_id": 0, "api_hash": "", "session": ""}}) is False


def test_a_bad_document_says_what_is_wrong():
    with pytest.raises(ValueError):
        config.normalize({"telegram": {"port": 80}})
    with pytest.raises(ValueError):
        config.normalize({"telegram": {"quiet_hours": "late"}})
    with pytest.raises(ValueError):
        config.normalize("nope")


def test_the_allowlist_keeps_only_numeric_ids():
    doc = config.normalize({"telegram": {"allowed_user_ids": ["12", 13, "abc", True, 12, -4]}})
    assert doc["telegram"]["allowed_user_ids"] == [12, 13]


def test_config_hot_reloads_and_keeps_the_last_good(tmp_path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "messengers.json"
    path.write_text(json.dumps({"enabled": True, "telegram": {"enabled": True, "allowed_user_ids": [7]}}), "utf-8")
    assert config.current(tmp_path)["telegram"]["allowed_user_ids"] == [7]

    path.write_text("{ torn", "utf-8")
    assert config.current(tmp_path)["telegram"]["allowed_user_ids"] == [7]      # last good retained

    next_mtime = path.stat().st_mtime_ns + 1_000_000
    path.write_text(json.dumps({"enabled": True, "telegram": {"enabled": True, "allowed_user_ids": [8]}}), "utf-8")
    os.utime(path, ns=(next_mtime, next_mtime))
    assert config.current(tmp_path)["telegram"]["allowed_user_ids"] == [8]


def test_the_service_light_is_actionable():
    service = MessengerService()
    service.settings = lambda: {**config.normalize({"enabled": True, "telegram": {"enabled": True}}),
                                "credentials": {"api_id": 0, "api_hash": "", "session": ""}}
    assert service.light()["level"] == "err" and "login" in service.light()["detail"]
    service.settings = lambda: {**config.normalize({"enabled": True, "telegram": {"enabled": True}}),
                                "credentials": CREDENTIALS}
    assert "allowed user id" in service.light()["detail"]
    service.settings = lambda: {**config.normalize({"enabled": False}), "credentials": CREDENTIALS}
    assert service.light()["level"] == "warn"


def test_a_rejected_session_surfaces_as_the_last_error():
    class Rejected:
        @staticmethod
        def status():
            return {"name": "telegram", "connected": False, "username": "",
                    "last_error": "telegram: AUTH_KEY_UNREGISTERED", "allowed": 1}

    service = MessengerService()
    service.settings = lambda: {**config.normalize({"enabled": True, "telegram": {
        "enabled": True, "allowed_user_ids": [7]}}), "credentials": CREDENTIALS}
    service.channel = Rejected()
    light = service.light()
    assert light["level"] == "warn" and "AUTH_KEY_UNREGISTERED" in light["detail"]


# ── retries: 429 and network errors, never a crash ──
def test_backoff_doubles_and_caps():
    assert [backoff_delay(n) for n in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]


class Stop:
    """A stop event that lets `after` waits through, recording each one."""

    def __init__(self, after=1):
        self.after, self.waits = after, []

    def is_set(self):
        return len(self.waits) >= self.after

    def wait(self, seconds):
        self.waits.append(seconds)
        return False


def test_a_429_is_waited_out_instead_of_hammered():
    api = FakeTelegram(error=TelegramError("updates: Too Many Requests", retry_after=17, code=429))
    channel_, _ = channel(api=api)
    stop = Stop(after=1)
    channel_.start(stop)
    assert stop.waits == [17]
    assert "Too Many Requests" in channel_.last_error


def test_a_network_error_backs_off_and_the_channel_keeps_going():
    api = FakeTelegram(error=TelegramError("updates: network error (ConnectionError)"))
    channel_, _ = channel(api=api)
    stop = Stop(after=1)
    channel_.start(stop)
    assert stop.waits == [1]
    assert channel_.status()["connected"] is False


def test_the_userbot_name_is_reported():
    channel_, _ = channel()
    channel_.start(Stop(after=0))
    assert channel_.status()["username"] == "hearthside_user"


# ── proactive remarks: off by default, quiet hours, a hard cap ──
def test_quiet_hours_may_wrap_midnight():
    assert config.in_quiet_hours("23:30", "22:00-07:00") is True
    assert config.in_quiet_hours("06:59", "22:00-07:00") is True
    assert config.in_quiet_hours("07:00", "22:00-07:00") is False
    assert config.in_quiet_hours("12:00", "22:00-07:00") is False


def test_proactive_is_off_unless_asked_for():
    channel_, api = channel()
    assert channel_.notify_proactive("It is quiet.") is False and api.sent == []


def test_a_notice_he_asked_for_goes_out_past_the_proactive_limits():
    """A reminder is something he asked to be told: the proactive switch, quiet hours and the daily cap govern her
    own remarks, not this."""
    channel_, api = channel(settings(proactive=False, daily_cap=0, quiet_hours="00:00-23:59"))
    assert channel_.notify_proactive("Shh.") is False and api.sent == []
    assert channel_.notify("Drink water.") is True
    assert [row["text"] for row in api.sent] == ["Drink water."]


def test_a_notice_with_nobody_allowed_goes_nowhere():
    channel_, api = channel(settings(allowed_user_ids=[]))
    assert channel_.notify("Drink water.") is False and api.sent == []


def test_proactive_respects_the_daily_cap_and_quiet_hours():
    channel_, api = channel(settings(proactive=True, daily_cap=1))
    assert channel_.notify_proactive("One.") is True
    assert channel_.notify_proactive("Two.") is False
    assert [row["text"] for row in api.sent] == ["One."]
    quiet, api = channel(settings(proactive=True, daily_cap=5, quiet_hours="00:00-23:59"))
    assert quiet.notify_proactive("Shh.") is False and api.sent == []


# ── the one brain change: a text turn still reaches memory ──
def test_a_text_turn_marks_itself_spoken_so_memory_archives_it(monkeypatch):
    turn = {"turn_id": "t1"}
    live = type("Live", (), {"CONVERSATION_HISTORY": [turn], "_hist_lock": threading.RLock()})()
    monkeypatch.setattr(brain_turn, "live", live)
    # _find_turn reads brain.session's own `live`, so bind it to this turn too
    monkeypatch.setattr(brain_turn, "_find_turn", lambda tid: turn if tid == "t1" else None)
    assert brain_turn._finish_text_turn("t1", {}) is False
    assert turn.get("protected") is None
    assert brain_turn._finish_text_turn("t1", {"text_only": True}) is True
    assert turn["protected"] is True and turn["f_speech_done"] is True


def test_the_login_is_read_from_settings_and_never_from_the_page(tmp_path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "settings.json"
    path.write_text(json.dumps({"messengers": {"telegram_api_id": 12345,
                                                "telegram_api_hash": CREDENTIALS["api_hash"],
                                                "telegram_session": SESSION}}), "utf-8")
    doc = config.current(tmp_path)
    assert doc["credentials"] == CREDENTIALS
    assert SESSION not in json.dumps(config.public(doc))
    channel_, _api = channel()
    assert not any("session" in key or "api_hash" in key for key in json.dumps(channel_.status()))


def test_saving_the_page_settings_keeps_the_saved_login(tmp_path):
    (tmp_path / "config").mkdir()
    config.write_credentials(12345, CREDENTIALS["api_hash"], SESSION, tmp_path)
    config.save(config.normalize({"enabled": True, "telegram": {"enabled": True,
                                                                "allowed_user_ids": [7]}}), tmp_path)
    section = json.loads((tmp_path / "config" / "settings.json").read_text("utf-8"))["messengers"]
    assert section["telegram_session"] == SESSION and section["telegram_api_id"] == 12345
    assert config.current(tmp_path)["credentials"] == CREDENTIALS


def test_the_messenger_config_files_are_the_same_shape_as_the_shipped_example():
    example = json.loads((her_config.messengers_file().parent / "messengers.example.json").read_text("utf-8"))
    assert config.normalize(example)["telegram"]["enabled"] is False
