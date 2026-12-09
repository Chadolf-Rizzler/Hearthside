"""Cross-branch checks: the five fixes used together, not one at a time.

What this covers, offline and with no model: a slow but alive answer is not killed, a dropped turn ends its
client (the Telegram brain link) instead of making it wait, a cancelled turn releases the in-flight counter,
the reply language follows a Telegram message and a French reminder, and the settings paths resolve from any
working directory.
"""
import asyncio
import json
import threading
import time

import pytest

import requests

from brain import llm_client
from brain import state as live
from brain import turn as brain_turn
from brain.inflight import InflightMeter
from brain.llm_client import LLMClient
from contract import emotions
from hearthside import config as her_config
from hearthside import console
from messengers.brain import BrainLink
from messengers.telegram import api as telegram_api
from tests.test_messengers import channel
from tests.test_turn_channels import DEEP, SURFACE, FakeCtx, FakeSocket


# ── Step 2.2: a dropped turn must never leave an adapter waiting ──
class FakeClient:
    """The socket.io client a BrainLink builds: records handlers, runs them locally."""

    connected = False

    def __init__(self):
        self.handlers, self.emitted, self.connected = {}, [], True

    def on(self, event, handler):
        self.handlers[event] = handler

    def connect(self, url, auth=None, transports=None, wait_timeout=None):
        self.connected = True

    def emit(self, event, payload=None):
        self.emitted.append((event, dict(payload or {})))

    def disconnect(self):
        self.connected = False

    def fire(self, event, payload):
        self.handlers[event](payload)


def test_a_dropped_turn_ends_the_brain_link_at_once():
    client = FakeClient()
    link = BrainLink("http://127.0.0.1:9", factory=lambda: client)
    result = {}

    def ask():
        result.update(link.ask("first", timeout=30.0, idle_timeout=30.0, turn_id="first"))
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    for _ in range(100):                       # let ask() connect and register
        if client.emitted:
            break
        time.sleep(0.02)
    started = time.monotonic()
    client.fire("superseded", {"turn_id": "first", "reason": "superseded"})
    thread.join(5)
    elapsed = time.monotonic() - started
    assert not thread.is_alive(), "the link kept waiting on a turn that will never answer"
    assert elapsed < 2.0, elapsed
    assert result["dropped"] is True and result["complete"] is True


def test_a_dropped_turn_sends_nothing_on_telegram():
    class DroppedBrain:
        def ask(self, text, timeout=None, idle_timeout=None):
            return {"turn_id": "t", "surface": "", "deep_speech": "", "deep_raw": "",
                    "error": "", "complete": True, "dropped": True}

    channel_, api = channel(brain=DroppedBrain())
    channel_._ask_and_answer(7, "hello")
    assert api.sent == [], "a dropped turn answered: a placeholder or a duplicate message"
    assert "newer message" in channel_.last_error


def test_a_normal_turn_still_answers_on_telegram():
    class NormalBrain:
        def ask(self, text, timeout=None, idle_timeout=None):
            return {"turn_id": "t", "surface": "Hi there.", "deep_speech": "", "deep_raw": "",
                    "error": "", "complete": True, "dropped": False}

    channel_, api = channel(brain=NormalBrain())
    channel_._ask_and_answer(7, "hello")
    assert len(api.sent) == 1 and "Hi there" in api.sent[0]["text"]


