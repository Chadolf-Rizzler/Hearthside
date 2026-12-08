# Installing Hearthside

## What you need

- **Linux** with glibc 2.28 or newer. `hearthside/platform_compat.py` states that Hearthside runs on
  Linux; the voice setup refuses to fetch the static ffmpeg build on anything else.
- **Python 3.11** (3.12 is accepted). The setup looks for 3.11 first, then 3.12, and re-runs itself
  with the one it finds.
- **`git`**, used to clone Fish Speech at its pinned tag.
- **A Hugging Face token** if a download is gated. The voice repository is public from Hearthside's
  public release on; before that it needs a read token, given in `HF_TOKEN` or through a saved
  `hf auth login`.
- **Disk:** about 29 GB for the whole stack. The setup warns below 40 GB free; `pip cache purge`
  afterwards gives back about 6 GB.

## GPU or CPU

| | GPU | CPU |
| --- | --- | --- |
| Flag | none (the default) | `--cpu` |
| torch | 2.10.0 `+cu128` for the app, 2.9.1 `+cu128` for the voice | `+cpu` builds |
| Speech recognition | `large-v3-turbo`, `float16` | `small`, `int8` |
| Memory embedder | `float16` on the GPU | `float32` on the CPU |
| Speed | what the stack is designed for | works, noticeably slower |

The device is detected with `nvidia-smi`. Without an NVIDIA card, pass `--cpu`; if you have a card
but no driver, install the driver and run the setup again instead of falling back to the CPU.

## Install

Run the setup from the repository root, with the Python already on this machine:

```bash
python -m scripts.install          # GPU
python -m scripts.install --cpu    # CPU
```

It creates two environments, then her models and configuration:

1. `envs/app` — `requirements.txt`: her brain, the launcher, faster-whisper, Silero VAD, the speech
   gateway, the embedder, and torch from the matching index.
2. The faster-whisper speech model, in the Hugging Face cache.
3. The memory model (BAAI/bge-m3, about 2.3 GB), in the Hugging Face cache.
4. `config/settings.json`, written `0600` from `config/settings.example.json`.
5. The Fish Speech checkout and the voice environment (`scripts/install_voice.py`). No voice pack
   is installed: put one in `data/voice/` (`character.json`, `references/emotions.json`
   and its reference clips).

Every step is idempotent: what is in place is verified and skipped, downloads resume from `.part`
files, and the run ends with one `OK` / `--` / `!!` line per part, each `!!` carrying its fix. The
exit code is 1 if anything failed, 130 after Ctrl-C.

Useful flags (`python -m scripts.install --help`):

| Flag | Effect |
| --- | --- |
| `--check` | report what is installed and what is missing; change nothing |
| `--reinstall` | run every pip step again |
| `--python PATH` | the base interpreter to build the environments from |
| `--keep-downloads` | keep the downloaded archives |
| `--self-test` | also start the voice server once and synthesize a line |

## The voice server alone

The voice server setup is also a standalone script:

```bash
python scripts/install_voice.py                    # the voice server (torch, Fish Speech, its models)
python scripts/install_voice.py --cpu              # no NVIDIA GPU
python scripts/install_voice.py --verify           # check every file; download and install nothing
```

`--verify` is the check to run first when something sounds wrong: it compares the Fish Speech
checkout and the voice server's files against the sizes and SHA-256 values pinned in
`scripts/install_voice.py`, and reports what is missing or different. Details in
[VOICE_AND_AVATAR.md](VOICE_AND_AVATAR.md).

## Start, check, stop

```bash
./hearthside.sh            # start her; the page opens at http://localhost:53000
./hearthside.sh check      # pre-flight only, starts nothing, loads no model
./hearthside.sh stop       # stop what this folder started, and nothing else
./hearthside.sh start --no-browser
```

`check` prints one line per pre-flight item and exits non-zero when something is a `!!`. Logs are in
`data/logs/`, one file per process.

If the launcher says the settings file is missing, the setup did not finish step 4: run
`python -m scripts.install` again (it resumes).

## First configuration

1. Open the page, then the **Models** view: enter the address of an OpenAI-compatible server
   (for example `http://127.0.0.1:1234/v1`), detect its models, and pick one for each of the four
   roles. The address, the models and the selections are written to `config/settings.json` → `llm`.
2. Set your name, the character's name, the language you speak and the timezone on the same page
   (`app` section).
3. Leave tools off until you have read [TOOLS.md](TOOLS.md).

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `python3.11-venv` missing | On Debian/Ubuntu: `sudo apt install python3.11-venv`. The setup names the package when it detects this. |
| "no NVIDIA GPU found" | No driver, or no card. Install the driver and re-run, or use `--cpu` deliberately. |
| "the port is taken" | Another program, or an earlier Hearthside, holds one of her ports. Run `./hearthside.sh stop`, or change the port in `config/settings.json`. |
| "the model does not fit in memory" | Close the programs that use the graphics card, or use a smaller model. |
| Only N GB free | She needs about 29 GB. Free space, or `pip cache purge` after a previous install. |
| glibc too old | Torch and soundfile need glibc 2.28 or newer. |
| Voice quiet, brain answers in text | The voice server did not come up. `python scripts/install_voice.py --verify` says what is missing. |
| `--verify` reports a different hash | A file was replaced or the download was corrupted. Re-run the script without `--verify` to download and verify it again. |

For a clean slate: `./hearthside.sh stop`, then delete `envs/` and `vendor/` and run the setup
again. `data/` holds her memory and history — keep it unless you mean to start over.
