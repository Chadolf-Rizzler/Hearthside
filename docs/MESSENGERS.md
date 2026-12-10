# Text her (Telegram)

Hearthside can answer you on Telegram, in text, with the **same character, memory and conversation history** as her
stage. This is a separate, optional service (`python -m messengers`) that the launcher starts beside her other
services.

It runs as a **userbot**: a signed-in Telegram account of her own, through [Telethon](https://docs.telethon.dev/), not
a bot created by @BotFather. You message that account from your personal account and she answers there. It is off by
default, and it uses Telegram's own **long polling** update stream: nothing of hers listens on a public port and there
is no webhook.

Only private chats, from numeric user ids you allow, are ever read. Groups, channels, bots and forwarded messages are
ignored before they reach her brain.

## 1. Create a Telegram application

A userbot signs in with an api_id and an api_hash, which belong to an application, not to the bot:

1. Open **https://my.telegram.org** and log in with the account the userbot will use.
2. **API development tools** → create an application (any name); it answers with an `api_id` (a number) and an
   `api_hash` (a long string).
3. Those two values let a program act as the account. Never paste them in a chat, an issue or a screenshot.

## 2. Log in once

From the Hearthside folder, in the app environment:

```
python -m messengers.login
```

It asks for the `api_id`, the `api_hash`, the account's phone number (international format), the login code Telegram
sends, and the two-step password when the account has one. The resulting Telethon `StringSession` is written to
`config/settings.json` → `messengers` (mode 0600, git ignored); it is never printed, never sent to the page and never
put in a log. The phone number is not stored.

To sign out, delete `telegram_session` from `config/settings.json` → `messengers` (and, to be sure, terminate the
session in Telegram: Settings → Devices). The next `start` will not run the channel.

## 3. Switch it on

In her page: **Settings → Text her**.

- **Telegram**: on.
- **Allowed user ids**: your numeric id, comma separated. **Empty means nobody** — the service answers no one.
- **Save**, then **restart the stack** (`hearthside start`): enabling or disabling the channel starts or stops the
  service. The login and the allowlist apply without a restart (the service reloads `config/settings.json` and
  `config/messengers.json` when they change).
- **Send test message** asks the running service to send one line to the first allowed id.

Telegram ids are numbers, not usernames. Two easy ways to find yours:

- Message **@userinfobot** (or **@RawDataBot**) from your account and it answers your id.
- Or ask Hearthside: with the allowlist still empty, she stays silent, so use the bot above (the service logs the id of
  every stranger it turned away in `data/logs/messengers.log`, without the message text).

The same switches live in `config/messengers.json` (copy `config/messengers.example.json`); the login lives only in
`config/settings.json` under `"messengers": {"telegram_api_id": …, "telegram_api_hash": "…", "telegram_session": "…"}`.

## 4. Say hello

Open the userbot's account in Telegram from your own account and send a message. While she thinks you see the *typing*
action; her answer arrives as plain text, with the emotion tags and sound-effect tags removed (nothing is spoken for a
text turn: no voice, no lip-sync, no sound effects).

## What leaves the machine

- **To Telegram:** the messages you send the account and her replies, through Telegram's own servers (MTProto), plus
  the login and the update stream. That is the only new outbound destination this integration adds.
- **Nowhere else:** her model requests, memory and persona stay exactly as they are for the stage; a Telegram turn is
  the same turn the page sends, through the same brain.
- **Nothing inbound:** no webhook, no public port. Her new local port (default `5211`) is a status endpoint the launcher
  and her page read, bound to `127.0.0.1`.

## Security, in one paragraph

The saved session **is** the account: anyone who can read `config/settings.json` can read its messages and send as it.
Keep the file 0600, keep it out of backups you do not control, and revoke the session in Telegram if it leaks. Default
deny: only `private` chats are read, only from ids in `allowed_user_ids`, never from a bot, never a forwarded message,
and never a non-text message in v1 (voice notes, photos and files get one polite refusal). An empty allowlist lets
nobody through and strangers get no answer at all. Message text is untrusted input exactly like the page's: it goes
through the same turn and the same tool clerk, so a Telegram message can never trigger a tool action the page could
not: the clerk still needs a quote from the message itself. That includes asking her to build a tool server — an
allowlisted sender asking for one gets it, exactly as on the page. Message length is capped
(4000 characters by default) and there is a per-user rate limit (10 messages a minute by default).

## Concurrency

Telegram messages are handled one at a time — the service waits for the reply before taking the next message — so two
Telegram messages never race each other. A Telegram message that arrives while a voice or page turn is still running
follows the existing rule: the newest input wins, and a turn that has not started speaking yet is dropped. If her voice
is already playing, the turn is kept and the Telegram turn follows it.

In that overlap each turn keeps its own reply form: a turn's channel and voice live in the turn itself
(`brain/turn.py`'s `_TurnRun`, set from the message that started it), never in the newest message's process-wide values.
A page turn therefore still gets the spoken `about four sentences` note and a Telegram turn still gets the long text,
even when the two build their prompt at the same moment; the same holds for the silence clock, which only waits for
the voice of a spoken turn. `tests/test_turn_channels.py` starts the two turns together, five times, and checks exactly
that (it fails if the values are read from `brain/state.py`'s `_CURRENT_CHANNEL` / `_CURRENT_VOICE` instead).

## Testing offline

`tests/_telegram_fake.py` holds a fake userbot client (the same `me`/`updates`/`send_message`/`send_typing` face the
channel uses), so the messenger tests run with no account, no network and no Telethon installed. `messengers/telegram/
user.py` imports Telethon only when a client is built, which is what keeps that possible.

## Troubleshooting

| Symptom | What to look at |
| --- | --- |
| `hearthside check` says *no userbot login saved* | Run `python -m messengers.login`, or check `settings.json → messengers`. |
| *telethon is not installed* | `python -m pip install telethon` in the app environment (it is in `requirements.txt`). |
| *the saved session is not signed in* | Run `python -m messengers.login` again; the old session was revoked or expired. |
| *no allowed user id: nobody can message her* | Add your numeric id (step 3). The list is reloaded live. |
| The status line says *AUTH_KEY_UNREGISTERED* / *SESSION_REVOKED* | The session was terminated (Telegram → Devices). Log in again. |
| Connected but no answer | `data/logs/messengers.log`, then the brain's own log: the service answers *I can't reach my thoughts right now* when the brain is down. |
| Nothing arrives | Is Text her on **and** the stack restarted? The service only runs when it is enabled at start. |
| *A wait of N seconds is required (caused by SendMessageRequest)* | A flood limit: the channel waits and retries by itself. Slow down. |
| Her replies are in the long form | That is intended: a text turn is not spoken, so she isn't told to keep it to four sentences. |

## Scheduled remarks (proactive)

`telegram.proactive: true` lets a reflection-initiated remark (her quiet-hours remark after a silence, when
`idle_reflection` / `auto_open_from_reflection` are on) also reach your chat. It is **off** by default, never plays a
sound (`silent`), obeys `quiet_hours` (`"22:00-07:00"`, a window may wrap midnight) and a hard `daily_cap` (6 a day by
default). The count is kept in memory, so a restart starts the day over.

## Limits of v1

- Text only: voice notes, images, files, stickers and locations get one polite refusal.
- One channel: Telegram. The `messengers/` package keeps a small channel interface, so a Discord adapter fits behind
  it without touching the brain.
- No message editing, no reactions, no replies-to, no inline buttons.
- Turning the channel on or off needs a restart of the stack; the login, the allowlist and the proactive switches apply
  live.
- One Telegram account: the userbot's session is one login. Two Hearthside stacks must not share it.

This adapter was written for Hearthside's architecture; Telethon is used as its own library, and no third-party
project's code was copied.
