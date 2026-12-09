# Text her (Telegram)

Hearthside can answer you on Telegram, in text, with the **same character, memory and conversation history** as her
stage. This is a separate, optional service (`python -m messengers`) that the launcher starts beside her other
services. It is off by default and it reaches Telegram by **long polling**: nothing of hers listens on a public port
and there is no webhook.

Only private chats, from numeric user ids you allow, are ever read. Groups, channels, bots and forwarded messages are
ignored before they reach her brain.

## 1. Create the bot

1. In Telegram, open **@BotFather**.
2. Send `/newbot`, pick a name and a username ending in `bot`.
3. BotFather answers with a token like `123456789:AAH…`. That token **is** the bot: anyone holding it can read the
   bot's messages. Never paste it in a chat, an issue or a screenshot.

## 2. Find your numeric id

Telegram ids are numbers, not usernames. Two easy ways:

- Message **@userinfobot** (or **@RawDataBot**) and it answers your id.
- Or ask Hearthside: with the allowlist still empty, she stays silent, so use the bot above (the service logs the id of
  every stranger it turned away in `data/logs/messengers.log`, without the message text).

## 3. Switch it on

In her page: **Settings → Text her**.

- **Telegram**: on.
- **Bot token**: paste the token. The field is write-only: it is stored in `config/settings.json` (mode 0600, git
  ignored) and is never sent back to the page, logged or shown in a diagnostic. Leave it empty on a later save to keep
  the saved token.
- **Allowed user ids**: your numeric id, comma separated. **Empty means nobody** — the service answers no one.
- **Save**, then **restart the stack** (`hearthside start`): enabling or disabling the channel starts or stops the
  service. The allowlist and the token apply without a restart (the service reloads `config/messengers.json` when the
  file changes).
- **Send test message** asks the running service to send one line to the first allowed id.

To remove the token entirely, delete `"telegram_token"` from `config/settings.json` → `messengers` (Settings → Text her
only replaces a token; an empty field keeps the saved one).

The same settings live in `config/messengers.json` (copy `config/messengers.example.json`); the token lives only in
`config/settings.json` under `"messengers": {"telegram_token": "…"}`.

## 4. Say hello

Open your bot in Telegram and send a message. While she thinks you see the *typing* action; her answer arrives as
plain text, with the emotion tags and sound-effect tags removed (nothing is spoken for a text turn: no voice, no
lip-sync, no sound effects).

## What leaves the machine

- **To Telegram:** the messages you send to the bot and her replies, through `api.telegram.org` (HTTPS). That is the
  only new outbound destination this integration adds.
- **Nowhere else:** her model requests, memory and persona stay exactly as they are for the stage; a Telegram turn is
  the same turn the page sends, through the same brain.
- **Nothing inbound:** no webhook, no public port. Her new local port (default `5211`) is a status endpoint the launcher
  and her page read, bound to `127.0.0.1`.

## Security, in one paragraph

Default deny. Only `private` chats are read, only from ids in `allowed_user_ids`, never from a bot, never a forwarded
message, and never a non-text message in v1 (voice notes, photos and files get one polite refusal). An empty allowlist
lets nobody through and strangers get no answer at all. Message text is untrusted input exactly like the page's: it
goes through the same turn, the same tool clerk and the same approval flow, so a Telegram message can never trigger a
tool action the page could not, and it cannot approve a tool request (approvals stay on her page). Message length is
capped (4000 characters by default) and there is a per-user rate limit (10 messages a minute by default).

## Concurrency

Telegram messages are handled one at a time — the service waits for the reply before fetching the next update — so two
Telegram messages never race each other. A Telegram message that arrives while a voice or page turn is still running
follows the existing rule: the newest input wins, and a turn that has not started speaking yet is dropped. If her voice
is already playing, the turn is kept and the Telegram turn follows it.

In that overlap each turn keeps its own reply form: a turn's channel and voice live in the turn itself
(`brain/turn.py`'s `_TurnRun`, set from the message that started it), never in the newest message's process-wide values.
A page turn therefore still gets the spoken `about four sentences` note and a Telegram turn still gets the long text,
even when the two build their prompt at the same moment; the same holds for the silence clock, which only waits for
the voice of a spoken turn. `tests/test_turn_channels.py` starts the two turns together, five times, and checks exactly
that (it fails if the values are read from `brain/state.py`'s `_CURRENT_CHANNEL` / `_CURRENT_VOICE` instead).

## Testing against a fake Bot API

`HEARTHSIDE_TELEGRAM_API_BASE` replaces `https://api.telegram.org` as the Bot API's root (default: unset, the real
one). It exists so a test can talk to a local stand-in end to end, and so a mirror can be used: the service reads it on
every call, an operator sets it in the environment that starts `python -m messengers`, and it is never shown on the page,
in `/status` or in a health row (only the token's presence ever is). `tests/_telegram_fake.py`'s `serve_bot_api()` is
such a stand-in.

## Troubleshooting

| Symptom | What to look at |
| --- | --- |
| `hearthside check` says *no bot token saved* | Settings → Text her, or `settings.json → messengers.telegram_token`. |
| *no allowed user id: nobody can message her* | Add your numeric id (step 2). The list is reloaded live. |
| The status line says *Unauthorized* / *Not Found* | The token is wrong or was revoked by BotFather (`/revoke`). Save the new one. |
| Connected but no answer | `data/logs/messengers.log`, then the brain's own log: the service answers *I can't reach my thoughts right now* when the brain is down. |
| Nothing arrives | Is Text her on **and** the stack restarted? The service only runs when it is enabled at start. |
| *Conflict: terminated by other getUpdates request* | Another copy of the bot is polling with the same token (a second Hearthside, or a script). Stop one. |
| Her replies are in the long form | That is intended: a text turn is not spoken, so she isn't told to keep it to four sentences. |

## Scheduled remarks (proactive)

`telegram.proactive: true` lets a reflection-initiated remark (her quiet-hours remark after a silence, when
`idle_reflection` / `auto_open_from_reflection` are on) also reach your chat. It is **off** by default, never plays a
sound (`disable_notification`), obeys `quiet_hours` (`"22:00-07:00"`, a window may wrap midnight) and a hard
`daily_cap` (6 a day by default). The count is kept in memory, so a restart starts the day over.

## Limits of v1

- Text only: voice notes, images, files, stickers and locations get one polite refusal.
- One channel: Telegram. The `messengers/` package keeps a small channel interface, so a Discord adapter fits behind
  it without touching the brain.
- No message editing, no reactions, no replies-to, no inline buttons.
- Turning the channel on or off needs a restart of the stack; the allowlist, the token and the proactive switches apply
  live.

This adapter was written from scratch for Hearthside's architecture; no third-party project's code was copied.
