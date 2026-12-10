# Installing Hearthside

Hearthside runs from its own folder; nothing is installed system-wide and no package is published. The setup script
builds two Python environments under `envs/`, downloads the models into your Hugging Face cache, writes
`config/settings.json`, and checks that everything imports.

- App environment: `envs/app` — brain, speech gateway, memory embedder, launcher.
- Voice environment: `envs/tts` — the Fish Speech server. It pins its own torch and `numpy`, so it cannot share the
  app's environment.
- Engine checkout and weights: `vendor/tts-engine/` (git-ignored, made by the setup).
- Hugging Face cache: `~/.cache/huggingface/hub` by default (`HF_HOME` / `HF_HUB_CACHE` move it).

## 1. Before you run anything

| Need | Detail |
| --- | --- |
| Python 3.11 or newer | Her app runs on 3.11–3.14 (3.11 and 3.12 are the tested ones). **Her voice server needs 3.11 or 3.12**: it pins `numpy 1.26.4`, which has no wheels for 3.13+. On 3.13+ the setup installs her app and says the voice is unavailable, with the command to add it from a 3.12 interpreter. |
| ~29 GB free | Two environments, torch twice, the speech model, bge-m3 and the Fish Speech weights. The setup warns below 40 GB. |
| `libsndfile` | Required by `soundfile` (microphone and audio files). |
| `ffmpeg` | Only for Opus output. Hearthside asks for WAV, so it is optional; the setup downloads a static Linux x86_64 build when none is found. |
| NVIDIA driver | Only for GPU mode. The CUDA builds target CUDA 12.8. Without a card, use `--cpu`. |
| Model server | Any OpenAI-compatible server (`http://host:port/v1`). It is configured on the page after the first start. |

Run the setup from the repository folder:

```bash
python -m scripts.install            # GPU if nvidia-smi answers, CPU otherwise
python -m scripts.install --cpu      # force CPU builds
python -m scripts.install --check    # report only, change nothing
```

Useful flags (`python -m scripts.install --help`):

| Flag | Effect |
| --- | --- |
| `--cpu` | CPU builds of torch; speech recognition and memory run on the CPU; `settings.json` gets `stt.device: "cpu"`, `stt.model: "small"`, `stt.compute_type: "int8"` and `embedder.device: "cpu"`. |
| `--python PATH` | The interpreter that builds the environments (3.11+; her voice server still looks for a 3.11/3.12 of its own). |
| `--check` | Print what is installed and missing, install nothing. |
| `--reinstall` | Run every pip step again (repairs damaged files). |
| `--no-token-prompt` | Do not ask for a Hugging Face token. |
| `--keep-downloads` | Keep downloaded archives in `downloads/`. |
| `--self-test` | Start the voice server once and synthesize one line. |

The setup prints one row per step (`OK`, `--`, `!!`) and is safe to re-run: the app environment is stamped with a
SHA-256 of its requirement list, so pip only runs again when that list (or the torch constraint file) changed.

### The Hugging Face token (optional)

Without a token, Hugging Face may throttle model downloads to roughly 50 KB/s. The setup offers to take a free
read-only token and saves it where `hf auth login` keeps it (`$HF_HOME/token`, default
`~/.cache/huggingface/token`). Delete that file to forget it. The token is sent to `huggingface.co` only, never to a
mirror named by `HF_ENDPOINT`.

## 2. What the setup downloads

| Model | Used by | Notes |
| --- | --- | --- |
| faster-whisper `large-v3-turbo` (GPU) or `small` (CPU) | Speech recognition | `settings.json → stt` can name another size. Stored in the Hugging Face cache. |
| `BAAI/bge-m3` | Memory embedder | ~2.3 GB. Cut to 768 dimensions. `settings.json → embedder.model` can name another folder or model. |
| Fish Speech v1.5.0 weights | Voice server | `fishaudio/fish-speech-1.5`, revision `275a984d…`, 5 files (~1.47 GB in total), each checked against a pinned SHA-256. |
| Fish Speech engine | Voice server | Git checkout of `fishaudio/fish-speech` at tag `v1.5.0` (commit `7902e408…`) in `vendor/tts-engine/fish-speech`. |
| ffmpeg static build | Opus output | Linux x86_64 only, from BtbN's `gpl` builds (rolling release, checked against GitHub's SHA-256). Other systems: install ffmpeg yourself. |

