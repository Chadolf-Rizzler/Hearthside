# Troubleshooting

Start here:

```bash
./hearthside.sh check          # one row per check; !! is a problem, -- is information
./hearthside.sh stop           # stop what this folder started
python -m scripts.install --check
```

`hearthside check` loads no model and makes no model request. Its report is also saved to
`data/logs/preflight.json` and shown in the page's health panel.

Logs, in `data/logs/`:

| File | What is in it |
| --- | --- |
| console | The launcher: what it started, what died and why, the dashboard |
| `brain.log` | Flask/Socket.IO, prompts, reflection, memory, tools, model errors |
| `speech.log` | The gateway: VAD, recognition, dialog sessions, TTS requests |
| `tts.log` | Fish Speech: model load, warm-up, every synthesis and its timings |
| `embedder.log` | bge-m3 load and embedding requests |
| `messengers.log` | Telegram: poll errors, refused strangers (id only, no text) |
| `agent-hermes.log` | Hermes's own process, when the launcher started it |

## During setup

| Message | Meaning and fix |
| --- | --- |
| `Hearthside needs Python 3.11 or newer (3.11 and 3.12 are the tested ones).` | Install 3.11+ (3.11/3.12 preferred), open a new terminal, run `python -m scripts.install` again. `uv python install 3.12` also works. |
| `... was created without pip (Debian/Ubuntu: sudo apt install python3.11-venv)` | The venv module is missing system packages. Install `python3.11-venv`, delete the folder named, run again. |
| `... uses Python 3.x; the voice engine needs 3.11 or 3.12. Delete that folder and re-run` | The voice environment was built with another interpreter. Delete `envs/tts/` and re-run `python -m scripts.install_voice` with Python 3.11 or 3.12. |
| `her voice server needs Python 3.11 or 3.12 (numpy 1.26.4 has no wheels for 3.13+): not installed with this interpreter.` | Expected on 3.13+. Her app is installed; for her voice, install Python 3.12 and run `python3.12 -m scripts.install_voice`. |
| `these do not import: name (ModuleNotFoundError...)` | The environment is damaged. Run `python -m scripts.install --reinstall`; if it repeats, read the pip output above the line. |
| `torch ... does not see the GPU (CUDA): update the NVIDIA driver ...; or run it with --cpu` | The CUDA build cannot reach the card. Update the driver, or install with `--cpu`. |
| `settings.json cannot be read (...): fix it, or delete it and run this script again` | The JSON is torn. Fix the syntax; the setup recreates it from the example if you delete it. |
| `settings.json names ... as app_python, which does not exist` | Point `app_python` at `envs/app/bin/python`, or delete `settings.json` and re-run. |
| `the 'app' requirements file changed since it was installed ... run this script without --check` | An upgrade changed `requirements.txt`. Run the setup without `--check`. |
| `... is not in the Hugging Face cache` / `could not be downloaded` | Network or disk. Re-run: finished files are kept. A Hugging Face token (optional) makes it much faster. |
| `WARNING: only N GB free; Hearthside with her voice takes about 29 GB` | Free disk, or skip the voice half for now. `pip cache purge` gives back about 6 GB. |
| `ffmpeg not found: install ffmpeg with your package manager (only needed for Opus; WAV output ...)` | A warning only: Hearthside asks for WAV. Install ffmpeg only if you want Opus. |
| `[setup] optional system packages that are not installed:` | The setup lists `ffmpeg`, `libsndfile` and `tk`. `libsndfile` matters (audio); `tk` was only for the removed settings window. |

## Starting her

| Message / symptom | Meaning and fix |
| --- | --- |
| `Hearthside is not set up yet (envs/app/bin/python not found): run python -m scripts.install first` | The launcher script cannot find the interpreter. Run the setup, or start with `python -m hearthside` from the app environment. |
| `settings.json not found — run the setup first` | `config/settings.json` was never created (or was deleted). Run `python -m scripts.install`. |
| `Use distinct ports between 1024 and 65535.` | Two of `brain_port`, `chat_port`, `tts.port`, `embedder.port` are equal or out of range. |
| `the port is taken: another program (or an earlier Hearthside) holds it — run hearthside stop, or change the port in settings.json` | Something else is listening. `./hearthside.sh stop`, or change the port and restart. |
| `the environment is broken: the Python module X is missing — run the setup again` | Damaged environment; `--reinstall`. |
| `the environment is broken: no time-zone database (tzdata) — run the setup again` | `tzdata` is missing from the app environment. Reinstall it (`envs/app/bin/python -m pip install tzdata`) or run the setup again. |
| `the model does not fit in memory: ... — close other programs that use the graphics card` | Out of VRAM/RAM. Close other GPU programs, use a smaller speech model (`stt.model`), or run on the CPU. |
| A red `!!` row and the process exits with a code | Read that component's log (the message names it) and the tail of `data/logs/<name>.log`. |
| The page opens but every status is red | Start from `hearthside check`: the usual causes are a missing `app_python`, a taken port, or the model server not running. |

