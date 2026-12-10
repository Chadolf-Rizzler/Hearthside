# Hearthside

Hearthside is a self-hosted AI companion you talk to out loud. A Python brain (Flask + Socket.IO) runs the
conversation, a speech gateway recognises your voice and serves the page, a Fish Speech server speaks her lines,
a local embedder gives her a long-term memory, and a Live2D model on a web page is her face. Everything except the
language model and the optional Telegram channel stays on your machine.

There is no account, no cloud service and no telemetry. You bring an OpenAI-compatible model server (LM Studio,
llama.cpp, vLLM, LocalAI, a hosted API if you accept what that sends out — see [SECURITY.md](docs/SECURITY.md)).

> Documentation status: this file and `docs/` describe the code in this repository. Where the code and older
> screenshots or messages disagree, the code wins; gaps and suspected bugs are listed in
> [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

## What she does

- **Voice conversation.** Push-to-talk or open microphone, Silero VAD, faster-whisper recognition, streaming replies,
  sentence-by-sentence speech, and barge-in (talking over her cuts her off and keeps about four words of where she was).
- **A stage, not a chat box.** A Live2D Cubism model on the page, transcription bubbles, mouth movement from the
  audio, expressions chosen from the text's emotion tags.
- **Three extra layers of thinking.** A cheap *surface* pass decides whether a reply is enough; the *deep* pass writes
  what she actually says; a *reflection* pass can be asked for more help (`[[THINK_MORE]]`), runs on her idle rhythm,
  and may speak first.
- **An emotion and voice contract.** 69 `<register>_<emotion>` keys (polite, casual, serious, intimate, whisper),
  9 sound effects, a fixed tag syntax, and a self-checked prompt template.
- **Long-term memory.** Every finished turn is archived as evidence, distilled into facts by the model, embedded with
  bge-m3 (768 dimensions), and recalled with BM25 + cosine similarity. Stored as plain JSON and float32 files under
  `data/memory/`.
- **Tools.** An MCP client (stdio or streamable HTTP). After she has spoken, a small "clerk" call turns what she agreed
  to into tool calls, checking the user's own words. Hermes, an optional personal task agent, plugs in as one MCP server.
  The brain also offers its own built-in tools (today: reminders), so a feature needs no second process.
- **Reminders.** "In twenty minutes, remind me to drink water", one-shot or repeating, listed and cancelled in
  Settings. They are delivered in her voice on the stage, else on Telegram, else at the next connection; they survive
  a restart, and the off period is accounted for at start-up.
- **Her own documents.** Name any folder on your disk — an absolute path such as `/home/you/Documents` — and she
  answers from your notes, Markdown, Word documents, PDFs, web pages and source code where they already are
  (nothing is copied):
  each folder is a collection, cited by file name, across collections and languages. Hybrid BM25 + bge-m3
  retrieval, local by default, with one switch before any excerpt may reach a remote model.
- **My tools.** Ask her for a small tool and she writes a FastMCP server under `servers/<name>/`, checks it, and
  installs and switches it on herself; the Settings page keeps the review route (read, edit, check, approve). It is
  not a sandbox. See [docs/MCP_BUILDER.md](docs/MCP_BUILDER.md).
- **Text her on Telegram.** An optional separate service, a Telethon userbot on her own account: long polling only,
  default deny, text only, same character, memory and history as the page.
- **English, French, Japanese and Korean** interface and spoken languages, derived from the dictionaries; see
  [docs/LANGUAGES.md](docs/LANGUAGES.md).

## Requirements

| | |
| --- | --- |
| Python | **3.11 or newer** (3.11–3.14 run her app; 3.11 and 3.12 are the tested ones). Her voice server needs 3.11 or 3.12: it pins `numpy 1.26.4`, which has no wheels for 3.13+. |
| GPU | Optional. An NVIDIA card with a CUDA 12.8 driver uses the CUDA builds; without one the setup installs CPU builds and speech/memory run on the CPU (slow). |
| Disk | About **29 GB** with her voice (two Python environments, torch twice, models); the installer warns below 40 GB. `pip cache purge` gives back about 6 GB. |
| System packages | `libsndfile` for audio I/O; `ffmpeg` only for Opus output (WAV is the default and needs none). |
| Model server | An OpenAI-compatible server with a chat model. She cannot answer until one is configured. |
| Assets you supply | A Live2D Cubism 3/4 model in `data/model/` and a Fish Speech voice pack in `data/voice/`. Neither is shipped. |
| OS | Linux is the tested path. macOS and Windows work in principle, with the caveats in [docs/INSTALL.md](docs/INSTALL.md#5-windows-and-macos). |

## Quick start

```bash
git clone <this-repository> Hearthside
cd Hearthside

# 3.11+ on the PATH (3.11/3.12 preferred; her voice server needs one of those). --cpu without an NVIDIA GPU.
python -m scripts.install

./hearthside.sh            # start; her page opens at http://localhost:53000
```

On first launch the page asks for your name, her name, your city, her time zone, the language you speak, and the
address of your model server (with a key and a model if it needs them). That writes `config/settings.json`.

Other commands:

```bash
./hearthside.sh check      # pre-flight: ports, interpreter, speech model, voice, Live2D, model server, tools — starts nothing
./hearthside.sh stop       # stop what this folder started, and nothing else
# Windows: .\hearthside.ps1 (or hearthside.bat), with the same start / check / stop commands
python -m scripts.install --check     # what is installed, what is missing; changes nothing
python -m scripts.install --reinstall # run every pip step again
```

`scripts/install.py` runs in two halves: the app environment, the speech model, the memory model and `settings.json`
first, then `scripts/install_voice.py` (the Fish Speech environment, the pinned weights, ffmpeg). It is safe to re-run;
finished steps are skipped. See [docs/INSTALL.md](docs/INSTALL.md).

## Architecture in one picture

```mermaid
flowchart LR
    Browser["Web page<br/>127.0.0.1:53000"] -->|"/ws/dialog: PCM, control"| Speech["Speech gateway<br/>FastAPI + Socket.IO<br/>Silero VAD, faster-whisper"]
    Speech -->|"Socket.IO message"| Brain["Brain<br/>Flask + Socket.IO<br/>:5202"]
    Brain -->|"POST /embed"| Embed["Embedder<br/>bge-m3, 768 dims<br/>:8011"]
    Brain -->|"OpenAI-compatible /chat/completions"| LLM["Your model server<br/>(address in settings.json)"]
    Speech -->|"Socket.IO tts_request_gateway"| TTS["Voice server<br/>Fish Speech v1.5.0<br/>:8002"]
    TTS -->|"audio_ready (WAV)"| Speech
    Brain -->|"MCP (stdio / HTTP)"| Tools["Tool layer<br/>MCP servers, Hermes"]
    Brain -->|"http://127.0.0.1:5211"| Msg["Messenger service<br/>Telegram long polling"]
    Launcher["hearthside launcher<br/>python -m hearthside"] -.->|"starts, watches, logs"| Speech
    Launcher -.-> Brain
    Launcher -.-> Embed
    Launcher -.-> TTS
    Launcher -.-> Msg
```

A turn, short version: page audio → VAD → ASR → brain → memory recall → surface → deep → speech segments → voice
server → audio → page and Live2D. The full sequence, the reflection tier and the memory pipeline are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Documentation

| Document | What is in it |
| --- | --- |
| [docs/index.md](docs/index.md) | Index of every document |
| [docs/INSTALL.md](docs/INSTALL.md) | Both environments, model downloads, CPU mode, per-OS notes, upgrades, backups |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every key of `settings.json`, `messengers.json`, `mcp_servers.json`; ports; where secrets live |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Processes, the turn pipeline, the contract, memory, the tool layer, the web UI |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | The real error messages, and what each one means |
| [docs/SECURITY.md](docs/SECURITY.md) | Threat model, what leaves the machine, prompt injection, hardening |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Layout, tests, adding a language, a persona, a tool server, a channel |
| [docs/MESSENGERS.md](docs/MESSENGERS.md) | Setting up the Telegram channel |
| [docs/SCHEDULER.md](docs/SCHEDULER.md) | Reminders: times, repeats, delivery, the page, the limits |
| [docs/RAG.md](docs/RAG.md) | Documents: formats, collections, retrieval, the remote-model switch |
| [docs/MCP_BUILDER.md](docs/MCP_BUILDER.md) | "My tools": generating, checking, installing and approving an MCP server |
| [docs/LANGUAGES.md](docs/LANGUAGES.md) | The four languages, a legacy `zh` setting, adding one |
| [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | What is broken, limited or unverified today |
| [CONTRIBUTING.md](docs/CONTRIBUTING.md) | How to contribute |

## Honest limitations

- **No authentication.** Every port binds `127.0.0.1` and the pages refuse other origins, but anything that can reach
  localhost can drive her. Do not expose these ports to a network. See [docs/SECURITY.md](docs/SECURITY.md).
- **Linux is the tested path.** The launcher finds processes and port owners through `psutil` on Linux, macOS and
  Windows (falling back to `/proc` on Linux when it is absent), and ships `hearthside.sh`, `hearthside.ps1` and
  `hearthside.bat`. Only the Linux path has been exercised here: the Windows and macOS launchers and process checks
  are untested on a real machine.
- **The voice pack and the Live2D model are not installed.** The setup installs the *engine* (Fish Speech and its
  weights) and the page, but `data/voice/` and `data/model/` stay empty until you put a pack and a model there. Some UI
  and pre-flight messages say the setup brings them; that is wrong today (see [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md)).
- **Voice cloning needs reference clips.** Every emotion tag needs a short clip *and* its transcript; missing tags fall
  back to `neutral1`.
- **One conversation.** One page holds the dialog at a time: opening a second tab takes it over, and the older tab
  is disconnected with a clear message (its microphone and playback stop, and it does not reconnect). Two tabs cannot
  talk side by side. Telegram messages are handled one at a time.
- **Telegram v1 is text only.** Voice notes, images, files and forwards get a polite refusal. There is no webhook and
  no message editing.
- **Tools have no per-tool policy.** Every tool of an enabled MCP server is callable, and the agent's approval requests
  are granted automatically by the brain. Only enable servers you would let an agent use unattended.
- **A generated tool is not sandboxed.** "My tools" reduces the surface (syntax, AST warnings, a scrubbed environment)
  but approved code runs with your own permissions. It can only be created from an explicit user action, and approval
  happens in the page alone.
- **Documents are off by default.** Once they are on, the excerpts retrieved for a turn are part of the prompt, so
  they go to the model server you configured — local or remote. The index itself never leaves this machine
  (`docs/SECURITY.md`).
- **No license yet.** The code ships without a license file; third-party licenses impose real constraints (Fish Speech
  weights are non-commercial, Live2D Cubism Core is proprietary).
- **No packaged build.** `hearthside.ps1` and `hearthside.bat` now mirror `hearthside.sh`, but nothing is bundled
  into an installer, and Windows has not been exercised end to end here.

## License

No license has been chosen for this repository yet, so nothing here may be copied, published or distributed.
