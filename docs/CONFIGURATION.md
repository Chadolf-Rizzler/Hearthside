# Configuration reference

Hearthside has three JSON configuration files, all in `config/`:

| File | Holds | Template | Committed |
| --- | --- | --- | --- |
| `config/settings.json` | Identity, ports, models, the model server, the tool layer's switch, reminders, documents, the voice map, secrets | `config/settings.example.json` | no (git-ignored) |
| `config/mcp_servers.json` | MCP servers for the tool layer | `config/mcp_servers.example.json` | no |
| `config/messengers.json` | Telegram switches, allowlist, limits | `config/messengers.example.json` | no |

All three are written atomically and, on a filesystem with permissions, mode **0600**. The setup creates
`settings.json` from the example on the first run, `messengers.json` from its own example (off, never overwritten) and
`mcp_servers.json` when it finds a usable Hermes key. The page rewrites `settings.json` and `messengers.json` when you
save them.

`config/settings.example.json` is the default document (the setup copies it for a fresh install):

```json
{
  "app_python": "envs/app/bin/python",
  "brain_port": 5202,
  "chat_port": 53000,
  "stt": { "device": "cuda:0", "model": "large-v3-turbo", "compute_type": "float16" },
  "tts": { "port": 8002 },
  "embedder": { "port": 8011, "model": "BAAI/bge-m3", "device": "cuda" },
  "app": {
    "user_name": "User", "user_language": "en", "persona_name": "Companion",
    "timezone": "Europe/Paris", "idle_reflection": true, "auto_open_from_reflection": true,
    "silence_remarks": "normal", "city": "", "onboarded": false
  },
  "tools": { "enabled": true },
  "scheduler": { "enabled": true, "max_active": 50, "missed_age_minutes": 720, "max_creates_per_hour": 20 },
  "knowledge": {
    "enabled": false, "folders": [],
    "ocr": true, "ocr_languages": "", "collections": {}
  }
}
```

The example does **not** contain the `llm`, `voice_map`, `services` or `messengers` sections. They are added when you
use the corresponding feature (the welcome form writes `llm`, and its optional Telegram fields write `messengers`;
saving the voice map writes `voice_map`). The Telegram switches and the allowlist live in `config/messengers.json`,
created from `config/messengers.example.json` by the setup. Everything below is what the code actually reads, including
keys that never appear in the example.

## `config/settings.json`

### Top level

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `app_python` | string | `envs/app/bin/python` | The interpreter the launcher runs the brain, speech gateway and embedder with. A relative path is resolved from the Hearthside folder; `bin/python` and Windows' `Scripts\python.exe` are both read, whichever layout exists (the launcher, the voice setup and My tools share that rule). Missing → the launcher refuses to start. |
| `brain_port` | int | `5202` | Brain (Flask + Socket.IO). The launcher passes it as `HEARTHSIDE_BRAIN_PORT`. |
| `chat_port` | int | `53000` | Speech gateway and the web page. Must differ from the other ports, all between 1024 and 65535. |
| `stt.device` | string | `cuda:0` | faster-whisper device. A value starting with `cpu` switches the defaults to CPU. |
| `stt.model` | string | `large-v3-turbo` (GPU) / `small` (CPU) | Whisper model name or path. |
| `stt.compute_type` | string | `float16` (GPU) / `int8` (CPU) | faster-whisper compute type. |
| `tts.port` | int | `8002` | Voice server. |
| `embedder.port` | int | `8011` | Memory embedder. |
| `embedder.model` | string | `BAAI/bge-m3` | Embedding model (a Hugging Face id or a local folder). |
| `embedder.device` | string | `cuda` | `cuda` or `cpu`; `fp16` on a GPU, `fp32` on the CPU. Vectors are always cut to 768 dimensions. |

The launcher rejects a configuration where two of the four ports are equal or any is outside 1024–65535:
`Use distinct ports between 1024 and 65535.`

