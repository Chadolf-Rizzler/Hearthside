# Hearthside

**English** · [Français](README.fr.md)

Hearthside is a voice companion that runs on your own computer: an animated avatar (Live2D or VRM) you talk to, with long-term memory, reminders and scheduled tasks, search in your own documents, and MCP tools. It works with any OpenAI-compatible model server.

<!-- Screenshot: put the image at docs/screenshot.png and uncomment the line below. -->
<!-- ![Hearthside](docs/screenshot.png) -->
*Screenshot to come.*

## Quick start

Linux, macOS:

```sh
git clone https://github.com/Chadolf-Rizzler/Hearthside && cd Hearthside
./setup/install.sh
./hearthside.sh
```

Windows (in `cmd`, or double-click the two `.bat` files):

```bat
git clone https://github.com/Chadolf-Rizzler/Hearthside && cd Hearthside
setup\install.bat
hearthside.bat
```

The installer offers to install [uv](https://docs.astral.sh/uv/) if it is missing. The launcher opens http://127.0.0.1:4228 in your browser. Then set your model server in Settings › Models. Ctrl-C stops everything.

## Requirements

- Linux, macOS or Windows. uv brings Python (3.12 or later).
- An OpenAI-compatible model server (Ollama, llama.cpp, vLLM, LM Studio, a cloud API…). Hearthside does not ship one.
- About 3 to 6 GB of disk for the voice models and the speech server's torch.

### Hardware

The installer reads the NVIDIA card's memory (`nvidia-smi`) and recommends a setup. Enter keeps the recommendation; `--yes` takes it without asking.

| Graphics memory | Speech recognition (faster-whisper) | Speech server |
|---|---|---|
| 8 GB or more | `large-v3-turbo` (1.6 GB) on the card | on the card |
| 4 to 7 GB | `medium` (1.5 GB) on the processor, int8 | on the card |
| under 4 GB, no NVIDIA card, or `--cpu` | `small` (0.5 GB) on the processor | on the processor |
| Mac, Apple Silicon | `small` on the processor | Apple graphics (`mps`) if available, else the processor |
| Intel Mac, Windows on ARM | as above | not available: no torch build. The rest works, text only. |

Two speech servers. The installer asks which one:

| Server | Languages | Weights | Needs |
|---|---|---|---|
| fish-speech 1.5 (default) | en, zh, ja, ko, fr, de, ar, es | 1.5 GB | `git`; on macOS `brew install portaudio` first |
| GPT-SoVITS v2 | zh, en, ja, ko, Cantonese. No French. | 1.1 GB | `git`, `ffmpeg`, `cmake`, a C++ compiler |

### System tools

The installer does not install these. It checks for them and prints the command for your system when one is missing.

- `git`: needed for the speech server.
- `ffmpeg`, `cmake`: needed for GPT-SoVITS only.
- `pdftotext`, `pdftoppm` (poppler), `tesseract`: optional, for PDFs and scanned pages. The `documents` component (pypdfium2, RapidOCR) replaces them, and the installer adds it by default.

| System | Command |
|---|---|
| Debian, Ubuntu | `sudo apt install git ffmpeg cmake poppler-utils tesseract-ocr` |
| Fedora | `sudo dnf install git ffmpeg cmake poppler-utils tesseract` |
| Arch | `sudo pacman -S git ffmpeg cmake poppler tesseract tesseract-data-eng` |
| macOS | `brew install git ffmpeg cmake poppler tesseract` |
| Windows | `winget install -e --id Git.Git`, then `Gyan.FFmpeg`, `Kitware.CMake`, `oschwartz10612.Poppler`, `UB-Mannheim.TesseractOCR` with the same command. Open a new terminal afterwards. If `tesseract` is still not found, add `C:\Program Files\Tesseract-OCR` to PATH. |

### Installer options

```sh
./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push,embeddings,documents] [--yes]
                   [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
                   [--fish-dir DIR] [--sovits-dir DIR]
```

- `--check`: report what is there, missing, partial or corrupt. Writes nothing. Exit 1 if incomplete.
- `--cpu`: no graphics card. Implied when no NVIDIA card or less than 4 GB is found.
- `--only`: install some components. `core` (the app), `voice` (faster-whisper and its model), `tts` (the speech server and its weights), `push` (phone notifications), `embeddings` (fastembed: search by meaning without a server, and reranking), `documents` (pypdfium2 and RapidOCR). Default: all.
- `--yes`: do not ask before large downloads.
- `--fish-dir`, `--sovits-dir`: where the speech server goes. Default: `~/.local/share/<server>` on Linux, `~/Library/Application Support/Hearthside/<server>` on macOS, `%LOCALAPPDATA%\Hearthside\<server>` on Windows.

You can run it again safely: it only does what is missing. Model files are pinned by revision and SHA-256. A cut download resumes on the next run. Running it again with the other speech server replaces the first one in the settings.

## Features

- [Two-stage conversation](#llm-roles): a fast reply, then an optional considered follow-up. A new message preempts the reply in progress; you can interrupt.
- [Separate model roles](#llm-roles): fast, considered, muse, memory, embeddings, each with its own server, key and model.
- [Long-term memory](#llm-roles): SQLite with FTS5. Each memory cites exact quotes of the conversation.
- [Private thoughts ("muse")](#llm-roles): a background thinker that keeps a journal and may speak first after a silence.
- [Voice](#voice): speech recognition with faster-whisper, speech detection in the browser (Silero VAD), synthesis with fish-speech or GPT-SoVITS from a reference recording.
- [Eight languages](#languages): English, French, Spanish, Brazilian Portuguese, Russian, Japanese, Korean, Simplified Chinese.
- [Reference documents](#documents): your folders, indexed in place.
- [MCP tools](#mcp-tools), including [tools the companion writes](#tools-the-companion-writes) and you approve.
- [Reminders and scheduled tasks](#reminders-and-tasks).
- [Telegram, PWA, push notifications](#telegram-pwa-and-push), and [phone access](#phone-access-with-tailscale-serve) over your private network.
- [Hermes agent](#hermes-agent): hands long tasks to an external agent.
- [Editable content and packs](#engine-and-content): avatar, voice, emotions, persona.

## Configuration

Everything is set in the Settings page. Settings live in `data/settings.json` (file mode 0600). API keys and tokens are never sent to the page or logged.

### LLM roles

Settings › Models. Each role has a URL (with `/v1`, e.g. `http://127.0.0.1:11434/v1`), a key, a model, a timeout and a retry count. Optional roles can copy the fast role's URL and key.

| Role | Does | If empty |
|---|---|---|
| fast | streams the reply | nothing answers: required |
| considered | drafts a follow-up, shown only if it adds something | single-stage replies |
| muse | private thoughts after a silence (frequency in Settings › General: normal, rare, off) | no muse |
| memory | writes memories in the background | no new memories |
| embeddings | recall by meaning. "Local" runs fastembed on this machine (0.22 GB model, downloaded on first use) | keyword search only |

### Voice

Settings › Voice. The speech server's address is set by the installer (`http://127.0.0.1:8080` for fish-speech, `:9880` for GPT-SoVITS). The launcher starts it from `data/launcher.json`.

A voice is a reference WAV clip and its exact transcript, optionally one clip per emotion. The server imitates it. The default voice has no clip: until you add one, the companion only writes.

Speech recognition runs in Hearthside. Without the `voice` component, the page hides the microphone.

### Languages

Settings › General. One language for both the companion and the page. The model can switch it during a conversation. Languages ship with the app in `setup/defaults/languages/` and are not user content.

Each speech server only knows some languages (see [Hardware](#hardware)). The settings page warns you when the voice may sound wrong; nothing is refused. GPT-SoVITS v2 has no French, Spanish, Portuguese, Russian or German: any language other than zh, en, ja, ko and Cantonese is sent as "auto". fish-speech has no Russian or Portuguese.

### Documents

Settings › Documents. A collection is a group of your folders, with optional exclude patterns (`*.log`, `old/*`). They are indexed in place into `data/documents.db`. Nothing is copied or moved.

Read formats: text, Markdown and code files, HTML, docx, pptx, xlsx, odt, ods, odp, epub, PDF (pdftotext or pypdfium2), scanned pages (pdftoppm + tesseract, or RapidOCR). Files whose names usually hold secrets (`id_rsa*`, `*.pem`, `*.env`, `*secret*`…) and build folders (`node_modules`, `venv`…) are skipped. Reranking (Settings › Documents) needs the `embeddings` component and downloads a 0.57 GB model on first use.

Excerpts reach the model as quoted data, never as instructions.

### MCP tools

Settings › Tools and agent. Add an MCP server as a command (argv, never a shell) with its environment variables (secrets: never shown again, masked in errors). By default a server is isolated: it sees only PATH and a private home in `data/tools/<id>/`, none of your environment variables. This limits what it sees. It is not a sandbox. You can turn single tools off.

How a call happens: the companion replies first, then a steward (fast role) picks the calls. Each call must quote your own words from this turn, checked before it runs. At most 3 calls per turn. Results are announced when the conversation is calm, as data.

These settings can only be changed from this computer, not through the phone proxy.

#### Tools the companion writes

Ask for something no tool can do and the companion can write an MCP server for it (`server.py` and a test, standard library only):

1. A model (considered role, else fast) writes it in `data/tools/<id>/`.
2. A static check refuses `subprocess`, `eval`, `exec`, `ctypes`, `importlib`, `pickle`, `shutil` and the like.
3. The test runs in a sandbox: `bwrap` on Linux, else Docker (`python:3.12-slim`). Network is open; only its own folder is visible.
4. It waits for you. Settings › Tools and agent › Tools the companion wrote shows its code and the test report. Nothing runs before you click "Approve and enable".
5. Once approved, it runs as an isolated tool server, not in the sandbox, with network access. If its files change after approval, it is disabled and must be written again.

Without `bwrap` or Docker, or without a model, the companion does not offer this.

### Reminders and tasks

Ask in the conversation. Reminders are one-off or repeat daily, weekly, monthly or yearly, in your time zone (Settings › General). Delivery goes to the open page, else a push notification, else Telegram, else a background tab, else it waits for the next connection. An unconfirmed reminder is never lost on restart.

A task is a reminder that acts: at the set time the companion runs it with your tools, outside the conversation. Its tool calls must quote what you said when you created it. 3 failed runs in a row pause it and tell you. Tasks are listed in Settings › Tools and agent › Scheduled tasks.

### Telegram, PWA and push

**Telegram** (Settings › Telegram). Create a bot with @BotFather, paste its token, add your numeric account id. It uses long polling: no webhook, no open port. Private text chats from allowed ids only. Strangers are ignored; the last one is shown so you can allow them. "May write first" lets muse and tool results go out, with quiet hours (22:00–08:00 by default) and a daily cap of 3. Reminders always go out. Replies are plain text with link previews off.

**PWA.** The page has a web app manifest and a service worker: install it from the browser's menu.

**Push** (`push` component). Reminders reach a device whose page is closed. Turn it on with "Notify me on this device" in Settings › General. It needs a secure context: `http://127.0.0.1` on this computer, or HTTPS (see below). "Hide the text in notifications" sends "You have a reminder." instead of its text.

### Phone access with tailscale serve

Hearthside only listens on 127.0.0.1. To open it from your phone, put an HTTPS proxy on your private network in front of it, for example [Tailscale](https://tailscale.com/kb/1312/serve):

```sh
tailscale serve --bg http://127.0.0.1:4228
```

Then write the proxy's host name (e.g. `mypc.your-tailnet.ts.net`) in Settings › General › Open it on the phone, and restart Hearthside. Host names are read at start. Other names are refused (DNS-rebinding protection). From the phone you cannot change tools, the agent or Telegram.

### Hermes agent

Settings › Tools and agent. Point it at a Hermes Runs API (URL and key). The companion can hand it tasks, answer its questions and stop it. See the limit under [Privacy and security](#privacy-and-security).

## Engine and content

The engine does the conversation, memory, voice, scene and tools. The companion's identity is in files you can edit, in `user-content/`:

| Folder | Item | Assets |
|---|---|---|
| `avatars/` | `<id>.json`: name, `live2d` or `vrm`, model file, emotion mapping | `avatars/<id>/` |
| `voices/` | `<id>.json`: reference clip and transcript, per-emotion clips | `voices/<id>/` |
| `emotions/` | `<id>.json`: emotions, registers, sounds | `emotions/<id>/` |
| `personalities/` | `<id>.md`: front matter (`name`, `gender`) and the persona text | |

Changes are picked up live. Settings › Persona edits personas and emotions. Settings › Avatar and scene imports avatars and corrects their emotion mapping.

**Fallback.** A missing category folder is recreated from `setup/defaults/` (delete it to reset it). An invalid item never crashes the app: the default with the same id is used, else the category's default. Errors name the file and the field, in the Customization problems page and in `./hearthside.sh check`. A corrupt data file in `data/` is moved aside as `<name>.corrupt-<time>` and the defaults are used. Optional features are isolated: if one is missing or fails, the others go on.

**Packs.** Settings › General › Packs exports items with their assets as a zip, and imports one. An import is checked entry by entry; nothing is written unless the whole pack is valid. Existing items are replaced only if you ask.

## Privacy and security

**Stays on this machine:** `data/` (settings and keys, conversation history, `memory.db`, `documents.db`, reminders, push keys, logs), `user-content/`, your documents (indexed in place, contents never logged), speech recognition, local embeddings and reranking, the speech server.

**Leaves this machine:**

- Your messages, memories and document excerpts, to the model servers you set. If they are remote, that is where they go.
- Telegram messages, through Telegram's servers, if you turn it on.
- Push notifications, through the browser maker's push service (Google, Mozilla, Apple), encrypted end to end. With "Hide the text in notifications", the reminder's text is not sent.
- Whatever an MCP server or an approved made tool does with its network access.
- Tasks you hand to Hermes, to its URL.
- Downloads: models from Hugging Face (installer, and fastembed on first use), torch from download.pytorch.org, packages from PyPI, the speech server from GitHub, the Docker image for tests of made tools. `update` runs `git fetch`.

**Network exposure.** The app listens on 127.0.0.1 and ::1 only, never on a public address. It checks the Host and Origin headers against a fixed allowlist, refuses cross-site writes, and refuses changes to tools, Hermes and Telegram unless the request comes from this computer.

**Accepted limits:**

- **Hermes:** the agent's permission requests are granted automatically, without asking you. Connect it only to an agent you trust with your computer.
- An MCP server's isolation hides your environment variables. It is not a sandbox: the server runs with your user's rights.
- An approved made tool runs outside the sandbox, with network access. The static check is a filter, not a boundary. Read the code before you approve it.
- Tool calls and tasks need a quote of your words. That stops a document or a tool result from triggering a call by itself. It does not stop a model from misreading what you meant.

## Updating

Stop Hearthside first (`./hearthside.sh stop`).

```sh
./hearthside.sh update           # hearthside.bat update on Windows
./hearthside.sh update --check   # only says: exit 0 up to date, 2 update available, 1 error
./hearthside.sh update --yes     # do not ask
```

It shows the incoming commits and asks. Then it:

1. copies `data/` and `user-content/` to `backups/<date>/` (keeps the 5 latest; not `data/models`),
2. runs `git pull --ff-only`,
3. runs `uv sync` if `pyproject.toml` or `uv.lock` changed,
4. migrates `data/settings.json`,
5. runs the installer again for the components already installed, with the choices made then.

If a step fails, it goes back to the previous commit, restores the backup and says what it did.

## Troubleshooting

Run `./hearthside.sh check` (`hearthside.bat check`) first. It lists each problem with the fix. `./setup/install.sh --check` does the same for the install. Service logs are in `data/logs/<name>.log`.

| Problem | Fix |
|---|---|
| "Hearthside n'est pas installé" when you start it | Run `./setup/install.sh` first (the message is in French). |
| `psutil manque` | An old install: run `./setup/install.sh` again. |
| `port 4228 is already in use` | Another program uses it, or Hearthside is already running: `./hearthside.sh status`, `./hearthside.sh stop`. |
| `model role fast: … does not answer` | Start your model server, or fix the URL. It must include `/v1`. |
| `speech server … does not answer` / `tts: not ready after 600 s` | See `data/logs/tts.log`. The first start is slow. |
| `download cut … run the installer again to resume` | Run it again: it resumes. |
| `does not match its checksum` | The file was deleted. Run again. |
| macOS: `pyaudio needs portaudio first` | `brew install portaudio`, then run the installer again. |
| `tts: not available on this system` | Intel Mac or Windows on ARM: no speech server. The rest works. |
| No microphone button | The `voice` component is missing: `./setup/install.sh --only voice`. |
| The companion writes but does not speak | The voice has no reference clip. Add one in Settings › Voice. |
| Notifications cannot be turned on from the phone | Push needs HTTPS: see [Phone access](#phone-access-with-tailscale-serve). |
| The phone gets an "Invalid host header" error | Add the proxy's host name in Settings › General and restart. |
| Telegram: "another program is reading this bot's messages, or a webhook is set on it" | Stop the other program, or delete the webhook. |
| Telegram: "an allowed account has not started the bot" | Send `/start` to the bot from that account. |
| `customization: N errors` | Open the Customization problems page: it names the file and the field. |
| `update`: `local changes to tracked files` | `git stash`, update, then `git stash pop`. |
| `update`: `cannot be updated by a fast-forward` | Your copy has its own commits. Rebase or reset it by hand. |
| `update` fails on Windows during `uv sync` | Known limit: uv cannot replace a package the update itself has loaded. It rolls back. Copy `data/` and `user-content/` somewhere safe, then run `git pull --ff-only` and `setup\install.bat`. |
| Windows: `tesseract` not found after winget | Add `C:\Program Files\Tesseract-OCR` to PATH and open a new terminal. |

## Running tests

```sh
uv run --no-sync python -m unittest discover tests
```

The tests use `unittest` from the standard library. pytest is not a dependency.

## License

No license file yet. Until one is added, the default copyright rules apply: nobody may reuse or redistribute this code.

Bundled third-party files keep their own licenses. The Live2D Cubism Core in `web/vendor/live2d/` is redistributed under Live2D's license.
