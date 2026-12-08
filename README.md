# Hearthside

**A local voice companion: a Live2D face, a cloned voice, a long memory, and a persona you can rewrite.**

Hearthside runs on your own machine. She hears you through the microphone, answers out loud, moves
a Live2D avatar while she talks, and remembers what you told her months ago. Her persona is plain
text in this repository, and the language model she thinks with is any OpenAI-compatible server you
point her at, on this computer or elsewhere.

## What it does

- **Voice in, voice out.** The page streams 16 kHz audio over a WebSocket; Silero VAD decides when
  you have finished a sentence, faster-whisper transcribes it, and her reply is split into
  sentences as it is written so she starts speaking before the answer is complete
  (`voice/`, `voice/sentences.py`).
- **Two reply tiers plus a private reflection tier.** A *surface* model blurts a quick reaction, a
  *deep* model writes what she actually says and thinks, and a *reflection* model keeps a private
  log and can raise a thought for later. A fourth role, *memory write*, extracts facts from a
  finished turn (`brain/`, `brain/persona/`).
- **One model server, four roles.** The model server is any OpenAI-compatible endpoint (vLLM,
  llama.cpp, LM Studio, LocalAI, a hosted API); the four roles are chosen in `config/settings.json`
  under `llm` and can share one model (`brain/roles.py`).
- **A Live2D avatar with emotion tags.** Her spoken lines carry `[register_emotion]` tags that pick
  motions, expressions and lip-sync parameters (`contract/emotions.py`, `web/avatar.py`,
  `web/static/js/live2d/`).
- **Long-term memory.** Facts are stored with the quoted speech that supports them, embedded with
  BAAI/bge-m3 cut to 768 dimensions, and recalled by hybrid search (`memory/`).
- **Tools over MCP, off until you turn them on.** Shell commands, file access, a browser agent: any
  MCP server can be attached, with no per-tool approval step (`tools/`,
  `config/mcp_servers.example.json`).
- **Six interface languages**, registered by the dictionaries themselves: English, French, Japanese,
  Korean, Cantonese and Chinese (`web/static/i18n/`).
- **A launcher that explains itself.** `./hearthside.sh` runs a pre-flight check, starts her four
  processes, shows a live dashboard, and stops only what it started (`hearthside/`).

## Requirements

| | |
| --- | --- |
| OS | Linux, glibc 2.28 or newer (`hearthside/platform_compat.py`, `scripts/install_voice.py`) |
| Python | 3.11 (3.12 is accepted; the setup looks for 3.11 first) |
| GPU | NVIDIA with CUDA, using the CUDA 12.8 builds of torch — or no GPU at all with `--cpu` |
| Disk | about 29 GB for the whole stack (the setup warns below 40 GB; `pip cache purge` gives back about 6 GB) |
| Other | `git` (the voice engine is cloned at a pinned tag), and optionally a Hugging Face token for gated downloads |

CPU-only works: speech recognition and the memory embedder move to the CPU, and everything is
slower.

## Set her up

Run the setup with the Python already on this machine; it finds 3.11 (else 3.12) and runs itself
again with it.

```bash
python -m scripts.install          # NVIDIA GPU: CUDA 12.8 builds of torch
python -m scripts.install --cpu    # no NVIDIA GPU
python -m scripts.install --check  # what is installed and what is missing; changes nothing
```

It creates two virtual environments (`envs/`), downloads the speech model into the Hugging Face
cache, and builds her voice server under `vendor/`. Every step is safe to run again; a summary ends
with one `OK` / `--` / `!!` line per part, each `!!` with its fix. No voice pack or Live2D model is
installed: put a voice pack in `data/voice/` (`character.json`,
`references/emotions.json` and its reference clips).

Then:

```bash
./hearthside.sh              # start her; her page opens at http://localhost:53000
./hearthside.sh check        # pre-flight only; starts nothing
./hearthside.sh stop         # stop what this folder started
```

The voice server alone, or a check without installing anything:

```bash
python scripts/install_voice.py --verify       # check every file against its pinned size and SHA-256
python scripts/install_voice.py                # the voice server only
```

## Minimal configuration

The setup writes `config/settings.json` (mode `0600`, never committed);
`config/settings.example.json` is its template. The keys that matter first:

- `app_python`, `brain_port`, `chat_port`, `tts`, `embedder` — written by the setup.
- `llm` — the model server's `base_url`, its `models`, and one `selections` entry per role. The page
  under **Models** detects the server and sets the four roles; a key, if the server wants one, is
  kept in the same section.
- `tools` — the tool layer stays off until `"enabled": true`; its servers live in
  `config/mcp_servers.json`, hand-edited from `config/mcp_servers.example.json`.

Every key and every environment variable is listed in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Architecture in one sentence

Four local processes on loopback — her brain (Flask + Socket.IO, port 5202), her speech gateway
(FastAPI + the pages, port 53000), her memory embedder (port 8011) and her voice server (Socket.IO,
port 8002) — optionally joined by MCP tool servers. See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the diagram and the full turn.

## Security

Hearthside has **no user authentication** and is meant for `localhost`. Write routes are gated by an
origin check (`web/origins.py`) plus an action header, but a request that sends no `Origin` header is
accepted by design, and any tool you enable gives the model real powers on your machine. Read
[docs/SECURITY.md](docs/SECURITY.md) before opening a port, and enable tools one at a time.

## Documentation

| Document | What it covers |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | processes, ports, a turn from microphone to speaker, model roles, `AppContext` |
| [docs/INSTALL.md](docs/INSTALL.md) | CPU and GPU installs, downloads, verification, troubleshooting |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | every `config/settings.json` key and every `HEARTHSIDE_*` variable |
| [docs/TOOLS.md](docs/TOOLS.md) | the MCP tool layer, enabling servers, what is approved and what is not |
| [docs/VOICE_AND_AVATAR.md](docs/VOICE_AND_AVATAR.md) | speech pipeline, Fish Speech, the voice pack, the Live2D model, hash checks |
| [docs/MEMORY.md](docs/MEMORY.md) | embeddings, storage layout, extraction and recall |
| [docs/SECURITY.md](docs/SECURITY.md) | what protects her routes, what does not, how to deploy safely |
| [docs/LICENSES.md](docs/LICENSES.md) | third-party components and their licenses |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | dev setup, tests, lint, reference check, commit style |

## Naming

Everything in the tree uses the Hearthside name: the package is `hearthside/`, the environment
variables are `HEARTHSIDE_*`, and the entry point is `hearthside.sh`. Some older
`HEARTHSIDE_HANE_*` variable names are still read, and the legacy brain-URL constant is still
exported from `hearthside/config.py` for code written against it. Her persona name is not fixed in
the code: it is `app.persona_name` in `config/settings.json`, and `Companion` is only the default
until you set your own.

## Licenses

Hearthside's own source has no license file yet: **the license of this code is not decided here**.
Third-party components — her voice and avatar, the Live2D runtime, Fish Speech, Whisper, bge-m3 and
the main dependencies — are listed with their terms in [LICENSES.md](LICENSES.md). Her voice and
Live2D model are personal use only, 18+.

## Contributing

See [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) for the development environment, the test suite,
the linter, and the checks that must stay green before a pull request.