### `app` — identity, clock, memory rendering, voice timing

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `user_name` | string | `User` | The name she calls you; used in prompts, memory rendering and the tool dialogue. |
| `persona_name` | string | `Companion` | The character's display name, everywhere (brain, contract, memory, pages). Changing it hot-applies for prompts; memory rendering picks it up fully after a restart. |
| `user_language` | string | `en` | The language you speak: one of the dictionary codes whose `_meta.speech` is true (the supported set is `en`, `fr`, `ja`, `ko`). It is the recogniser's language and her reply language when a message is too short to name one (she always answers in the language of your message, there is no setting for that). An unknown value reads as `en`. |
| `timezone` | IANA name | `Asia/Tokyo` when missing or invalid | Her clock: prompt times, memory dates, idle rhythm. `Europe/Paris` in the example. |
| `city` | string | `""` | The `{city}` of her prompts. Empty is allowed. |
| `onboarded` | bool | `false` | Set true by the welcome form; false shows it again. |
| `idle_reflection` | bool | `false` (example: true) | Runs the reflection tier after a silence. |
| `auto_open_from_reflection` | bool | `false` (example: true) | Lets the reflection's `speak` channel start a turn where she talks first. |
| `silence_remarks` | `"normal"` \| `"rare"` \| `"off"` | `normal` | How often she remarks on a silence: after ~30 s, after ~90 s, or never. |
| `history_thought_turns` | int | `3` | How many turns of reflection thought ride in the prompt. |
| `history_gap_minutes` | int | `20` | A longer gap splits the conversation history into sessions. |
| `deep_waits_for_commit` | bool | `true` | A speculative turn's deep pass waits for the speech server's commit. |
| `speculative_deep_wait_s` | float | `2.0` | How long it waits before starting anyway. |
| `tts_first_audio_timeout_ms` | int | `2000` (500–60000) | No first audio after a request: treat it as arrived and protect the turn. Capped at the sentence timeout. |
| `tts_sentence_timeout_ms` | int | `10000` (500–60000) | A sentence with no audio in this time is skipped so the queue cannot stall. |
| `memory_language` | string | follows `user_language` | Overrides the language memory is rendered in. Leave it empty: only the renderer's built-in label sets are accepted, and any other value falls back to English. |
| `memory_block_header` | string | built-in header | Text placed before the memory block. |
| `surface_memory_chars` | int | `2000` | Character budget of the smaller memory rendering the surface pass gets. |
| `memory_budget_chars` | int | `3600` | Character budget of the deep/reflection memory rendering. |
| `memory_fact_packets` | int | `4` | Fact groups a retrieval considers. |
| `memory_event_candidates` | int | `5` | Original-event candidates a retrieval considers. |
| `memory_profile` | `"live"` \| `"validation"` | `live` | Which profile folder under `data/memory/` is used. |
| `embedding_model` | string | `bge-m3-d768` | The tag stored in a profile's `embedding.json`; must match the vectors. |
| `embedding_url` | URL | `http://127.0.0.1:8011` | Where the brain posts embeddings (the launcher passes `HEARTHSIDE_EMBEDDING_URL`). |
| `memory_auto_retry` | bool \| object | `true` | Retry transiently failed memory jobs. `false` blocks them; an object takes `enabled`, `max_attempts` (0–10) and `backoff_s` (1–10 delays, 1–86400 s). |
| `memory_persist_delay_s` | float | `120` | How long a snapshot write may wait for a quiet moment. |
| `recent_turns` | int | `15` | Turns in the prompt's recent-history window. |
| `history_window_step` | int | `5` | Step when the window has to shrink. |
| `recent_chars` | int | `20000` | Character cap of the recent-history window. |
| `followup_query_chars` | int | `160` | A shorter message may be treated as a follow-up and anchored on the previous turn. |
| `followup_anchor_lookback` | int | `6` | How many earlier turns the anchor may look at. |
| `followup_reachback_max_chars` | int | `100` | Only a recall-style follow-up this short reaches back further. |
| `followup_anchor_min_chars` | int | `40` | Minimum length of a substantive anchor turn. |

### `llm` — the model server (one OpenAI-compatible address)

