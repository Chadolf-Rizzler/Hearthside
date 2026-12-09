"""Section F: the Telegram adapter, driven by the fake Bot API from tests/_telegram_fake.py.

No network: the adapter is the real one, the brain link is the real one for the one allowed-user turn,
and everything else uses the fake from the test suite.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

sys.path.insert(0, str(H.REPO))
from messengers.brain import BrainLink
from messengers.telegram.adapter import TelegramChannel
from tests._telegram_fake import FakeBrain, FakeTelegram

RESULTS = []
TOKEN = "999888777:AAFakeTokenForQAOnly"
ALLOWED = 424242


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:320]}")


def settings(**over):
    telegram = {"enabled": True, "allowed_user_ids": [ALLOWED], "proactive": False, "port": 5211,
                "quiet_hours": "", "daily_cap": 6, "max_message_chars": 4000, "messages_per_minute": 10}
    telegram.update(over)
    return lambda: {"token": TOKEN, "telegram": telegram}


def update(user_id=ALLOWED, text="Bonjour", chat_type="private", **extra):
    message = {"message_id": 1, "date": int(time.time()),
               "chat": {"id": user_id, "type": chat_type},
               "from": {"id": user_id, "is_bot": False, "first_name": "QA"},
               "text": text}
    message.update(extra)
    return {"update_id": 1, "message": message}


def main():
    # ── F1: an allowed user gets her plain-text answer ────────────────────────
    fake = FakeTelegram()
    link = BrainLink(H.BRAIN)
    channel = TelegramChannel(settings(), brain=link, api_factory=lambda token: fake,
                              log=lambda *_: None, sleep=lambda s: None)
    verdict = channel.handle_update(update(text="Salut, tu vas bien ?"))
    time.sleep(1)
    sent = [item["text"] for item in fake.sent]
    text = "\n".join(sent)
    clean = not any(marker in text for marker in ("[", "]", "【", "】", "[[", "<", ">"))
    note("F1-allowed", "PASS" if verdict in ("ok", None) and sent and clean else "FAIL",
         f"handle->{verdict}; sent {len(sent)} message(s), tags free={clean} | {text[:200]!r}")
    audio = [key for key in fake.sent if "audio" in json.dumps(key).lower()]
    note("F1b-no-audio", "PASS" if not audio else "FAIL", f"no audio payload in what the channel sent ({len(fake.sent)} message(s))")
    link.close()

    # ── F2: a stranger gets nothing and never reaches the brain ──────────────
    fake = FakeTelegram()
    brain = FakeBrain()
    channel = TelegramChannel(settings(), brain=brain, api_factory=lambda token: fake, log=lambda *_: None)
    verdict = channel.handle_update(update(user_id=111111, text="hello"))
    note("F2-denied", "PASS" if verdict == "denied" and not fake.sent and not brain.asked else "FAIL",
         f"handle->{verdict}, sent={len(fake.sent)}, brain_calls={len(brain.asked)}")

    # ── F3: a group chat gets nothing ────────────────────────────────────────
    verdict = channel.handle_update(update(chat_type="group", text="hello group"))
    note("F3-group", "PASS" if verdict == "group" and not fake.sent and not brain.asked else "FAIL",
         f"handle->{verdict}, sent={len(fake.sent)}, brain_calls={len(brain.asked)}")

    # ── F4: an over-long reply is split under 4096 ───────────────────────────
    before = len(fake.sent)
    channel.send_text(ALLOWED, "a" * 5000)
    parts = fake.sent[before:]
    note("F4-split", "PASS" if len(parts) >= 2 and all(len(item["text"]) <= 4096 for item in parts) else "FAIL",
         f"{len(parts)} part(s), max {max((len(item['text']) for item in parts), default=0)} chars")

    # ── F5: a photo or a voice note gets the polite text-only reply ───────────
    for kind, extra in (("photo", {"photo": [{"file_id": "x"}]}), ("voice", {"voice": {"file_id": "y"}})):
        before = len(fake.sent)
        drop = channel.handle_update(update(text=None, **extra))
        sent = fake.sent[before:]
        note(f"F5-{kind}", "PASS" if drop == "non-text" and sent and not brain.asked[-1:] else "FAIL",
             f"handle->{drop}, reply={sent[0]['text'][:80] if sent else None!r}, brain_calls={len(brain.asked)}")

    # ── F6: a Telegram turn while the page is connected ──────────────────────
    stage = H.Stage().connect()
    fake = FakeTelegram()
    link = BrainLink(H.BRAIN)
    channel = TelegramChannel(settings(), brain=link, api_factory=lambda token: fake, log=lambda *_: None)
    channel.handle_update(update(text="Tu peux me répondre en texte ?"))
    time.sleep(1)
    sent_text = "\n".join(item["text"] for item in fake.sent)
    open_events = [tid for tid, entry in stage.collect_open(2).items()]
    note("F6-page-and-telegram", "PASS" if fake.sent and stage.rec.turns == {} else "FAIL",
         f"telegram got {len(fake.sent)} text message(s) ({sent_text[:120]!r}); page received {len(open_events)} turn(s)")
    link.close()
    stage.close()

    # ── F7: the token never shows up in a status or an error ────────────────
    class BoomError(RuntimeError):
        pass

    fake = FakeTelegram(error=RuntimeError("dial tcp: boom " + TOKEN))
    channel = TelegramChannel(settings(), brain=FakeBrain(), api_factory=lambda token: fake, log=lambda *_: None)
    status = channel.status()
    try:
        channel.api().updates(0)
    except Exception as error:                      # noqa: BLE001 - the point is what the message says
        channel.last_error = f"{type(error).__name__}: {error}"
    notes = json.dumps({"status": status, "last_error": channel.last_error}, ensure_ascii=False)
    logs = "".join(H.log_text(name) for name in H.log_names())
    leaked_log = TOKEN in logs
    note("F7-token", "PASS" if TOKEN not in notes and not leaked_log else "FAIL",
         f"token in status/errors={TOKEN in notes}; token in data/logs={leaked_log} | {notes[:160]}")

    H.save_transcript("F-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