Nothing is downloaded into `data/`. The setup creates `data/rag/` (her documents) and `config/messengers.json` from
`config/messengers.example.json` (Telegram, off) — see "Her documents and her channels" below.

## 3. First start

```bash
./hearthside.sh                    # or: python -m hearthside
./hearthside.sh start --no-browser # headless machine: do not open a browser
```

The launcher starts the voice server, the messenger service (if enabled) and Hermes (if configured) in parallel, then
the embedder, the brain and the speech gateway, and opens `http://localhost:53000`. The first page load shows the welcome form:
your name, her name, your city, her time zone, the language you speak, and the model server. It writes
`config/settings.json → app` and creates `config/settings.json → llm`.

On Linux, an earlier Hearthside started from the same environment is cleaned up before the new one starts; if another
program holds one of the ports, `hearthside check` and the launcher name it.

Before you start, or any time later:

```bash
./hearthside.sh check
```

It prints one line per check and exits non-zero when a line is `!!`. It loads no model and makes no model request.

## 4. CPU mode

CPU mode is supported but slow: recognition (`small`/`int8`), memory embedding (`fp32`) and speech synthesis all run on
the processor. Fish Speech chooses its device automatically (`cuda` → `mps` → `cpu`); on a CPU expect synthesis much
slower than real time. Memory use is roughly: app environment idle a few hundred MB, bge-m3 ~2 GB, Fish Speech a few GB
plus the model.

Upgrade an existing install to CPU mode by editing `config/settings.json` (`stt`, `embedder`) and reinstalling with
`python -m scripts.install --cpu --reinstall`, or simply delete `envs/` and run the setup again with `--cpu`.

## 5. Windows and macOS

Both are intended to work; Linux is the tested path. Concretely:

**Windows**

- Install Python 3.11 or 3.12 (`py -3.11`), then use `hearthside.ps1` (or double-click `hearthside.bat`) for start,
  check and stop; they mirror `hearthside.sh`. `python -m hearthside` from the app environment also works.
- `settings.json` will name `envs\app\Scripts\python.exe`; the launchers read it as written, and a `bin/python`
  written on Linux maps back to `Scripts\python.exe` when that is the layout actually present
  (`hearthside/platform_compat.py`).
- no ffmpeg is downloaded: install it (`winget install Gyan.FFmpeg`) only if you need Opus.
- **Untested:** the launcher identifies processes and port owners through `psutil` (installed with her app
  environment), which supports Windows; the port-owner rows, "still running" hints, the grace cleanup of an earlier
  instance and `hearthside stop` have only been run on Linux here.
- Hermes, if used, is expected at `%LOCALAPPDATA%\hermes`.

**macOS**

- Install Python 3.11 or 3.12 (Homebrew or `uv python install 3.12`); `bin/python` and `Scripts\python.exe` are
  both recognized. Use `./hearthside.sh`, or `python -m hearthside` from the app environment.
- No NVIDIA card, so use `--cpu`. Fish Speech can use MPS (Apple GPU) when torch reports it; recognition and embedding
  stay on the CPU.
- ffmpeg must be installed with Homebrew if you want Opus.
- **Untested:** process and port-owner detection now goes through `psutil` on macOS too, but has not been run on a
  real Mac here.

## 6. Her documents and her channels

The documents are not moved into the project: Settings → Her documents names the folders to read, absolute paths
such as `/home/you/Documents`, and they are indexed where they are (each folder is one collection). Files you add
from the page go to `data/rag/inbox/`, next to the index. The setup only makes `data/rag/` and its `README.txt`; the
switch ships off, and nothing is sent to a remote model server unless you turn that on too.