Created by the welcome form or by **Settings → Models by role**.

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `base_url` | URL | `http://127.0.0.1:1234/v1` | The server. No path means `/v1`; a pasted `/chat/completions` or `/models` is trimmed. Credentials and query strings are refused. |
| `api_key` | string | `""` (many local servers need none) | Sent as a bearer token. Plain visible ASCII only. `LLM_API_KEY` in the environment wins over the file and is never written back. |
| `models` | list of `{name, chat_template_kwargs?, thinking_tokens?}` | `[]` | The models offered. `chat_template_kwargs` is passed through; `thinking_tokens` is a whole number ≥ 0. |
| `providers` | object `{role: {base_url, api_key, models, detected_at}}` | absent | One provider per role, when the four roles run on different servers. |
| `selections` | `{surface, deep, reflection, memory_write}` | `{}` | The model serving each role. All four roles are selected together. |
| `timeouts` | object `{connect_s, first_byte_s, total_s}` | `{10, 60, 300}` | How long one model call may wait: to connect (1–120 s), for the first byte (1–600 s) and for an answer as a whole (5–3600 s; a non-streaming completion, such as the memory writer's, waits up to `total_s` for that one answer). Each value is clamped to its range, so no setting disables the guard; a call that misses one ends the turn with a translated error instead of hanging. |
| `detected_at` | ISO timestamp | — | Written by a detect; informational. |

The four roles are `surface` (cheap triage), `deep` (her actual reply), `reflection` (the slow thinking tier) and
`memory_write` (fact extraction). A model name typed by hand is kept even when `GET /models` does not list it.

A provider that accepts the connection and then sends nothing is the one failure the page cannot see by itself: the
timeouts above bound it (a `ReadTimeout` at `first_byte_s`, then `total_s` for a trickling answer), the turn ends with
the translated `use.dialog.model_timeout` error, and the call's in-flight entry is released so `/api/llm/use` answers
again. A provider that dies mid-stream is released the same way. `POST /api/llm/use` with `X-Hearthside-Force: 1`
(Unlock) switches even while an entry is still counted, and logs what it released.

### `tools` — the MCP tool layer

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | bool | `false` when the section is absent | Master switch. Off means no tool server is contacted and no clerk runs. |
| `clerk_role` | `"surface"` \| `"deep"` \| `"reflection"` \| `"memory_write"` | `surface` | Which model slot runs the post-speech clerk. |
| `limits.max_calls_per_turn` | int | `3` (1–10) | Tool calls the clerk may dispatch per turn. |
| `limits.call_timeout_s` | number | `20` (3–120) | One MCP call's timeout. |
| `limits.poll_interval_s` | number | `2.5` (1–30) | How often running jobs are polled. |

The servers themselves live in `config/mcp_servers.json`, not here.

### `scheduler` — reminders (on by default)

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | bool | `true` | The off switch: no reminder is created, fired or delivered. |
| `max_active` | int | `50` (1–500) | Hard cap on reminders waiting. |
| `missed_age_minutes` | int | `720` (0–10080) | A reminder that came due while the stack was off is delivered at start-up when it is younger than this; older ones are dropped and listed as missed. |
| `max_creates_per_hour` | int | `20` (1–200) | Creation rate limit, so a model that transcribes too eagerly cannot fill the file. |

The document is read with the same mtime gate as the other sections: a save on the page applies without a restart,
and a torn file keeps the last good version. Reminders themselves live in `data/scheduler/reminders.json`
(atomic writes, git-ignored with `data/`), not here.

### `knowledge` — her documents (off by default)

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | Master switch: indexing, retrieval and the prompt block. |
| `folders` | list | `["~"]` | Folders she reads in place — absolute paths (`~` expanded), at most 20. Each one is a collection; the default is your home folder, and `[]` reads only the upload inbox. `data/rag/` always keeps the index. |
| `ocr` | bool | `true` | Read PDF pages that have no text layer with poppler + tesseract, when both are installed. |
| `ocr_languages` | string | `""` | `tesseract -l`, e.g. `"fra+eng"`; `""` uses tesseract's own default. |
| `collections` | object | `{}` | `{"recipes": {"enabled": false}}`: a collection switched off is still indexed but never retrieved from. |
| `scan_minutes` | int | `10` (0–1440) | Background folder scan interval; `0` means only on demand (Reindex now, an upload). |
| `top_k` | int | `5` (1–20) | Chunks offered to the prompt. |
| `min_score` | float | `0.35` (0–1) | Score a chunk must reach (70% cosine + 30% normalised BM25; the cosine alone when the query shares no word with the corpus). |
| `budget_chars` | int | `1800` (200–8000) | Character budget of the deep/reflection reference block (about 450 tokens). |
| `surface_budget_chars` | int | `700` (0–4000) | Character budget of the smaller block the surface pass gets. |
| `max_documents` | int | `500` (1–5000) | Documents indexed. |
| `max_document_bytes` | int | `4000000` (1024–50000000) | Largest accepted document. |
| `max_chunks_per_document` | int | `400` (1–5000) | Chunks per document. |
| `max_chunks` | int | `8000` (1–100000) | Chunks in the whole index. |

Numeric values outside their range are refused, not silently clamped. Vectors are 768-dimensional (bge-m3), stored
under `data/rag/`, separate from the conversation memory: clearing one does not touch the other.

### `voice_map` — the old-voice emotion remap

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | bool | `true` (also when the section is absent) | Rewrites a leading V2 `【register_emotion】` tag into one of the 67 flat V1 ids before the text reaches the voice server. The `emotion` reported to the page and the avatar is untouched. |
| `map` | object `{v2_key: v1_id}` | the shipped default map | Cells are validated against both vocabularies; bad entries are ignored. |

### `services` — extra processes

| Key | Type | Effect |
| --- | --- | --- |
| `<name>.enabled` | bool | Whether the launcher starts it (default true when the entry exists). |
| `<name>.command` | list of strings | Required. A relative path is resolved from the Hearthside folder. |
| `<name>.cwd` | string | Working directory (default the Hearthside folder). |
| `<name>.env` | object | Extra environment variables. |
| `<name>.health` | URL | Health check (`/health` style JSON). |
| `<name>.port` | int | Alternative: a TCP port that must accept a connection. |
| `<name>.timeout_s` | int | Start timeout (default 60). |
| `<name>.after` | string | Name of another service that must be up first. |
| `<name>.url` | string | Shown in the console and the page. |

The voice server and the messenger service are not configured here; they are added from `tts.port` and
`config/messengers.json`.

### `messengers` — the Telethon login

| Key | Type | Effect |
| --- | --- | --- |
| `telegram_api_id` | int | The Telegram application's id (my.telegram.org). Written by `python -m messengers.login`. |
| `telegram_api_hash` | string | That application's hash. Never returned to the page. |
| `telegram_session` | string | The Telethon `StringSession` of the account. **It is the account**: delete it to sign the channel out. |

All three are written by `python -m messengers.login`; the page only shows whether a login is saved. Everything else
about Telegram lives in `config/messengers.json`.

## `config/messengers.json`

```json
{
  "enabled": false,
  "telegram": {
    "enabled": false,
    "allowed_user_ids": [],
    "proactive": false,
    "port": 5211,
    "quiet_hours": "",
    "daily_cap": 6,
    "max_message_chars": 4000,
    "messages_per_minute": 10
  }
}
```

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | Master switch for the messenger service. |
| `telegram.enabled` | bool | `false` | The Telegram channel. The service runs only when both switches are on *and* a Telethon login is saved. |
| `telegram.allowed_user_ids` | list of positive ints | `[]` | Numeric Telegram ids allowed to talk to her. **Empty means nobody.** Duplicates dropped, max 50. |
| `telegram.proactive` | bool | `false` | Lets a reflection-initiated remark reach the first allowed id (silently). |
| `telegram.port` | int | `5211` | Local status port, `127.0.0.1` only. Must be 1024–65535. |
| `telegram.quiet_hours` | `""` or `"HH:MM-HH:MM"` | `""` | A window (may wrap midnight) in which proactive remarks are not sent. |
| `telegram.daily_cap` | int | `6` (0–100) | Proactive messages per day; the count is in memory and resets on restart. |
| `telegram.max_message_chars` | int | `4000` (100–4000) | Longer incoming messages get one refusal. |
| `telegram.messages_per_minute` | int | `10` (1–60) | Per-user incoming rate limit. |

Saving from the page validates the document; a bad port or quiet-hours string is refused, not clamped.

## `config/mcp_servers.json`

```json
{
  "mcpServers": {
    "hermes": {
      "command": "python",
      "args": ["-m", "servers.hermes"],
      "cwd": ".",
      "autostart": { "command": "hermes", "args": ["gateway"] },
      "env": {
        "HERMES_URL": "http://127.0.0.1:8642",
        "HERMES_API_KEY": "PASTE-THE-API_SERVER_KEY-FROM-HERMES-.env",
        "HERMES_SESSION": "hearthside",
        "HERMES_PROVIDER": "llm",
        "HERMES_MODEL": "glm-5.3",
        "HERMES_INSTRUCTIONS": "You are working for {persona_name}, ..."
      },
      "enabled": false,
      "kind": "agent"
    }
  }
}
```

| Key | Effect |
| --- | --- |
| `command` | The stdio server's program. `python` / `python3` / `python.exe` means the brain's own interpreter (it has the `mcp` SDK). |
| `args` | Its arguments. |
| `cwd` | Working directory; a relative path is resolved from the Hearthside folder. |
| `env` | Extra environment variables for the process. |
| `url` | Use a remote server (streamable HTTP, falling back to SSE) instead of `command`. |
| `headers` | Headers for a remote server. |
| `enabled` | Per-server switch. A disabled server is never connected. |
| `kind` | `"agent"` marks the one personal task agent (only the name `hermes` is treated as an agent). |
| `scrub` | `true` starts the server with a minimal environment: only a short allowlist (`PATH`, `HOME`, `TEMP`, locale, …) plus the entry's own `env`, and never a variable that looks like a credential. Written by "My tools" for every server it registers. |
| `autostart` | `{command, args, cwd, env}` (or one command line) the launcher runs when the agent is not up. `%VARIABLES%` and `$VARIABLES` are expanded; a bare command name is looked up on `PATH`; a relative path is taken from the Hearthside folder. |

There is no per-tool policy and no approval step: every tool of an enabled server is callable. See
[SECURITY.md](SECURITY.md).

### The files "My tools" writes

Each server the builder creates lives in `servers/<name>/` (the name matches `^[a-z][a-z0-9-]{1,39}$`):

| File | Content |
| --- | --- |
| `server.py` | The FastMCP server, launched by file path over stdio. Shown verbatim in the page for review. |
| `README.md` | What the user asked for, and the review warning. |
| `requirements.txt` | Optional; written from the model's answer, never installed automatically. |
| `manifest.json` | `name`, `description`, `tools`, `created_at`, `created_by`, `status` (`draft` / `approved` / `disabled`), and the sha256 of every file. Any edit changes a hash and drops the server back to `draft`. |

Approval writes one entry into `config/mcp_servers.json`, with absolute paths. A draft approved from the Settings
page is switched **off**; a server created from chat (you asked her for it) is switched **on** and usable on her next
turn. The entry itself is the same:

```json
{
  "mcpServers": {
    "unit-converter": {
      "command": "/path/to/Hearthside/envs/app/bin/python",
      "args": ["/path/to/Hearthside/servers/unit-converter/server.py"],
      "cwd": "servers/unit-converter",
      "enabled": false,
      "kind": "mcp",
      "scrub": true
    }
  }
}
```

Re-approving a new version of an already-registered server sets its entry back to `"enabled": false`; switching it
on again stays the user's gesture (the chat path switches on what it just built). Disabling or deleting the server
from the page also cleans the entry.

## Ports

| Port | Process | Bound to | Default |
| --- | --- | --- | --- |
| 5202 | Brain (Flask + Socket.IO) | `127.0.0.1` | `brain_port` |
| 53000 | Speech gateway + web page (FastAPI, `/ws/dialog`) | `127.0.0.1` | `chat_port` |
| 8002 | Voice server (Fish Speech, Socket.IO + `/ping`, `/api/voice`, `/api/health`) | `127.0.0.1` | `tts.port` |
| 8011 | Memory embedder (`/health`, `/embed`) | `127.0.0.1` | `embedder.port` |
| 5211 | Messenger service status (`/health`, `/status`, `/test`, `/proactive`) | `127.0.0.1` | `telegram.port` |
| 8642 | Hermes's own API server (not started by Hearthside) | Hermes's choice | `HERMES_URL` |

## Secrets and permissions

| Secret | Where | Protections |
| --- | --- | --- |
| Model server API key | `settings.json → llm.api_key` (or per role in `providers`) | File mode 0600, git-ignored, never returned by the API (`key_saved: true` only). `LLM_API_KEY` overrides it. |
| Telegram login (api_id, api_hash, session) | `settings.json → messengers.telegram_api_*`, `telegram_session` | 0600, written only by `python -m messengers.login`, redacted out of logs, errors and health rows; never in a reply. |
| Hermes API key | `mcp_servers.json → mcpServers.hermes.env.HERMES_API_KEY` | 0600. The same value must exist as `API_SERVER_KEY` in Hermes's own `.env`. |
| Hugging Face token | `$HF_HOME/token` (default `~/.cache/huggingface/token`) | Written by the setup only if you paste one; sent to `huggingface.co` only. |
| Memory and history | `data/memory/`, `data/history/` | Plain JSON and float32 files, no encryption. Protect the folder. |

`.gitignore` excludes `config/settings.json`, `config/mcp_servers.json`, `config/messengers.json`, `data/`,
`downloads/`, `envs/`, `vendor/`, `.env`, certificates and keys.

## Environment variables

The app reads only names prefixed `HEARTHSIDE_` (plus the model, Hugging Face and Hermes variables below).

| Variable | Read by | Meaning |
| --- | --- | --- |
| `HEARTHSIDE_PYTHON` | `hearthside.sh` | Interpreter to use instead of `settings.json → app_python`. |
| `HEARTHSIDE_BRAIN_PORT`, `HEARTHSIDE_BRAIN_HOST` | brain | Listening address (the launcher sets them from `brain_port`). |
| `HEARTHSIDE_PORT`, `HEARTHSIDE_HOST` | speech gateway | Listening address (from `chat_port`). |
| `HEARTHSIDE_BRAIN_URL`, `HEARTHSIDE_CHAT_URL` | speech gateway, messengers | The URLs of the other components. |
| `HEARTHSIDE_TTS_URL` | speech gateway | Voice server URL (default `http://127.0.0.1:8002`). |
| `HEARTHSIDE_EMBEDDING_URL` | brain | Embedder URL (default `http://127.0.0.1:8011`). |
| `HEARTHSIDE_DEVICE`, `HEARTHSIDE_WHISPER_MODEL`, `HEARTHSIDE_COMPUTE_TYPE`, `HEARTHSIDE_LANGUAGE` | speech gateway | Speech recognition settings, from `stt` and `app.user_language`. |
| `HEARTHSIDE_CALLER_DIR`, `HEARTHSIDE_CALLER_SHELL`, `HEARTHSIDE_SETUP_CHAIN` | setup | Internal: the window the setup was started from, and chaining the two halves. |
| `LLM_API_KEY` | brain | Wins over `settings.json → llm.api_key`. |
| `HF_TOKEN`, `HF_HOME`, `HF_HUB_CACHE`, `HF_ENDPOINT` | setup, embedder, voice server | Hugging Face authentication, cache location, mirror. |
| `HERMES_HOME`, `HERMES_URL`, `HERMES_API_KEY`, `HERMES_SESSION`, `HERMES_INSTRUCTIONS`, `HERMES_PROVIDER`, `HERMES_MODEL`, `HERMES_SURFACE_BROWSER` | Hermes bridge and setup | Hermes's home and its API server settings. |
| `XDG_CONFIG_HOME` | setup, preflight | Where Hermes's config home is looked for on Linux/macOS. |
