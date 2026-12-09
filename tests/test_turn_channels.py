"""A page turn and a Telegram turn that generate at the same moment keep their own reply form.

The "about four sentences" spoken note and the silence clock used to be read from brain/state.py's
_CURRENT_CHANNEL / _CURRENT_VOICE, which only hold the newest message's: a page turn whose deep prompt was built while a
Telegram message was being handled took the Telegram form, and the other way round. A turn's channel and voice now live
in its own entry (brain/turn.py's _TurnRun sets them for its generation thread), so two turns cannot borrow each other's.
Offline: a fake socket, a fake prompt builder and a canned stream stand in for the model.
"""
import threading

import pytest

from brain import prompts
from brain import state as live
from brain import turn as brain_turn
from messengers import text as messenger_text

SURFACE = 'status: normal\ntone: casual_happy\nmode: think\nreply: [casual_happy]"Hi there."'
DEEP = '[[SAY]]"I was just thinking about the rain."\n[[THINK]] She answers him.'


class FakeSocket:
    """Collects the background tasks (the test runs them) and every emit, with the sid it went to."""

    def __init__(self):
        self.tasks, self.emits = [], []

    def emit(self, event, payload=None, to=None):
        self.emits.append((to, event, dict(payload or {})))

    def start_background_task(self, function, *args):
        self.tasks.append((function, args))

    def sent_to(self, sid, event):
        return [payload for to, name, payload in self.emits if to == sid and name == event]


class PromptGate:
    """The deep prompt: it waits for the other turn, so both build it at the same moment."""

    def __init__(self):
        self.barrier = threading.Barrier(2, timeout=10)
        self.notes = {}

    def build(self, user_message, **_kwargs):
        name = threading.current_thread().name
        try:
            self.barrier.wait()
        except threading.BrokenBarrierError:      # the other turn failed: a red assertion, not a hang
            pass
        self.notes[name] = prompts._voice_reply_note()
        return {"system": "", "system_static": "", "system_dynamic": "", "user_content": user_message}


class FakeCtx:
    user_language = "en"
    tools_after_turn = None
    notify_proactive = None
    default_surface_model = "fixture"
    default_deep_model = "fixture"

    def __init__(self, gate):
        self.gate = gate
        self.run_generation = brain_turn._ws_run_generation

    def build_surface_messages(self, message):
        return {"role": "surface", "user": message}

    def build_messages(self, user_message, **kwargs):
        return self.gate.build(user_message, **kwargs)

    def mark_complete(self, turn_id):
        pass


def stream(parts, _model_config):
    """The fake model: one canned surface answer, one canned deep answer."""
    yield SURFACE if parts.get("role") == "surface" else DEEP


@pytest.fixture()
def brain(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(live, "MEMORY_FILE", tmp_path / "conversations.json")
    monkeypatch.setattr(live, "THINKING_LOG_FILE", tmp_path / "thinking_log.json")
    monkeypatch.setattr(live, "AVAILABLE_MODELS", {"fixture": {}})
    monkeypatch.setattr(live, "CONVERSATION_HISTORY", [])
    monkeypatch.setattr(live, "_ws_active", {})
    socket, gate = FakeSocket(), PromptGate()
    monkeypatch.setattr(live, "socketio", socket)
    monkeypatch.setattr(live, "ctx", FakeCtx(gate))
    monkeypatch.setattr(brain_turn, "_pick_stream", stream)
    monkeypatch.setattr(brain_turn, "_with_round_context", lambda parts, context: parts)
    monkeypatch.setattr(brain_turn, "_with_capabilities", lambda parts: parts)
    monkeypatch.setattr(live, "_CURRENT_CHANNEL", "")
    monkeypatch.setattr(live, "_CURRENT_VOICE", True)
    return socket, gate


def run_both(socket):
    """Start the two queued generations at the same moment, under their names."""
    names = ("page", "telegram")
    threads = [threading.Thread(target=function, args=args, name=name, daemon=True)
               for (function, args), name in zip(socket.tasks, names)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert not any(thread.is_alive() for thread in threads), "a turn did not finish"


def test_five_rounds_of_a_page_turn_and_a_telegram_turn_started_together(brain):
    socket, gate = brain
    for round_number in range(5):
        gate.barrier = threading.Barrier(2, timeout=10)       # a fresh gate per round
        gate.notes.clear()
        socket.tasks.clear()
        socket.emits.clear()
        # he writes on the page (spoken), then on Telegram while that turn is still generating
        live._CURRENT_CHANNEL, live._CURRENT_VOICE = "", True
        brain_turn._start_message_gen("sid-page", "Hello there", "", "fixture", "fixture")
        page_turn = live.CONVERSATION_HISTORY[-1]["turn_id"]
        brain_turn._protect_latest()                          # her voice is playing: the page's turn survives
        live._CURRENT_CHANNEL, live._CURRENT_VOICE = "telegram", False
        brain_turn._start_message_gen("sid-telegram", "Hi", "", "fixture", "fixture")
        telegram_turn = live.CONVERSATION_HISTORY[-1]["turn_id"]
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(live, "socketio", socket)
        run_both(socket)
        # the two generations overlapped: both built their deep prompt with the globals on Telegram
        assert live._CURRENT_CHANNEL == "telegram" and live._CURRENT_VOICE is False
        # 1. the reply form follows each turn, never the newest message
        assert gate.notes["page"].startswith(live.VOICE_REPLY_NOTE), (round_number, gate.notes)
        assert gate.notes["telegram"] == "", (round_number, gate.notes)
        # 2. the Telegram turn's text is tag-free and complete
        surface = socket.sent_to("sid-telegram", "surface_done")[0]["reply"]
        deep = socket.sent_to("sid-telegram", "deep_done")[0]
        reply = messenger_text.reply_text(surface, deep["speech"], deep["raw"])
        assert "Hi there" in reply and "rain" in reply, reply
        assert "[" not in reply and "]" not in reply, reply
        # 3. each turn's own bookkeeping: the text turn is delivered at its text's end, the spoken one waits
        turns = {turn["turn_id"]: turn for turn in live.CONVERSATION_HISTORY}
        assert turns[telegram_turn].get("protected") and turns[telegram_turn].get("f_speech_done")
        assert turns[page_turn].get("protected") and not turns[page_turn].get("f_speech_done")
        # 4. a turn's events go to its own client
        assert socket.sent_to("sid-page", "deep_done")[0]["turn_id"] == page_turn
        assert socket.sent_to("sid-telegram", "deep_done")[0]["turn_id"] == telegram_turn