The Telegram channel ships as `config/messengers.json` (created from its example, off; an existing file is never
overwritten). It runs as a Telethon **userbot**: create an application at my.telegram.org, run
`python -m messengers.login` once (it writes the api_id, api_hash and session to `settings.json`, mode 0600), then add
your numeric user id and switch it on in Settings → Text her. The page only learns whether a login is saved. Switching
the channel on or off takes effect on the next start of the stack.

## 7. The voice pack and the Live2D model

The setup installs the *engine* and creates `data/voice/` and `data/model/`, each with a `README.txt`; it installs no
voice and no face (both are licensed, so none is downloaded or shipped). Until you add files, `hearthside check`
reports both rows as errors, with the path to use.

A voice pack is a folder in `data/voice/` (or one subfolder of it) with:

```
data/voice/
  character.json              # {"name": "...", "language": "English", ...}
  references/
    emotions.json             # { "<register>_<emotion>": {"audio": "file.wav", "text": "transcript"}, ... }
    <clip>.wav                # one short reference clip per emotion tag
```

Every tag needs both a clip and its transcript; missing tags fall back to `neutral1`. One usable clip is enough to
start; matching more tags gives her more expressions.

A Live2D model is a Cubism 3/4 model containing a `.model3.json` (optionally `banks.json` for expression/motion banks,
`display_name`, and stage placement). Any Cubism model works. Both layouts are supported:

```
data/model/
  Monika.model3.json          # its files directly in data/model/ (the documented layout)
  Monika.moc3
  texture_00.png
  motions/idle.motion3.json

data/model/Monika/            # or one folder per model, with its .model3.json at its top
  Monika.model3.json
  ...
```

The model3.json names its textures, motions, physics and pose files relative to itself: keep them next to it (or in
subfolders) at the paths it declares. The stage and `./hearthside.sh check` say where to put the files when none is
found.

## 8. Upgrading

```bash
git pull
python -m scripts.install --check      # what changed since the last install
python -m scripts.install              # install what changed (requirements are re-run only when they changed)
./hearthside.sh                        # restart
```

The setup never overwrites `config/settings.json`; it only creates it when missing and validates the interpreters it
names. It creates `config/messengers.json` from its example when that file is missing, and never touches an existing
one. It does rewrite `config/mcp_servers.json`'s `hermes` entry when Hermes is configured (the key, and its autostart
path) — review that file after an upgrade if you edited it by hand.

An older install that never ran the setup since the knowledge base and Telegram arrived gets `data/rag/` and
`config/messengers.json` from one `python -m scripts.install` (the page still adds the files and the token).

## 9. Backing up and restoring

Back up:

| Path | What it is |
| --- | --- |
| `config/settings.json` | Identity, ports, models, keys (mode 0600) |
| `config/mcp_servers.json` | Tool servers and the Hermes key (mode 0600) |
| `config/messengers.json` | Telegram switches, allowlist, limits |
| `data/memory/` | Her memory: snapshot, vector sidecar, job files, quarantine |
| `data/history/` | `conversations.json` and `thinking_log.json` |
| `data/voice/`, `data/model/`, `data/sfx/` | Your voice pack, Live2D model and sound files |
| `data/logs/` (optional) | Diagnostics |

Do not back up `envs/`, `vendor/` or `downloads/`; they can be rebuilt. The Hugging Face cache can be re-downloaded.

Restore by copying those folders back into a fresh clone and running `python -m scripts.install` (it will not touch
`config/settings.json`). The memory profile records which embedding model made its vectors
(`data/memory/live/embedding.json`); if you change `embedder.model` or the 768 dimensions, the brain refuses to open the
old profile rather than mixing vectors — restore that file together with the profile, or start a new profile folder.

Keep the permissions: `config/settings.json`, `config/mcp_servers.json` and `config/messengers.json` are written 0600.
On a shared machine, `chmod 600 config/*.json` after restoring.

## 10. Removing

Stop the stack (`./hearthside.sh stop`), then delete `envs/`, `vendor/`, `downloads/`, `data/` and the JSON files in
`config/` you no longer want. Nothing is registered with the system; there is no service, no registry key and no
uninstaller.
