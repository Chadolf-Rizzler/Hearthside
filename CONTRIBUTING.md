# Contributing

Thanks for wanting to help. Hearthside is a self-hosted personal project; contributions are welcome as small, focused
changes that keep it runnable on one machine.

## Before you start

- Read [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for the layout, the conventions and the extension recipes.
- Read [docs/SECURITY.md](docs/SECURITY.md) before touching the tool layer, the messenger service or anything that
  starts a process.
- There is **no license yet** ([LICENSE.TODO](LICENSE.TODO)). Do not contribute code you cannot license under whatever
  the owner eventually chooses, and do not copy code from another project.

## Setup for development

```bash
python -m scripts.install          # builds envs/app and envs/tts, downloads the models
python -m scripts.install --cpu    # if you have no NVIDIA GPU
```

You do not need a GPU, a model server, a voice pack or a Live2D model to run the test suite. You do need `pytest` and
`ruff` in your shell (they are development tools, not in `requirements.txt`).

## The checks

```bash
python -m pytest tests -q --ignore=tests/browser
ruff check .
python tests/check_i18n.py
python -m contract --check-templates brain/persona
```

All four must pass. Run them before you open a change; a change that makes one fail is not ready. If you repair a
failure, run the affected check again.

Browser checks (`tests/browser/`) need Node.js 24 and pnpm and are not part of the default gate; see
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#running-the-checks).

## Rules that are not negotiable

1. **No secrets, ever.** Not in code, tests, docs, logs, screenshots or commit messages. `config/settings.json`,
   `config/mcp_servers.json` and `config/messengers.json` hold real keys: use the `*.example.json` files. Never open or
   quote a real config file in a change.
2. **No network or GPU in tests.** Mock the transport (see `tests/_llm_stub.py`, `tests/_telegram_fake.py`,
   `tests/_agent_fakes.py`).
3. **Every UI string goes in every dictionary** (`web/static/i18n/*.json`), with the same `{variables}`;
   `python tests/check_i18n.py` decides.
4. **Cross-platform.** Use `hearthside/platform_compat.py` and `hearthside/paths.py`; no hard-coded separators.
5. **Small hooks, not big edits.** Put new logic in a new module and register it with the smallest possible hook.
   `brain/server.py`, `brain/turn.py`, `hearthside/preflight.py`, `hearthside/launcher.py`, `hearthside/config.py`,
   `config/settings.example.json`, `web/static/index.html`, `web/static/i18n/*.json` and `.gitignore` are shared; keep
   edits there minimal and explain them.
6. **No new heavy dependency** without a reason in `requirements.txt` next to it.
7. **Document what you add.** A new feature gets a `docs/<FEATURE>.md` and a line in `docs/index.md`. If you find a bug
   you cannot fix, add it to `docs/KNOWN_ISSUES.md` instead of guessing.

## Commits

- Commit in small, logical steps with a message that says *why*, not only *what*.
- Do not commit `config/*.json` (except the examples), `data/`, `envs/`, `vendor/`, `downloads/`, logs or caches.
- Do not mix formatting-only changes with behaviour changes.

## Reporting a bug

Include: the exact message, the file and line if you have them, what you ran, the platform and Python version, and the
relevant last lines of `data/logs/<component>.log`. Remove keys, tokens, personal names and paths before pasting
anything. If the `hearthside check` output is relevant, paste it as-is (it contains no secret).
