"""The size limit of what is sent to the model (Chat.prompt): the oldest messages go first, then the notes; the
instructions and the person's last message always stay, and the saved history is never touched."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content.loader import Content
from conversation import chat as chat_module
from conversation.chat import Message, size
from conversation.llm import LLMError
from core.settings import Settings, SettingsStore, migrate
from routes import create_app

AT = "2026-01-01T00:00:00+00:00"


class Prompt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir()
        self.app = create_app(Content(Path(tmp.name) / "content"), 4228, self.data)
        self.chat = self.app.state.chat
        self.system = self.chat.prompt()[0]["content"]

    def say(self, *messages):
        self.chat.history = [Message(role={"u": "user", "a": "assistant"}[r], content=t, at=AT) for r, t in messages]

    def room(self, tokens):
        """Leaves this much for everything but the instructions."""
        patcher = mock.patch.object(chat_module, "PROMPT_TOKENS", size(self.system) + tokens)
        patcher.start()
        self.addCleanup(patcher.stop)

    def total(self, prompt):
        return sum(size(m["content"]) for m in prompt)

    def test_short_history_sent_whole(self):
        self.say(("u", "one"), ("a", "two"), ("u", "three"))
        self.assertEqual([m["content"] for m in self.chat.prompt()], [self.system, "one", "two", "three"])

    def test_consecutive_messages_merged(self):
        self.say(("u", "one"), ("u", "two"), ("a", "three"), ("u", "four"))
        self.assertEqual([m["content"] for m in self.chat.prompt()[1:]], ["one\n\ntwo", "three", "four"])

    def test_oldest_long_messages_go_first(self):
        long = [(r, f"{i} " + "word " * 600) for i, r in enumerate("uauaua")]  # about 1000 tokens each
        self.say(*long, ("u", "last"))
        self.room(3500)
        prompt = self.chat.prompt()
        self.assertEqual(prompt[0]["content"], self.system)  # the prefix servers cache
        self.assertEqual([m["content"][:2] for m in prompt[1:]], ["4 ", "5 ", "la"])  # "3 ", a reply, cannot lead
        self.assertLessEqual(self.total(prompt), chat_module.PROMPT_TOKENS)
        self.assertEqual(len(self.chat.history), 7)

    def test_chinese_japanese_korean_weigh_more(self):
        for text in ("今天天气很好，", "今日はいい天気、", "오늘은 날씨가 좋"):
            with self.subTest(text=text):
                self.assertGreaterEqual(size(text * 100), len(text) * 85)  # about one token a character
                self.assertLess(size("a" * len(text) * 100), len(text) * 40)
                self.say(("u", text * 100), ("a", text * 100), ("u", text))
                self.room(1000)
                self.assertEqual([m["content"] for m in self.chat.prompt()[1:]], [text])
                self.say(("u", "a" * 800), ("a", "a" * 800), ("u", text))  # as many characters: fits
                self.assertEqual(len(self.chat.prompt()), 4)

    def test_notes_counted_and_dropped_after_messages(self):
        self.say(("u", "old " * 100), ("a", "reply"), ("u", "last"))
        self.chat._recalled = ["memory " * 200, "", "clock"]
        self.room(1000)
        prompt = self.chat.prompt()
        self.assertEqual(prompt[1]["content"], "old " * 100)
        self.assertEqual(prompt[-1]["content"], "memory " * 200 + "\n\nclock\n\nlast")
        self.room(500)
        self.assertEqual(self.chat.prompt()[1:], [{"role": "user", "content": "memory " * 200 + "\n\nclock\n\nlast"}])
        self.room(200)
        self.assertEqual(self.chat.prompt()[1:], [{"role": "user", "content": "clock\n\nlast"}])

    def test_engine_note_counted(self):
        self.say(("u", "old " * 100), ("a", "reply"), ("u", "last"))
        self.room(200)
        self.assertEqual(len(self.chat.prompt()), 4)
        prompt = self.chat.prompt("note " * 60)
        self.assertEqual([m["content"] for m in prompt[1:]], ["last", "note " * 60])

    def test_last_user_message_kept_behind_later_ones(self):
        self.say(("u", "last"), *[("a", f"{i} " + "word " * 100) for i in range(50)])
        self.room(500)
        prompt = self.chat.prompt()
        self.assertEqual(prompt[1], {"role": "user", "content": "last"})
        self.assertIn("49 word", prompt[2]["content"])
        self.assertLessEqual(self.total(prompt), chat_module.PROMPT_TOKENS)

    async def test_message_too_long_alone(self):
        sent = []

        async def stream(http, role, messages, usage):
            sent.append(messages)
            yield "hello"
        self.room(1000)
        with mock.patch.object(chat_module, "stream_chat", stream), mock.patch.object(self.chat.memory, "kick"):
            for text in ("x" * 20_000, "short"):
                events, seen = await self.chat.send(text), []
                while not seen or seen[-1]["type"] not in ("done", "interrupted"):
                    seen.append(await events.get())
                errors = [e["code"] for e in seen if e["type"] == "error"]
                self.assertEqual(errors, ["too_long"] if text != "short" else [])
                self.assertEqual(len(sent), 0 if errors else 1)
        self.assertNotIn("xxx", json.dumps(sent))  # the refused message does not block the next one
        self.assertEqual([m.content for m in self.chat.history], ["x" * 20_000, "short", "hello"])  # kept whole
        self.assertIn("x" * 20_000, (self.data / "history.json").read_text())

    async def test_message_too_long_told_on_telegram(self):
        telegram = self.chat.telegram
        with mock.patch.object(telegram, "send") as send, mock.patch.object(telegram, "call"), \
                mock.patch.object(self.chat.memory, "kick"):
            await telegram.converse(1, "x" * 20_000)
        send.assert_awaited_once_with(1, telegram.text("chat.error.too_long"))
        self.assertNotEqual(telegram.text("chat.error.too_long"), "chat.error.too_long")

    async def test_too_long_message_spares_the_rest(self):
        self.say(("u", "x" * 20_000))
        self.room(1000)
        with self.assertRaises(LLMError) as e:
            self.chat.prompt()
        self.assertNotIn("xxx", str(e.exception) + e.exception.detail)
        self.assertEqual(self.chat.system(), self.system)  # a scheduled task needs only the instructions
        self.assertIsNone(await self.chat.muse.think())

    def test_old_settings_load(self):
        path = self.data / "old.json"
        role = {"url": "http://x/v1", "key": "k", "model": "m", "retries": 3, "price_in": 1.0, "price_out": None}
        path.write_text(json.dumps({"user_name": "A", "prompt_tokens": 9000, "rerank": True, "tts": {"url": "http://t", "retries": 1},
                                    "roles": {"fast": role, "vision": {**role, "interval": 5}}}))
        value = SettingsStore(path).value  # with fields since removed
        self.assertEqual((value.user_name, value.tts.url, value.roles.fast.key), ("A", "http://t", "k"))
        self.assertEqual(json.loads(value.model_dump_json()), json.loads(Settings.model_validate(value.model_dump()).model_dump_json()))
        self.assertNotIn("vision", value.model_dump()["roles"])
        self.assertTrue(migrate(path))
        self.assertNotIn("retries", path.read_text())


if __name__ == "__main__":
    unittest.main()
