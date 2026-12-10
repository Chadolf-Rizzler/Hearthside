"""A fake Telethon userbot client and a fake brain link: the messenger tests never touch the network or an account."""


class FakeTelegram:
    """Records what a channel sends and replays scripted updates (one batch per updates call)."""

    def __init__(self, updates=None, me=None, error=None):
        self.batches = [list(batch) for batch in (updates if updates is not None else [[]])]
        self.me_result = {"id": 1, "username": "hearthside_user"} if me is None else me
        self.error = error                    # a TelegramError raised by the next updates()
        self.sent = []                        # [{"chat_id", "text", "silent"}]
        self.typing = []
        self.update_calls = 0
        self.poll_timeouts = []
        self.closed = False

    def me(self):
        return dict(self.me_result)

    def updates(self, offset, timeout=25):
        self.update_calls += 1
        self.poll_timeouts.append(timeout)
        if self.error is not None:
            error, self.error = self.error, None
            raise error
        return self.batches.pop(0) if self.batches else []

    def send_message(self, chat_id, text, silent=False):
        self.sent.append({"chat_id": chat_id, "text": text, "silent": silent})
        return {"message_id": len(self.sent)}

    def send_typing(self, chat_id):
        self.typing.append(chat_id)
        return True

    def close(self):
        self.closed = True


class FakeBrain:
    """One canned answer per ask(), and every question it was asked."""

    def __init__(self, answer=None, error=None):
        self.answer = answer if answer is not None else {
            "turn_id": "fake", "surface": '[casual_happy]"Hello there."', "deep_speech": "", "deep_raw": "",
            "error": "", "complete": True}
        self.error = error
        self.asked = []
        self.timeouts = []

    def ask(self, text, timeout=180.0, idle_timeout=60.0, turn_id=None):
        if self.error is not None:
            raise self.error
        self.asked.append(text)
        self.timeouts.append(timeout)
        return dict(self.answer)