`hearthside check` rows and what they mean:

| Row | Value | Action |
| --- | --- | --- |
| `app python` | `missing: ...` | Run the setup or fix `app_python`. |
| `speech model` | `the speech model ... is not downloaded yet` | Run the setup, or `.../python -m scripts.install_voice --speech-model MODEL`. |
| `Model server` | `not answering at http://...` | Start your model server, or fix `llm.base_url`. |
| `Model server` | `answers and asks for its API key` | Enter the key (Settings → Models by role, or `llm.api_key`). |
| `Model · <role>` | `... is not listed by its server` | Only a warning: a hand-typed name is fine if the server really serves it. |
| `her clock` | `has no time-zone database ... so the brain cannot start` | Install `tzdata` in the app environment / re-run the setup. |
| `her clock` | `the "app" timezone 'X' is not a time zone ... falls back to Asia/Tokyo` | Use an IANA name (`Europe/Paris`, `Asia/Tokyo`, …). |
| `<port> free` / `held by this Hearthside` | OK | — |
| `<port> is in use by pid N (name)` | The component cannot start | Stop that program, or change the port. |
| `<port> ... whose command line cannot be read (another user)` | A process of another account | Stop it from that account. |
| `TTS (voice)` `her voice server is not installed` | `envs/tts` is missing | Run the setup (the voice half). |
| `TTS (voice)` `her voice server is incomplete (Fish Speech missing)` | The checkout or weights are gone | Re-run the setup; it repairs what is missing. |
| `TTS (voice)` `port 8002 answers but serves no voice (another voice server?)` | Something else answers on that port | Stop it, or change `tts.port`. |
| `her voice` `no voice pack in data/voice/` | No pack installed | Put a `character.json` + `references/emotions.json` + clips there (see [INSTALL.md](INSTALL.md#7-the-voice-pack-and-the-live2d-model)). |
| `her voice` `references/emotions.json is missing` | A pack without emotion clips | Add the file and the clips. |
| `her voice` `no reference clip with a transcript` | Every clip needs `audio` and `text` | Fix `emotions.json`, or add a clip. |
| `her voice` `N/M emotion clips` (a `--` row) | Some tags have no usable clip | They fall back to `neutral1`; add clips to remove the warning. |
| `Live2D model` `no Live2D model in data/model/` | No model | Put a Cubism model folder there; the stage stays empty until then. |
| `text her (telegram)` `off` | Disabled | Nothing to do. |
| `text her (telegram)` `no userbot login saved` | No Telethon login | Run `python -m messengers.login`. |
| `text her (telegram)` `no allowed user id yet` | Empty allowlist means nobody | Add your numeric id. |
| `text her (telegram)` `the messenger service is not in the start plan — restart with hearthside start` | Enabled after the stack started | Restart. |
| `reminders` `off (settings.json → scheduler)` | Reminders disabled | Nothing to do, or set `scheduler.enabled` to true. |
| `reminders` `on, nothing set (cap 50, missed after 720 min dropped)` | Clean row | — |
| `reminders` `could not be checked (...)` | The `scheduler/` package is missing from this copy | Restore it, or run from a complete checkout. |
| `documents` `knowledge base off (settings.json → knowledge)` | Documents disabled | Enable them in Settings → Her documents, or in `settings.json`. |
| `documents` `enabled but not indexed yet` (a `--` row) | On, with no folder named | Add one in Settings → Her documents (an absolute path), or upload a file, then press Reindex now. |
| `documents` `...; not found: /home/you/...` | A named folder does not exist (or was renamed) | Fix or remove it in Settings → Her documents. |
| `documents` `OCR is on but poppler/tesseract is missing` | Scanned PDFs cannot be read | Install `poppler-utils` and `tesseract-ocr`, or turn `knowledge.ocr` off. |
| `tools` `tool layer off (no settings.json → tools section yet ...)` | Off | Enable it in `settings.json → tools` (or the Tools page) when you want tools. |
| `agent hermes` `not running, and its start command does not exist` | Hermes is not installed where the config says | Install it, or fix `autostart` in `config/mcp_servers.json`. |
| `hermes key` `API_SERVER_KEY ... is missing, shorter than 16 characters or a placeholder` | Hermes will never open its API server | Set a long random key in Hermes's `.env`, copy it to `HERMES_API_KEY`. |
| `hermes key` `... differs from API_SERVER_KEY` | The two keys disagree | Make them equal. |
| `embedder check` (`--deep` only) | Its last line, usually `... not cached yet` | Run the setup to download bge-m3, or ignore it until the first start downloads it. |
| `app python imports` (`--deep` only) | `missing modules: ...` | Run the setup with `--reinstall`. |

## Talking to her

| Symptom | Likely cause and fix |
| --- | --- |
| She never answers, the status chip says Offline | The brain or the model server is down. `hearthside check`; read `brain.log` for the provider's own error line (it is shown in the chat log too). |
| Her reply is text but silent | Voice output off, the voice server not up, or the sentence timed out. Check `/api/tts_probe`/`tts.log`; the first start may need a minute to load Fish Speech, then it warms up with a few lines. |
| The first audio is late and the sentence is skipped | `tts_sentence_timeout_ms` (default 10 s) expired. Raise it in `settings.json → app` on a slow machine. |
| She speaks in the wrong language | `app.user_language` is both her reply language and the recogniser's. Change it, restart the stack. |
| The mic does nothing | The browser needs permission and a secure context (`localhost` is fine). If the device is gone, pick another in Settings → Devices; a failed start is reported in the page. |
| The older tab shows `Hearthside opened in another tab — this one is disconnected` | The newest tab owns the dialog. Reload the older tab (or press its power button) to take it back; the other one is then disconnected in turn. |
| Buttons answer `Wait for ... to finish speaking, updating memory and applying service controls, or press Unlock` | A turn, memory write or control is running. Wait, or press Unlock (it stops what she is doing). |
| `Use the Hearthside page for this action.` | A write came from another origin or without the `X-Hearthside-Action` header. Use the page. |
| `The action's result is unconfirmed. Refresh status before retrying.` | The gateway could not reach the brain (or the brain answered oddly). Check the brain, refresh. |
| The avatar area says *No Live2D model yet* | `data/model/` has no `.model3.json`. Put a model there (see [INSTALL.md](INSTALL.md#7-the-voice-pack-and-the-live2d-model)). |
| The avatar loads but nothing moves | The model's `model3.json` has no motions/expressions; the gateway injects sibling `*.motion3.json` / `*.exp3.json` groups, but only if the files are there. |
| Her memory never grows | The memory writer needs a model (`llm` section) and a working embedder. Check `brain.log` for `memory` lines and `/api/status`'s `memory` block. |
| After changing the embedding model, the brain refuses to start | The profile's `embedding.json` belongs to the old model. Restore it with the profile, or use another `memory_profile` / delete the profile for a fresh start. |

## Tools and Hermes

| Symptom | Fix |
| --- | --- |
| The Hermes tab is empty | Tools are off, no server is enabled, or Hermes is down. `hearthside check` has the rows. |
| She agrees to something and nothing runs | The clerk needs a model and an enabled server; the quote must be found in your words (`[tools] clerk: {...}` in `brain.log`, or the tool log on the page shows `refused: quote not in the user's words`). |
| `not sent: ...` in the tool dialogue | The agent was unreachable; she is told to say so. Start Hermes (or let the autostart bring it up) and ask again. |
| `Unauthorized` / key refused | `HERMES_API_KEY` ≠ `API_SERVER_KEY`. |
| `profile_mismatch` | Hermes bound the configured session to another install; the bridge falls back to a session named after this host and says so in `health`. |
| She reports a result nobody produced | The clerk flags it (`fabricated`), she is told to take it back, and a correction turn is queued. Check the tool log for the real job. |

## Reminders

| Symptom | Fix |
| --- | --- |
| A reminder never fires | `hearthside check` shows the `reminders` row; if it is off, `scheduler.enabled` is false. The brain must be running: reminders live in its process. |
| It fires late | A due reminder waits for the next quiet moment while she is speaking; delivery on the stage needs the page connected. |
| It never arrived while the page was closed | With Text her off, it waits and is delivered at the next connection. With Text her on but `telegram.enabled` off or the allowlist empty, it also waits. |
| "in 20 minutes" landed on the wrong hour | The reminder stores the local zone it was set in; check `app.timezone`. Times given as words go through the model's clock line. |
| A reminder set before a restart never came | It is delivered at start-up only when younger than `scheduler.missed_age_minutes` (12 h by default); older ones are listed as missed. |
| She refuses to add another one | `scheduler.max_active` (50) or `max_creates_per_hour` (20) is reached. |

## Her documents

| Symptom | Fix |
| --- | --- |
| She ignores the documents | `knowledge.enabled` off, or nothing indexed yet (Settings → Her documents shows the counts; `hearthside check` has the `documents` row). |
| Nothing is indexed | Check the folders named in Settings → Her documents (absolute paths, `Not found` is shown next to the status), the file format (`.txt`, `.md`, `.html`, `.pdf`, source code) and the page's status line for a per-file error. Press Reindex now. |
| A file in my folder is not indexed | It is hidden or named like a credential (`.env`, `*.key`, `id_rsa*`…), sits in a cache folder (`node_modules`, `__pycache__`, `.git`…), is a symbolic link, or its extension is not one of the formats above. |
| Deleting a document is refused | It lives in one of your own folders: Hearthside never deletes your files. Remove it there, or switch its collection off. Only files uploaded into `data/rag/inbox/` are deleted by the page. |
| A PDF is skipped | It has no text layer and OCR is off, or poppler/tesseract is missing. `knowledge.ocr` and the `documents` pre-flight row say which. |
| A `.docx` is skipped | It is password-protected, or it is really an old binary `.doc` renamed: save it again as `.docx` or PDF from Word. |
| She answers from an old version | The scan runs every `scan_minutes` (10 by default); press Reindex now. Unchanged files are skipped by design. |
| A question in another language is ignored | The gate lets a detected French/Japanese/Korean query through to the vectors; when the embedder is down there is nothing left to match on, and lexical retrieval only sees shared words. |
| One collection is never cited | Its switch is off (Settings → Her documents). It stays indexed, so turning it back on needs no re-index. |

## My tools

| Symptom | Fix |
| --- | --- |
| "Create draft" is disabled | No model is set up: the builder writes with the `deep` role. Configure one in Settings → Models by role. |
| The check fails | Read the message: a syntax error, or the server started but listed no tools. Fix `server.py` in the page and check again. |
| "Approve" is refused | The check must pass first; approval also requires the page's own header (use the page, not a script). |
| The server she built in chat was not installed | Its check failed and so did both of her repairs (she rewrites the server from the real error and checks it again, twice). The draft is kept in `servers/<name>/` and Settings → My tools shows the last error: fix the code there, or ask again with a clearer request. |
| The server is approved but does nothing | A page-approved server is registered with `"enabled": false`. Switch the entry on (Settings → Tools / `config/mcp_servers.json`) and ask again. A server built in chat is already on. |
| A new version stopped working | Editing a file drops the server back to `draft`; re-check, re-approve, re-enable. |
| It cannot start | `scrub: true` gives it a minimal environment: a tool that needs an API key or a variable will not see it. |

## Telegram

See the table in [MESSENGERS.md](MESSENGERS.md#troubleshooting). The short version: `hearthside check` names the
missing piece (token, allowlist, service in the start plan); `data/logs/messengers.log` has poll errors and refused
ids; the token is never printed.

## The page cannot reach the brain

`Hearthside status unavailable`, `Server status is unavailable (is the brain running?)`, `Text her status is
unavailable`, `Tool status is unavailable`, `Reminder status is unavailable (is the brain running?)`, `Documents are
unavailable (is the brain running?)` and `My tools is unavailable (is the brain running?)` are the gateway telling you
the brain's fixed local route did not answer within its timeout. Check that the brain is listening on `brain_port` and that `brain.log` has no import error.

## Nothing above matches

1. `./hearthside.sh stop`, then `./hearthside.sh check`.
2. Read the newest lines of the failing component's log.
3. Run `python -m scripts.install --check`.
4. If the failure looks like a bug in the code, write it down in `docs/KNOWN_ISSUES.md` rather than guessing — the
   project has no issue tracker in the repository.
