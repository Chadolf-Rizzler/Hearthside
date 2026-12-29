# Hearthside

**English** · [Français](README.fr.md)

**A companion you talk to, on your own computer.** It listens, answers aloud in a voice you choose, moves an avatar, remembers what you tell it, and reminds you of things. You choose the model: a local one, and what you say stays on your machine; or any OpenAI-compatible service.

<!-- 30-second video. On GitHub, edit this file in the browser and drop the .mp4 here (10 MB at most on a free account):
     it becomes a player. Then delete the line "Video to come". Suggested shots: say hello by voice (0-8 s), the avatar
     answers aloud (8-15 s), "remind me tomorrow at 9" and the reminder appears (15-23 s), the Memory page (23-30 s). -->
*30-second video to come.*

- **Bring your own model server.** None is included. A default avatar (Vita) and a default voice (Caro) are, both [CC0](THIRD_PARTY.md); replace them with your own.
- Linux, macOS, Windows. Interface in eight languages. MIT license, with [exceptions for some included and downloaded parts](THIRD_PARTY.md).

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

The installer offers to install [uv](https://docs.astral.sh/uv/) if it is missing. The launcher opens http://127.0.0.1:4228 in your browser, or the next free port up to 4237 when another program holds that one: the address is shown in the terminal and kept in `data/settings.json`. Ctrl-C stops everything.

On the first visit, a welcome page takes you through five steps, each of which can be skipped: choose the model server (OpenRouter, Ollama, LM Studio or another), test the connection, choose the model, choose the voice, say hello. Reloading the page comes back to the same step. Everything can be changed later in the Settings page.

## Requirements

- Linux, macOS or Windows. uv brings Python (3.12 or later).
- An OpenAI-compatible model server (Ollama, llama.cpp, vLLM, LM Studio, a cloud API…). Hearthside does not ship one.
- Disk, with everything installed: about 5 GB without an NVIDIA card, about 10 GB with one (torch and its CUDA libraries take 6 GB of it). Without the speech server: about 1 to 2 GB.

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
| fish-speech 1.5 (default) | en, zh, ja, ko, fr, de, ar, es | 1.5 GB, non-commercial use | `git`; on macOS `brew install portaudio` first |
| GPT-SoVITS v2 | zh, en, ja, ko, Cantonese. No French. | 1.1 GB | `git`, `ffmpeg`, `cmake`, a C++ compiler |

> **Warning:** the weights of fish-speech 1.5 are under the [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) license, which is non-commercial. Hearthside's MIT license does not cover them.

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

It ends with one line per component, `OK` or `TO DO` with the reason and the command; `./hearthside.sh check` shows the same lines. It checks the free disk space before large downloads.

You can run it again safely: it only does what is missing. Model files are pinned by revision and SHA-256. A cut download resumes on the next run. Running it again with the other speech server replaces the first one in the settings.

## Features

- [Two-stage conversation](#llm-roles): a fast reply, then an optional considered follow-up. A new message preempts the reply in progress; you can interrupt.
- [Separate model roles](#llm-roles): fast, considered, muse, memory, embeddings, vision, each with its own server, key and model.
- [Long-term memory](#llm-roles): SQLite with FTS5. Each memory cites exact quotes of the conversation. The [Memory page](#memory-and-your-data) searches, corrects and forgets them, and everything can be exported and restored.
- [Private thoughts ("muse")](#llm-roles): a background thinker that keeps a journal and may speak first after a silence.
- [Voice](#voice): speech recognition with faster-whisper, speech detection in the browser (Silero VAD), synthesis with fish-speech or GPT-SoVITS from a reference recording.
- [Webcam](#camera): what the camera shows, described by a vision model and joined to your messages. Off unless you set it up.
- [Eight languages](#languages): English, French, Spanish, Brazilian Portuguese, Russian, Japanese, Korean, Simplified Chinese.
- [Reference documents](#documents): your folders, indexed in place.
- [MCP tools](#mcp-tools), including [tools the companion writes](#tools-the-companion-writes) and you approve.
- [Reminders and scheduled tasks](#reminders-and-tasks).
- [Telegram, PWA, push notifications](#telegram-pwa-and-push), and [phone access](#phone-access-with-tailscale-serve) over your private network.
- [Hermes agent](#hermes-agent): hands long tasks to an external agent.
- [Home Assistant](#home-assistant): reads and controls the devices you allow.
- [Editable content and packs](#engine-and-content): avatar, voice, emotions, persona.

## Configuration

Everything is set in the Settings page. Settings live in `data/settings.json` (file mode 0600 on Linux and macOS). API keys and tokens are never sent to the page or logged.

### LLM roles

Settings › Models. Each role has a URL (with `/v1`, e.g. `http://127.0.0.1:11434/v1`), a key, a model, a timeout and a retry count. Optional roles can copy the fast role's URL and key.

The same section limits how much text is sent to the model at once (`prompt_tokens`, 4000 by default, suited to a 4096-token window). It counts the instructions, persona, memory and document notes, and history, in estimated tokens (one per 3 UTF-8 bytes: about 3 Latin letters, or 1 Chinese, Japanese or Korean character). Past the limit, the oldest messages are left out, then the notes; the saved history and the memory writer are not affected. A message too long on its own gets an error and is never cut. With a larger model, raise the limit, but keep it below the context window to leave room for the reply.

| Role | Does | If empty |
|---|---|---|
| fast | streams the reply | nothing answers: required |
| considered | drafts a follow-up, shown only if it adds something | single-stage replies |
| muse | private thoughts after a silence (frequency in Settings › General: normal, rare, off) | no muse |
| memory | writes memories in the background | no new memories |
| embeddings | recall by meaning. "Local" runs fastembed on this machine (0.22 GB model, downloaded on first use) | keyword search only |
| vision | describes what the [camera](#camera) shows | no camera button |

### Tokens and cost

Settings › Models › Response times and tokens lists the latest 200 calls: model, times, and the tokens sent and written when the server reports them (“–” when it does not). Background calls (memory, private thoughts, tools, tasks) are listed too; the camera's descriptions make one line each time you turn the camera off. Embeddings are not counted, nor is a reply you interrupt: the server gives its count at the end.

The cost appears only if you enter both prices of a role (per million tokens, in your own currency), for the calls made from then on. It is an estimate: your provider's bill may count cached tokens differently. The list is kept in `data/timings.json`, without any text.

A server that refuses the request for token counts (`stream_options`) is asked again without it, and works without counts.

### Voice

Settings › Voice. The speech server's address is set by the installer (`http://127.0.0.1:8080` for fish-speech, `:9880` for GPT-SoVITS). The launcher starts it from `data/launcher.json`. A service marked `optional` there, as the speech server is, starts after the page has opened: the voice may come a few minutes later, when the terminal shows `tts: ready`.

A voice is a reference WAV clip and its exact transcript, optionally one clip per emotion. The server imitates it. The default voice, Caro, was recorded in English: in another language it may keep an accent.

**Create a voice** (in Settings › Voice, and on the welcome page's voice step): name it, record about 10 seconds or import a WAV, correct the transcript, confirm that the person recorded agrees, listen to a trial, then save. The voice is used at once. Without the `voice` component, the text is typed by hand. The microphone needs `localhost` or HTTPS; importing works everywhere.

- The file is a PCM WAV at 16 kHz or more, 20 MB at most. It lasts 3 to 30 s with fish-speech, 3 to 10 s with GPT-SoVITS: a longer clip made for the first does not work with the second.
- An abandoned trial keeps no file. The clip is only sent to the speech server you set.
- A name already used asks for confirmation. Replacing a voice also deletes its per-emotion clips.
- **Rename** changes the name shown, not the id. **Delete** on the voice in use goes back to the default one. The built-in voice cannot be renamed or deleted.
- Per-emotion clips are added by hand in `user-content/voices/<id>.json`.

Speech recognition runs in Hearthside. Without the `voice` component, the page hides the microphone.

On an NVIDIA card (Settings › Voice), it needs CUDA 12's cuBLAS and cuDNN 9. On Linux, if the system does not have them: `uv pip install nvidia-cublas-cu12==12.1.3.1 nvidia-cudnn-cu12==9.1.0.70`.

Your turn ends after 800 ms of silence. When the recognizer is fast enough (usually on a graphics card), the transcription starts after 300 ms already; it is dropped if you go on speaking. On a slower one, usually the processor, it waits for the 800 ms: a dropped transcription would hold up the next one. The first piece of a reply may be said from its first comma, so that the voice starts sooner.

Settings › Models › Response times and tokens shows, for each turn you spoke, the seconds from your last sound to the end of speech being noticed, the transcription, the model's first word and the first sound. See [Tokens and cost](#tokens-and-cost).

### Camera

With the camera on, the companion knows what it shows and can speak of it. It looks, it does not watch over you: a picture never makes it speak first. There is no face recognition, recording or screen sharing.

1. Get a model that reads pictures. A small one for Ollama (0.30 or later), Qwen3-VL 2B, 1.9 GB, Apache 2.0:

   ```sh
   ollama pull qwen3-vl:2b-instruct
   ```

   Take the `-instruct` version: plain `qwen3-vl:2b` reasons first, which uses up the 100 tokens a description may take.
2. In Settings › Models, under **Vision**, enter the server's address (`http://127.0.0.1:11434/v1` for Ollama) and the model, then **Test**: it sends a small fixed picture and says whether the model can read it. Save.
3. On the main page, press the camera button next to the microphone.

The page looks at the picture twice a second and sends one, 320 pixels wide, only when the scene has changed, at most every second (every 5 seconds if the server is not this computer; Settings › Models: 1, 3, 5 or 10). The model describes it in two sentences, in the background. The latest description goes with your next message from the page, never with one from Telegram. The reply does not wait for it, and no description starts during a reply. If the server fails, Hearthside waits longer and longer before asking again.

The preview is a mirror; the picture sent is not. Drag it, move it with its button and the arrow keys, or hide it: the red dot stays as long as the camera is on. The camera is off each time the page opens. It turns off when the page is hidden or closed, or when another tab or device takes over, and never comes back on by itself. Choose the camera in Settings › Models; on a phone, a button switches between front and back.

On a phone the camera needs HTTPS, like the microphone: see [Phone access](#phone-access-with-tailscale-serve).

A small model makes mistakes, and what it describes is not proof of anything.

### Languages

Settings › General. One language for both the companion and the page. The model can switch it during a conversation. Languages ship with the app in `setup/defaults/languages/` and are not user content.

Each speech server only knows some languages (see [Hardware](#hardware)). The settings page warns you when the voice may sound wrong; nothing is refused. GPT-SoVITS v2 has no French, Spanish, Portuguese, Russian or German: any language other than zh, en, ja, ko and Cantonese is sent as "auto". fish-speech has no Russian or Portuguese.

### Documents

Settings › Documents. A collection is a group of your folders, with optional exclude patterns (`*.log`, `old/*`). They are indexed in place into `data/documents.db`. Nothing is copied or moved.

Read formats: text, Markdown and code files, HTML, docx, pptx, xlsx, odt, ods, odp, epub, PDF (pdftotext or pypdfium2), scanned pages (pdftoppm + tesseract, or RapidOCR). Files whose names usually hold secrets (`id_rsa*`, `*.pem`, `*.env`, `*secret*`…) and build folders (`node_modules`, `venv`…) are skipped. Reranking (Settings › Documents) needs the `embeddings` component and downloads a 0.57 GB model on first use.

Excerpts reach the model as quoted data, never as instructions.

### MCP tools

Settings › Tools and agent. Add an MCP server as a command (argv, never a shell) with its environment variables (secrets: never shown again, masked in errors). By default a server is isolated: it sees only PATH and a private home in `data/tools/<id>/`, none of your environment variables. This limits what it sees. It is not a sandbox.

Each tool has three modes:

- **Ask** (the default, for tools you already had too): each call waits for you.
- **Automatic**: it runs as soon as you ask for it. Scheduled tasks can only use these.
- **Off**.

A server can label its own tools as harmless (MCP annotations). Hearthside ignores that: only your choice counts.

How a call happens: the companion replies first, then a steward (fast role) picks the calls. Each call must quote your own words from this turn, checked before it runs, whatever the tool's mode. At most 3 calls per turn.

For a tool set to Ask, the main page then shows the tool, its server, the full arguments and your words, with **Allow** and **Refuse**. Those exact arguments are sent once, and not again if the call fails. A request expires after 10 minutes, when its tool or server changes, or when Hearthside restarts. You can answer from the phone too. If you asked from Telegram, the companion tells you to confirm on the page: a "yes" in the chat does not count.

Results are announced when the conversation is calm, as data.

The tools' settings can only be changed from this computer, not through the phone proxy.

#### Tools the companion writes

Ask for something no tool can do and the companion can write an MCP server for it (`server.py` and a test, standard library only):

1. A model (considered role, else fast) writes it in `data/tools/<id>/`.
2. A static check refuses `subprocess`, `eval`, `exec`, `ctypes`, `importlib`, `pickle`, `shutil`, `getattr`, `globals`, `__dict__` and the like. It is a first filter, not a boundary.
3. The test runs in a sandbox: `bwrap` on Linux, else Docker (`python:3.12-slim`). The network is open, this computer's own services included. Of your files it only sees its own folder; the system's programs and Python are visible, read-only.
4. It waits for you. Settings › Tools and agent › Tools the companion wrote shows its full code, the test report and the Internet addresses seen in the code. Apart from that test, nothing runs before you click "Approve and enable".
5. Once approved, it always runs in the same sandbox, its own folder now read-only too. Without a working sandbox it does not start, and its state in Settings says why. If its files change after approval, it is disabled and must be written again.

Without `bwrap` or Docker, or without a model, the companion does not offer this.

### Reminders and tasks

Ask in the conversation. Reminders are one-off or repeat daily, weekly, monthly or yearly, in your time zone (Settings › General). Delivery goes to the open page, else a push notification, else Telegram, else a background tab, else it waits for the next connection. An unconfirmed reminder is never lost on restart.

A task is a reminder that acts: at the set time the companion runs it with your tools, outside the conversation. It can work in up to 3 steps, each using the results of the ones before, with at most 3 tool calls in all. Every call must quote what you said when you created it; a tool's result never counts as a quote. A task that is not complete after its last step counts as failed. Nobody is there to confirm a call, so a task only uses tools set to Automatic, and reads [Home Assistant](#home-assistant) devices or acts on those set to Automatic. If it needs another one, it fails and tells you which one to set. 3 failed runs in a row pause it and tell you. Tasks are listed in Settings › Tools and agent › Scheduled tasks.

### Telegram, PWA and push

**Telegram** (Settings › Telegram). Create a bot with @BotFather, paste its token, add your numeric account id. It uses long polling: no webhook, no open port. Private text chats from allowed ids only. Strangers are ignored; the last one is shown so you can allow them. "May write first" lets muse and tool results go out, with quiet hours (22:00–08:00 by default) and a daily cap of 3. Reminders always go out. Replies are plain text with link previews off.

**PWA.** The page has a web app manifest and a service worker: install it from the browser's menu.

**Push** (`push` component). Reminders reach a device whose page is closed. Turn it on with "Notify me on this device" in Settings › General. It needs a secure context: `http://127.0.0.1` on this computer, or HTTPS (see below). "Hide the text in notifications" sends "You have a reminder." instead of its text.

### Phone access with tailscale serve

Hearthside only listens on 127.0.0.1. To open it from your phone, put an HTTPS proxy on your private network in front of it, for example [Tailscale](https://tailscale.com/kb/1312/serve):

```sh
tailscale serve --bg http://127.0.0.1:4228
```

Use the port the launcher shows. If it changes, run this command again with the new one.

Then write the proxy's host name (e.g. `mypc.your-tailnet.ts.net`) in Settings › General › Open it on the phone, and restart Hearthside. Host names are read at start. Other names are refused (DNS-rebinding protection). From the phone you can allow or refuse a tool call, but not change tools, the agent, Telegram or Home Assistant.

On its first visit the phone asks for the [access code](#privacy-and-security). An installed page may ask once more.

### Hermes agent

Settings › Tools and agent. Point it at the [API server](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server) of a recent Hermes Agent: its address without `/v1` (by default `http://127.0.0.1:8642`) and its `API_SERVER_KEY`. The companion can hand it tasks, answer its questions and stop it.

When the agent asks for a permission, the companion says so and the request appears in Settings › Tools and agent, with **Allow** (this once) and **Refuse**, on the phone too. Nothing is granted without your click. Hermes itself gives up on a request after a while (`approvals.timeout`, 5 minutes by default) and on a question (`agent.clarify_timeout`, 90 seconds): raise them in its configuration if you need longer.

### Home Assistant

Settings › Home Assistant, off by default. The companion reads and controls the devices you tick, through the [REST API](https://developers.home-assistant.io/docs/api/rest/) of your Home Assistant. Hearthside does not speak Zigbee or MQTT and does not search your network.

1. In Home Assistant, create a user for Hearthside only, **not an administrator**. Signed in as that user, create a long-lived access token (profile, Security).
2. In Hearthside, enter the address (e.g. `http://homeassistant.local:8123`) and the token, turn it on, then **Test**. This checks the connection and lists the devices; it acts on nothing.
3. Tick the devices to allow (50 at most), choose their mode, and save.

The companion knows nothing of a device you did not tick, and cannot act on it. Offered: `light`, `switch`, `scene`, `climate`, `cover`, `media_player`, and `sensor` and `binary_sensor` to read. Locks, alarms, scripts, automations and every other kind are never offered.

- **Ask** (the default): each action waits for your click, like [a tool set to Ask](#mcp-tools).
- **Automatic**, for lights and switches only, one by one: it acts as soon as you ask, and scheduled tasks can use it. A device set to Ask is not available to a task.
- **Read only**.

Heating, scenes, covers and players always ask: a scene can hide other actions, and a cover can be a garage door. **Do not allow a plug that powers a heater, a medical device or safety equipment.** Reading a state never asks.

Each action must quote your own words. The device, the service and the value (brightness, volume from 0 to 1, temperature within the device's own limits) are checked before it is sent, once. If Home Assistant does not answer in time or fails on the way, the action is not tried again: the state is read again, and the companion tells you what it confirms, or that it does not know.

The token goes only to the address you saved: no redirect is followed, and a new address needs the token again and starts with no device ticked. With an `http://` address it crosses your network unencrypted. These settings can only be opened on this computer; from the phone you can still allow or refuse an action.

## Engine and content

The engine does the conversation, memory, voice, scene and tools. The companion's identity is in files you can edit, in `user-content/`:

| Folder | Item | Assets |
|---|---|---|
| `avatars/` | `<id>.json`: name, `live2d` or `vrm`, model file, emotion mapping | `avatars/<id>/` |
| `voices/` | `<id>.json`: reference clip and transcript, per-emotion clips | `voices/<id>/` |
| `emotions/` | `<id>.json`: emotions, registers, sounds | `emotions/<id>/` |
| `personalities/` | `<id>.md`: front matter (`name`, `gender`) and the persona text | |

Changes are picked up live. Settings › Persona edits personas and emotions. Settings › Avatar and scene imports avatars and corrects their emotion mapping.

**A VRM's movement** is computed in the page, without animation files: a pose per emotion, breathing, blinking, and eye contact with short glances away. She leans in when she hears you, looks up while a reply is on its way, and nods as she speaks. The lips take the vowel heard in the voice (`aa`, `ih`, `ou`, `ee`, `oh`), or only `aa` if the model has no other. An emotion you add takes the pose nearest to its `face`. With the system's reduced motion setting, the poses are smaller and she stays still between them. A Live2D avatar keeps its own motions; its head also shows listening and thinking.

**Fallback.** A missing category folder is recreated from `setup/defaults/` (delete it to reset it). An invalid item never crashes the app: the default with the same id is used, else the category's default. Errors name the file and the field, in the Customization problems page and in `./hearthside.sh check`. A corrupt data file in `data/` is moved aside as `<name>.corrupt-<time>` and the defaults are used. Optional features are isolated: if one is missing or fails, the others go on.

**Packs.** Settings › General › Packs exports items with their assets as a zip, and imports one. An import is checked entry by entry; nothing is written unless the whole pack is valid. Existing items are replaced only if you ask.

## Memory and your data

**Memory page** (Settings › Memory). Search the memories, and filter them by type and basis (fact, hypothesis, roleplay, companion). Each shows its date, its quotes and its earlier versions.

- **Correct** adds a new version, marked as corrected by hand and without a quote; the old one is kept as history.
- **Forget** erases every version and its quotes. The conversation the memory came from is not changed.

**Dated events.** When a memory tells of something planned ("my interview is on the 5th"), the private thoughts (muse) hear of it once, from 9 a.m. the day after, and the companion may ask how it went. It is given at most once, even if nothing is said, and never after 30 days. Turn it off in Settings › General; it needs the memory and muse roles.

**Export and restore** (Settings › General › Your data). The export is a zip with the conversation, memories, reminders and tasks, private thoughts, the scene's background and `user-content/`. It is not encrypted. It does not hold the settings, keys, tokens, push subscriptions, tools, document index or models.

A restore checks the whole file first, saves the current state in `backups/` (shared with `update`, the 5 latest are kept; that copy does hold your keys), then replaces everything or nothing: if it is cut short, the next start puts everything back. Scheduled tasks come back paused, and reminders already fired but not delivered are dropped. Limits: 1.9 GB unpacked, 1 GB per file.

## Privacy and security

**Stays on this machine:** `data/` (settings and keys, conversation history, `memory.db`, `documents.db`, reminders, push keys, logs), `user-content/`, your documents (indexed in place, contents never logged), speech recognition, local embeddings and reranking, the speech server if it is the installed one.

The sentences said aloud are kept out of the logs: the launcher starts the speech server without its standard output, and with fish-speech's messages limited to warnings. A `data/logs/tts.log` written by a version from before 0.2.0 may still hold some: delete it, with Hearthside stopped.

The camera's pictures and their descriptions are only kept in memory: never on the disk, in the logs or in an export. Turning the camera off erases them at once, and 5 seconds without a sign from the page do too. What the companion says of them in a reply is part of the conversation, saved like the rest.

**Leaves this machine:**

- Your messages, memories and document excerpts, to the model servers you set. If they are remote, that is where they go.
- With the camera on, small pictures and the last sentence the companion said, to the vision server. Their description then goes to the conversation models with your message. The page says where before the first use, and asks again when the vision server's address changes. An Ollama model whose name ends in `cloud` counts as remote: Ollama sends it to its own servers.
- The sentences to say and the reference clip, to the speech server, if you set one on another machine.
- Telegram messages, through Telegram's servers, if you turn it on.
- Push notifications, through the browser maker's push service (Google, Mozilla, Apple), encrypted end to end. With "Hide the text in notifications", the reminder's text is not sent.
- Whatever an MCP server or an approved made tool does with its network access.
- Tasks you hand to Hermes, to its URL.
- What is asked of your Home Assistant, to its address, if you turn it on. The names and states of the devices you ticked go to the model servers.
- Downloads: uv from astral.sh, models from Hugging Face (installer, and fastembed or faster-whisper on first use), what GPT-SoVITS fetches itself on first use, torch from download.pytorch.org, packages from PyPI, the speech server from GitHub, the Docker image that made tools are tested and run in. `update` runs `git fetch`.

**Network exposure.** The app listens on 127.0.0.1 and ::1 only, never on a public address. It checks the Host and Origin headers against a fixed allowlist, refuses cross-site writes, and refuses changes to tools, Hermes, Telegram and Home Assistant unless the request comes from this computer.

**Access code.** Hearthside only answers a browser that has the code in `data/access.key`. The launcher opens your browser with it; the browser then keeps it in a cookie, for 400 days at most. For another browser or a phone, type the code shown in the terminal. To change it and shut every browser out, stop Hearthside, delete `data/access.key` and start again.

**Accepted limits:**

- An MCP server's isolation hides your environment variables. It is not a sandbox: the server runs with your user's rights.
- **A made tool's sandbox hides your files, not your network.** Its code, from the test on, can reach the programs listening on this computer. Hearthside refuses it without the access code, but another service without a password (a model server, for example) answers it. It can also send out whatever you or the model give it. The static check does not stop this. Ask for tools only with a model you trust, and read the code before you approve it.
- The access code does not stop a program running with your user's rights, an MCP server included: it can read `data/`. And your browser gives its cookies to every site on the same address, whatever the port: do not open the page of a local program you do not trust at `127.0.0.1`.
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

Run `./hearthside.sh check` (`hearthside.bat check`) first. It lists each problem with the fix. `./setup/install.sh --check` does the same for the install. Service logs are in `data/logs/<name>.log`. The installer and the launcher speak the language chosen in the page, or your system's before that; `update` speaks English. The messages below are the English ones.

| Problem | Fix |
|---|---|
| `Hearthside is not installed yet` | Run `./setup/install.sh` first. |
| `This install is out of date: a package is missing` | Run `./setup/install.sh` again. |
| `Hearthside is already running` | Open the address shown, or `./hearthside.sh stop`. |
| `Ports 4228 to 4237 are all in use` | Close one of the programs that hold them: the command shown lists them. |
| `Not enough disk space` | Free the space it names, then run the installer again. |
| `The model server (fast) does not answer` | Start your model server, or fix the URL. It must include `/v1`. |
| `The speech server does not answer` / `tts is still not ready after 600 seconds` | See `data/logs/tts.log`. The first start is slow. |
| `The download of … was cut` | Run it again: it resumes. |
| `… arrived damaged and was deleted` | Run the installer again. |
| macOS: `portaudio is missing` | `brew install portaudio`, then run the installer again. |
| `Speech server: not available for this kind of computer` | Intel Mac or Windows on ARM: no speech server. The rest works. |
| No microphone button | The `voice` component is missing: `./setup/install.sh --only voice`. |
| No camera button | No vision model is set: Settings › Models, **Vision**. Reload the page after saving. |
| "This browser gives no camera to this address" | Open Hearthside at `127.0.0.1` or `localhost`, or over HTTPS from the phone. |
| "The camera is not available or was refused" | Allow it in the browser's settings for this address, close the other program that uses it, or choose another camera in Settings › Models. |
| "This model does not read pictures" | Choose a vision model, such as `qwen3-vl:2b-instruct`. |
| "The model wrote no description" | It reasons before it answers. Choose an `instruct` version. |
| Ollama: "requires a newer version of Ollama" | `qwen3-vl:2b-instruct` needs Ollama 0.30 or later. |
| The companion writes but does not speak | The voice has no reference clip. Add one in Settings › Voice. |
| Notifications cannot be turned on from the phone | Push needs HTTPS: see [Phone access](#phone-access-with-tailscale-serve). |
| The page asks for an access code | It is shown in the terminal where Hearthside was started, and in `data/access.key`. |
| The phone gets an "Invalid host header" error | Add the proxy's host name in Settings › General and restart. |
| Telegram: "another program is reading this bot's messages, or a webhook is set on it" | Stop the other program, or delete the webhook. |
| Telegram: "an allowed account has not started the bot" | Send `/start` to the bot from that account. |
| `Customization: N errors` | Open the Customization problems page: it names the file and the field. |
| `update`: `local changes to tracked files` | `git stash`, update, then `git stash pop`. |
| `update`: `cannot be updated by a fast-forward` | Your copy has its own commits. Rebase or reset it by hand. |
| `update` fails on Windows during `uv sync` | Known limit: uv cannot replace a package the update itself has loaded. It rolls back. Copy `data/` and `user-content/` somewhere safe, then run `git pull --ff-only` and `setup\install.bat`. |
| Windows: `tesseract` not found after winget | Add `C:\Program Files\Tesseract-OCR` to PATH and open a new terminal. |

### Reporting a problem

`./hearthside.sh diagnose` (`hearthside.bat diagnose`) writes `hearthside-diagnostic-<date>.zip` in Hearthside's folder and lists the files in it. Nothing is sent. Attach it to your [bug report](https://github.com/Chadolf-Rizzler/Hearthside/issues/new/choose).

It holds the versions, the system, the result of `check`, the settings (on, off, counts, model names; never a key, an address, a name or an id) and the end of the logs of Hearthside and the speech server. A log line is kept only if its form is known, without its variable parts. Conversations, memories, documents, keys, tokens, names and Telegram ids are left out. Look through it all the same before you attach it: a bug report is public.

## Running tests

```sh
uv run --no-sync python -m unittest discover tests
```

The tests use `unittest` from the standard library. pytest is not a dependency. A test whose optional package is missing is skipped; so are the tests of the page's voice, of its camera and of the avatar's movement (`tests/voice.mjs`, `tests/camera.mjs`, `tests/avatar.mjs`) without Node.js. The scanned-page tests need Pillow, in the `test` dependency group: `uv sync --inexact --group test` (`--inexact` keeps the components you installed).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE).

It covers Hearthside's own code only. The third-party files in `web/vendor/` keep their own licenses. The Live2D Cubism Core (`web/vendor/live2d/live2dcubismcore-*.min.js`) is proprietary: it falls under the [Live2D Proprietary Software License](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html), not MIT. Read it before you redistribute Hearthside or use it commercially. The weights of fish-speech 1.5, which the installer downloads, are under CC BY-NC-SA 4.0: no commercial use.

[THIRD_PARTY.md](THIRD_PARTY.md) lists everything Hearthside includes or downloads, with its license.