# ── Step 2.3: a cancelled turn closes its stream, so the counter is released ──
def test_a_cancelled_turn_releases_the_in_flight_counter(monkeypatch, tmp_path):
    meter = InflightMeter()
    monkeypatch.setattr(live, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(live, "MEMORY_FILE", tmp_path / "conversations.json")
    monkeypatch.setattr(live, "THINKING_LOG_FILE", tmp_path / "thinking_log.json")
    monkeypatch.setattr(live, "AVAILABLE_MODELS", {"fixture": {}})
    monkeypatch.setattr(live, "CONVERSATION_HISTORY", [])
    monkeypatch.setattr(live, "_ws_active", {})
    socket = FakeSocket()
    monkeypatch.setattr(live, "socketio", socket)
    ctx = FakeCtx(None)
    ctx.build_surface_messages = lambda message: {"role": "surface", "user": message}
    ctx.mark_complete = lambda turn_id: None
    monkeypatch.setattr(live, "ctx", ctx)
    monkeypatch.setattr(brain_turn, "_with_round_context", lambda parts, context: parts)
    monkeypatch.setattr(brain_turn, "_with_capabilities", lambda parts: parts)

    def slow_stream(parts, _model_config):
        """A model call that counts itself in flight, like the metered transport."""
        request_id = meter.begin("llm", "fixture", "surface", turn_id="turn-1")
        try:
            yield SURFACE if parts.get("role") == "surface" else DEEP
            while True:                        # the answer never ends on its own
                time.sleep(0.02)
                yield " "
        finally:
            meter.finish(request_id)           # the generator's own finally, as in brain/llm_client.py

    monkeypatch.setattr(brain_turn, "_pick_stream", slow_stream)
    brain_turn._start_message_gen("sid-page", "Hello", "", "fixture", "fixture")
    turn_id = live.CONVERSATION_HISTORY[-1]["turn_id"]
    with live._ws_active_lock:
        entry = live._ws_active[turn_id]
    thread = threading.Thread(target=brain_turn._ws_run_generation,
                              args=("sid-page", turn_id, "Hello", "fixture", "fixture", entry), daemon=True)
    thread.start()
    for _ in range(100):
        if meter.summary()["active_requests"]:
            break
        time.sleep(0.02)
    assert meter.summary()["active_requests"] == 1
    entry["reason"] = "discard"
    entry["cancel"].set()
    thread.join(10)
    assert not thread.is_alive(), "the cancelled turn never returned"
    assert meter.summary()["active_requests"] == 0, "a cancelled turn left the in-flight counter raised"


# ── Step 2.4: one reply-language rule for the page, Telegram and reminders ──
@pytest.fixture()
def brain(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(live, "MEMORY_FILE", tmp_path / "conversations.json")
    monkeypatch.setattr(live, "THINKING_LOG_FILE", tmp_path / "thinking_log.json")
    monkeypatch.setattr(live, "AVAILABLE_MODELS", {"fixture": {}})
    monkeypatch.setattr(live, "CONVERSATION_HISTORY", [])
    monkeypatch.setattr(live, "_ws_active", {})
    socket = FakeSocket()
    monkeypatch.setattr(live, "socketio", socket)
    ctx = FakeCtx(None)
    ctx.user_language = "en"
    ctx.reply_language = "follow"
    ctx.tools_after_turn = None
    ctx.notify_proactive = None
    monkeypatch.setattr(live, "ctx", ctx)
    monkeypatch.setattr(brain_turn, "_pick_stream", lambda parts, config: iter([SURFACE, DEEP]))
    monkeypatch.setattr(brain_turn, "_with_round_context", lambda parts, context: parts)
    monkeypatch.setattr(brain_turn, "_with_capabilities", lambda parts: parts)
    monkeypatch.setattr(brain_turn, "_save_history", lambda: None)
    return socket, ctx


def test_a_japanese_telegram_message_asks_for_a_japanese_reply(brain):
    socket, ctx = brain
    brain_turn._start_message_gen("sid-telegram", "ありがとう、今日は楽しかった", "", "fixture", "fixture",
                                  channel="telegram", voice=False)
    turn = live.CONVERSATION_HISTORY[-1]
    assert turn["reply_lang"] == "ja", turn
    assert turn["reply_lang_reason"] == "detected", turn
    assert "Japanese" in emotions.language_line(turn["reply_lang"], turn["reply_lang_reason"])


def test_a_french_reminder_stays_french(brain):
    socket, ctx = brain
    ctx.user_language = "fr"
    brain_turn._start_open_gen("sid-page", "(Un rappel que tu gardes est arrivé à échéance : appeler le garage.)")
    turn = live.CONVERSATION_HISTORY[-1]
    assert turn["reply_lang"] == "fr" and turn["reply_lang_reason"] == "setting", turn
    line = emotions.language_line(turn["reply_lang"], turn["reply_lang_reason"])
    assert "French" in line and "English" not in line.split("[Language]")[1].split(",")[0]


def test_fixed_mode_ignores_the_message_language(brain):
    socket, ctx = brain
    ctx.user_language = "en"
    ctx.reply_language = "fixed"
    brain_turn._start_message_gen("sid-telegram", "ありがとう", "", "fixture", "fixture",
                                  channel="telegram", voice=False)
    assert live.CONVERSATION_HISTORY[-1]["reply_lang"] == "en"


# ── Step 2.5: a cancelled turn leaves no channel or voice behind ──
def test_a_cancelled_turn_does_not_leak_its_channel_or_voice(brain):
    socket, ctx = brain
    live._CURRENT_CHANNEL, live._CURRENT_VOICE = "telegram", False
    brain_turn._start_message_gen("sid-telegram", "Hello", "", "fixture", "fixture")
    first = live.CONVERSATION_HISTORY[-1]["turn_id"]
    with live._ws_active_lock:
        entry = live._ws_active[first]
    entry["reason"] = "discard"
    entry["cancel"].set()
    brain_turn._ws_run_generation("sid-telegram", first, "Hello", "fixture", "fixture", entry)
    # the next page turn declares its own form: it must not inherit the cancelled Telegram turn
    live._CURRENT_CHANNEL, live._CURRENT_VOICE = "", True
    brain_turn._start_message_gen("sid-page", "Hi again", "", "fixture", "fixture", channel="", voice=True)
    second = live.CONVERSATION_HISTORY[-1]["turn_id"]
    with live._ws_active_lock:
        next_entry = live._ws_active[second]
    assert next_entry["channel"] == "" and next_entry["voice"] is True
    assert next_entry["text_only"] is False
    assert live.turn_channel() == "" and live.turn_voice() is True


# ── Step 2.6: relative settings paths, from a different working directory ──
def test_relative_settings_paths_resolve_from_any_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)               # a cwd that is not the project folder
    assert console.resolve("envs/app/bin/python") == her_config.ROOT / "envs/app/bin/python"
    assert console.resolve("./data/logs") == her_config.ROOT / "data/logs"
    absolute = tmp_path / "python"
    absolute.write_text("", encoding="utf-8")
    assert console.resolve(str(absolute)) == absolute


def test_the_telegram_api_base_can_point_at_a_local_server(monkeypatch):
    monkeypatch.delenv(telegram_api.BASE_ENV, raising=False)
    assert telegram_api.base_url() == "https://api.telegram.org"
    monkeypatch.setenv(telegram_api.BASE_ENV, "http://127.0.0.1:8081/")
    assert telegram_api.base_url() == "http://127.0.0.1:8081"


def test_the_avatar_registry_reads_a_relative_model_folder_from_any_cwd(tmp_path, monkeypatch):
    from web import avatar

    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "Monika.model3.json").write_text(json.dumps({"Version": 3}), encoding="utf-8")
    monkeypatch.setattr(avatar, "AVATAR_MODELS_DIR", tmp_path / "model")
    monkeypatch.chdir(tmp_path)
    models = asyncio.run(avatar.avatar_models())
    assert models["ok"] is True
    assert models["models"][0]["model3_url"] == "/avatar_models/model/Monika.model3.json"


# ── Step 2.1: a slow non-streaming job (memory extraction, the memory writer) is not cut at first_byte_s ──
def test_a_non_streaming_answer_gets_the_whole_answer_budget(monkeypatch):
    calls = []

    def fake_send(http, method, url, addresses, **kwargs):
        calls.append(kwargs.get("timeout"))
        raise requests.exceptions.ConnectionError("stop before the network")

    monkeypatch.setattr(llm_client, "_send", fake_send)
    client = LLMClient(requests, lambda request: "handle", lambda *args: None,
                       base_url="http://127.0.0.1:9/v1", timeout=(1, 60), total_timeout=300)
    with pytest.raises(Exception):
        client._post("http://127.0.0.1:9/v1/chat/completions", {}, False)
    assert calls[0] == (1, 300), "a non-streaming call kept the 60 s stream budget"
    calls.clear()
    with pytest.raises(Exception):
        client._post("http://127.0.0.1:9/v1/chat/completions", {}, True)
    assert calls[0] == (1, 60), "a streamed call lost its first-byte guard"
