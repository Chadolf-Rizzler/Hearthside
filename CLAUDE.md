# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

Steps 1 (engine skeleton), 2 (text conversation), 3 (emotions, reply format, languages), 4 (long-term memory), 5 (reminders), 6 (voice), 7 (avatar and scene, Live2D and VRM), 8 (reference documents), 9 (MCP tools, muse, relationship level) 10 (Telegram, PWA and phone notifications, launcher, installer) and 11 (Hermes agent) are done; see `docs/PROGRESS.md`. The spec is `docs/FEATURES.md` (in French).

## Commands

- Install: `uv sync` (with speech recognition: `uv sync --extra voice`; phone notifications: `--extra push`)
- Run: `uv run python -m hearthside` (serves http://127.0.0.1:8765; env `HEARTHSIDE_PORT`, `HEARTHSIDE_CONTENT`, `HEARTHSIDE_DATA`, `HEARTHSIDE_REMOTE` for a private-network HTTPS proxy name)
- Tests: `uv run pytest`
- Launcher: `uv run python -m hearthside.launch check|start|stop|status` (services in `data/launcher.json`)
- Installer: `./install.sh [--check] [--cpu] [--only core,voice,tts,push] [--yes]` (`python -m hearthside.install`)

## Layout

- `src/hearthside/content.py`: schemas, generic loader, fallback, hot reload. Add a content category in `CATEGORIES`.
- `src/hearthside/defaults/`: built-in fallback content, seeded into `content/` (gitignored) on first launch. A test requires it to load without errors.
- `src/hearthside/app.py`: routes, origin and host checks. `atomic.py`: atomic writes and quarantine for every data file.
- `llm.py`: OpenAI-compatible client and `Role` (url/key/model/timeout). `settings.py`: `data/settings.json`, the model roles. `chat.py`: turns (fast then optional considered draft), preemption, history, timings. `packs.py`: pack export/import.
- `expression.py`: the reply format (`[emotion]`, `{sound}`, `<thought>`, `[lang:..]`), its streaming parser, and the format doc generated from the emotion set. `check_languages.py`: translation completeness (`uv run python -m hearthside.check_languages`).
- `memory.py`: long-term memory in `data/memory.db` (SQLite + FTS5): the memory writer (background, cursor committed with the memories), quote grounding, corrections chain, forget, hybrid recall (keywords + optional `embeddings` role).
- `reminders.py`: reminders in `data/reminders.json` (wall times in the user's zone, outbox until the page confirms), the scheduler, the delivery `Channel` cascade, the steward run after a reply containing `[remind]`. `Chat.speak()` makes the companion speak first; the page listens on `GET /api/events` (SSE).
- `voice.py`: speech synthesis (relayed to a fish-speech server's `/v1/tts`, `Settings.tts`) and recognition (faster-whisper, optional extra `voice`). The page owns all audio (mic, speech detection, playback, barge-in) in `web/app.js`; speech detection is Silero VAD v6.3 (`web/vendor/silero_vad-6.3.onnx`, sha256 `f6f4407b…9b31`) run by onnxruntime-web 1.31.1 (`web/vendor/onnxruntime-web-1.31.1/`, wasm only, one thread), falling back to the energy threshold if either fails to load; nothing voice-related is on a chat turn's path. `check_voice.py`: voice pack check (`uv run python -m hearthside.check_voice`).
- `avatar.py`: emotion → expression/motion mapping (`resolve`: name or `Emotion.expression` hint, then the register, then the emotion's `face`), what the page needs to draw an avatar (`describe`), import of a model zip, removal, manual corrections. Model inspection (`inspect_live2d`, `inspect_vrm`, `check_avatars`) is in `content.py`. The page side is `web/scene.js` (one driver per model type behind `place/resize/emotion/mouth/destroy`; VRM in `web/vrm.js`); libraries in `web/vendor/`, Live2D Cubism Core supplied by the user into `data/vendor/`.
- `documents.py`: reference documents. Collections (`Settings.collections`) of the user's folders, indexed in place into `data/documents.db` (SQLite + FTS5, derived: rebuilt if corrupt); sensitive/hidden files skipped; text, code, HTML (visible text), PDF via `pdftotext`, scanned pages via `pdftoppm` + `tesseract` (system tools, optional); periodic rescan; gate before searching, hybrid search, cleaned excerpts in an engine note with the last user message; volume limits listed in the settings page. SQLite opening and the rank fusion are shared with `memory.py` (`open_db`, `fuse`, `cosine`).
- `tools.py`: MCP tools. Hand-written stdio JSON-RPC client (`Connection`), servers in `Settings.tools` (changed through `/api/tools` only: env values are secrets, masked in errors), isolated mode (only PATH and a private home), the steward run after a reply containing `[tool]` (quote-grounded, capped, `memory.turn_words`/`quoted` shared with reminders), retry once then rest, results announced through `Chat.speak()` when calm. Test server: `tests/fixtures/fake_mcp.py`.
- `muse.py`: private thoughts (muse role). Runs after a silence (`Settings.muse_frequency`), never while busy or while the page says it is speaking (`POST /api/voice/speaking`, `Chat.speaking`), at most once per user message; journal in `data/muse.json`; hints/plan go with the next reply as an engine note; an urge to speak goes through `Chat.speak()`; `[muse]` from the considered stage runs it early.
- `relationship.py`: relationship level. Levels (names, thresholds, tone, avatar reaction) are content (`content/relationships/`); counts in `data/relationship.json`. Counted only in `Chat.send()` (messages and distinct days, capped per day), never lowered by itself, changed otherwise only through `/api/relationship`. The tone goes in the system prompt with a fixed line that limits and safety rules do not change.
- `telegram.py`: the messaging channel. Bot API long polling (`getUpdates`, never a webhook), `Settings.telegram` (changed through `/api/telegram` only: the token is in every request URL, so httpx's request log is silenced and errors are codes). Only allowed numeric ids in a private chat, own text only; turns go through `Chat.send()` and are mirrored to the page over SSE. A reminder `Channel` (cascade: visible page, messaging, hidden page; `POST /api/page` reports visibility) and the `relay` for muse/tool messages when no page is on screen (consent, quiet hours, daily cap). State in `data/telegram.json`.
- `hermes.py`: the external Hermes agent (Runs API: `POST /v1/runs`, `GET /v1/runs/<job>?cursor=`, `POST /v1/runs/<job>/controls`, `GET /health`). Built-in steward tools `hermes-agent.ask/answer/stop` in `Tools.available()` (server `None`; same quote check and cap). `Settings.hermes` (changed through `/api/hermes` only: the key is a header, errors are codes). Tasks in `data/hermes.json`; a loop follows the running ones, grants permission requests at once, and hands questions and ends to `tools.results` (announced when calm, back to where it was asked, like tool results). Questions: `clarification` events and `pending`; a new report ending with "?" only when the agent never sends `pending`. Page: the "Agent" section of the home page (SSE `hermes`). Test fake: `tests/fixtures/fake_runs.py` (an httpx handler).
- `push.py`: Web Push (optional extra `push`): VAPID key and subscriptions in `data/push.json`, a reminder `Channel` after the visible page. `web/sw.js` is served at `/sw.js` with a fingerprint of the web files (`app._web_version`): a new version waits until the page's "Update now"; `/api/*` is never cached; `/offline` when the computer is unreachable.
- `launch.py`: the launcher. Services from `data/launcher.json` plus Hearthside last, started in `needs` order with health waits, watched and restarted (capped), pid files in `data/run/` only signalled when `/proc/<pid>/cmdline` still matches, the preflight review (`preflight`, `report`). Test service: `tests/fixtures/fake_service.py`.
- `install.py`: the installer. Pinned model files (`MODELS`: revision, size, sha256), resumable verified downloads (`download`: `.part` + Range, renamed only once verified), fish-speech v1.5.1 setup, writes the speech server into `data/launcher.json` and fills settings only while they are at their defaults.
- An item's files live in `content/<category>/<id>/`; references are relative to that folder (`Strict.assets()`).

## What Hearthside is

A local voice companion: an animated avatar (Live2D, VRM planned), long-term memory, reminders, retrieval over the user's own documents, pluggable tools (MCP), and a Telegram channel. It runs on the user's machine against any LLM server they pick.

The core design rule is **engine vs. content**. The engine provides conversation, memory, voice, avatar and tools. Everything that defines the agent's identity (languages, emotions/registers/sound effects, avatar, UI style, voices, personality, relationship-level texts) lives in user-editable files (JSON/text) and can be bundled into shareable "packs". Consequences for any implementation:
- Never hardcode identity content in engine code.
- Validate content files on load, with errors that name the file and field.
- Invalid or missing content falls back to a default and must never crash the app.
- Optional features are isolated: one missing feature must not stop the others.

## Architecture concepts from the spec (cross-cutting)

- **LLM roles**: fast reply, considered reply, private thoughts ("muse"), and memory writer. Each role has its own server URL, key and model.
- **Two-stage replies**: a fast answer, then a considered one. The newest user message preempts unspoken older ones. Barge-in interrupts speech mid-sentence. One turn failing never takes down the app.
- **Muse**: a slower background thinker that triggers after silence and keeps a journal. It produces hints, plans and occasional urges to speak first. It is suppressed while the companion is speaking or generating.
- **Memory is evidence-based**: every memory cites exact conversation quotes. It separates facts, hypotheses, roleplay and the companion's own statements. Corrections keep their history. Writes must be durable: a crash loses or duplicates nothing. Corrupt data is quarantined, not used.
- **Tool calls go through a "steward"**: the companion replies first, then the steward decides on tool calls. Each call must be grounded in a verified quote of the user's own words, and calls per turn are capped.
- **Untrusted text**: document snippets, reminder text, tool output and messages must never change instructions or the relationship level. Sanitize document snippets against prompt injection.
- **Security baseline**: local by default. Every state-changing request is checked against cross-site origins. Secrets never appear in logs or responses. Data files use atomic writes.
- **Interface language and agent speaking language are separate settings.** A language is added with one JSON file that holds both UI strings and speech guidance, and missing keys fall back to a reference language.

Accepted limitations (by design, don't "fix" without asking): no built-in auth or encryption, no human approval before tool use, auto-approved permissions for the external Hermes agent, messaging and phone notifications through third-party servers (Telegram, browser push services), remote access that trusts the whole private network.
