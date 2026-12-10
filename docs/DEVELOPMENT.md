# Development

Hearthside runs from its folder; there is no package to build and no published artifact. `pyproject.toml` only
configures ruff (line length 130, target Python 3.11, pyflakes rules `F`, excluding `vendor/`, `envs/` and
`web/static/vendor`).

## Layout

| Path | What lives there |
| --- | --- |
| `hearthside/` | Launcher, `settings.json`/`mcp_servers.json`/`messengers.json` IO, pre-flight, process and port tools, console |
| `brain/` | Flask + Socket.IO app, handlers, the turn pipeline, the four model roles, reflection, persona routes, prompts, live state |
| `contract/` | Markers, emotion and sound-effect vocabulary, parsers, prompt-template contract and its self-check |
| `memory/` | Evidence memory (jobs, snapshot, vectors, recall) and the bge-m3 embedding server |
| `tools/` | MCP client, the post-speech clerk, job polling, relay turns, `/api/tools*` routes, `builtin.py` (the brain's own tools) |
| `scheduler/` | Reminders: config, store, recurrence, delivery routing, the reminder tools, `/api/scheduler*` routes, its pre-flight row |
| `rag/` | Document base: config, extraction + OCR, store and vectors, retrieval, the indexer service |
| `tools/builder/` | "My tools": names, manifest and hashes, prompt, validation, the actions |
| `servers/hermes/` | MCP stdio bridge exposing Hermes as `ask`/`status`/`answer`/`stop`/`health` |
| `messengers/` | Telegram channel, the service and its status server |
| `voice/` | Gateway-side speech pipeline (VAD, ASR, sentence splitting, TTS client) and `voice/voice_server/` (Fish Speech) |
| `web/` | FastAPI gateway, page routes, avatar endpoints, status proxies, origin guard |
| `web/static/` | The page, its JS modules (`js/use/`), CSS, the i18n dictionaries, the vendored Live2D/pixi runtimes |
| `brain/persona_default/` | `deep.txt`, `surface.txt`, `thinking.txt` and `shared/*.txt` fragments: the default persona, copied by the setup into `brain/persona/` (the personal copy, git-ignored) |
| `scripts/` | `install.py` (app) and `install_voice.py` (voice server) |
| `tests/` | pytest suite, `check_i18n.py`, `smoke.py`, `browser/` (Playwright, Node) |
| `config/` | The example files; the real JSON files are git-ignored |
| `data/`, `envs/`, `vendor/`, `downloads/` | Runtime only, git-ignored |

## Running the checks

From a shell where the development tools are installed (`python -m pip install -r requirements-dev.txt`; they are not
in `requirements.txt`):

```bash
python -m pytest tests -q --ignore=tests/browser
ruff check .
python tests/check_i18n.py
python -m contract --check-templates brain/persona_default
python tests/smoke.py
python scripts/check_repo_hygiene.py
```

All six are green on this branch, and `.github/workflows/ci.yml` runs them on Linux with Python 3.11, 3.12, 3.13 and
3.14 for every
push and pull request. They need no GPU, no model, no network and no `config/settings.json`; the suite mocks model
calls and uses temp folders. `requirements-dev.txt` lists the few runtime packages the suite imports (Flask, FastAPI,
requests, …) and no torch: her speech and embedding stacks are never loaded.

`scripts/check_repo_hygiene.py` reads the files git tracks and fails on anything that must not be committed: a real
`config/*.json`, a `data/` or `qa/` artifact or a log, a secret-shaped string (bot token, API key, private key), an
absolute home path or a personal address, and a Markdown relative link to a file that is not in the repository. It is
what `tests/test_repo_hygiene.py` and `tests/test_docs_links.py` keep honest.

### Exit codes

Her launcher's commands are meant to be scriptable (the CI and the QA pipeline read both the output and the code):

| Command | 0 | 1 | 3 |
| --- | --- | --- | --- |
| `./hearthside.sh` / `start` | she is running until Ctrl+C, or stopped cleanly | a failure (settings unreadable, a port of hers refused, …); the log's path is printed | — |
| `./hearthside.sh check` | **ready**: no `!!` row (warnings alone are fine) | at least one `!!` row: a real problem that stops her | — |
| `./hearthside.sh stop` | stopped what this folder started | — | nothing was running from this folder |

A `!!` row is a real problem (missing interpreter or files, a model server that does not answer, no voice pack, another
program on a **core** port). A port of an optional service (`tts`, the embedder, Text her) held by a foreign process
is a `--` warning naming the pid: that program can be another one on purpose, and her own services are recognized as
hers (pidfile and command line, so `check` never reports her running voice server as a stranger). Piping `check` into
`head`/`tail` hides its exit code: use `${PIPESTATUS[0]}` or drop the pipe in a pipeline that must fail the build.

`tests/smoke.py` now terminates: every `__main__` module is imported with the `main()` it calls at import time
stubbed for the duration of the import, so an entry point's own imports are checked and no port is opened. It exits
0 only when every check (imports, templates, parsers, prompt, language) passes.

Additional tools:

- `python -m contract --vocab` prints the emotion vocabulary; `python -m contract` prints the contract version, the
  number of emotions and the sound-effect names.
- `tests/test_docs_links.py` checks every relative link of every Markdown file (and that the three documents deleted in
  the QA run stay unlinked); `tests/test_repo_hygiene.py` checks the hygiene script itself.
- Test files for the newer layers: `tests/test_scheduler.py`, `tests/test_knowledge.py`, `tests/test_servers_builder.py`,
  `tests/test_gateway_builder.py` (the gateway proxies, lifted by AST so torch is not imported).
- `tests/browser/` holds the Playwright checks for the page. They need Node.js 24 and pnpm:
  `pnpm --dir tests/browser install --frozen-lockfile`, then `pnpm --dir tests/browser exec playwright install chromium`,
  then `pnpm --dir tests/browser test`. They start no server; APIs and sockets are fixtures.

## Adding a document format or a built-in tool

- **A document format** is one extractor in `rag/extract.py` plus its extension in the accepted list; the
  chunking, collections and the index do not change. Add a test to `tests/test_knowledge.py`.
- **A built-in tool** is a provider object (`name`, `tool_defs()`, `call(tool, arguments)`, optionally
  `describe(third)`) registered with `tools.builtin.register()` from its feature's registration hook. The clerk picks it
  up automatically, with or without an MCP server enabled. `scheduler/provider.py` is the reference.

## Changing shared behaviour

Some files are imported by most of the process and change rarely:

`brain/server.py`, `brain/turn.py`, `hearthside/preflight.py`, `hearthside/launcher.py`, `hearthside/config.py`,
`config/settings.example.json`, `web/static/index.html`, `web/static/i18n/*.json`, `.gitignore`.

Prefer a new module plus one small registration hook. Two patterns already in the code:

- **A new feature layer** (like `tools/` + `brain/runtime.py`'s `_install_layers`): the module exposes
  `register_<feature>(ctx)`; `brain/runtime.py` calls it inside a `try/except` so a failure never stops the brain.
- **A new service** (like `messengers/`): a config module with mtime-gated last-good loading, a service with a
  `127.0.0.1` status endpoint, a pre-flight row in `hearthside/service.py`/`hearthside/preflight.py`, a setup-page
  section, and `docs/<FEATURE>.md`.

Cross-platform code goes through `hearthside/platform_compat.py` and `hearthside/paths.py`: no hard-coded separators,
no `os.name` branches outside those helpers, and no import of a third-party package at module import time when the
feature is optional.

## Adding an interface language

The dictionaries are the registry: there is no list of languages in the code.

1. Copy `web/static/i18n/en.json` to `web/static/i18n/<code>.json` (a short code such as `de`).
2. Set its `_meta` block: `{"name": "German", "native": "Deutsch", "speech": true}`. `name` is the English name used in
   prompts and recognition, `native` is what the menus show, and `speech` decides whether the language appears as a
   language she may speak (set it `false` for an interface-only translation).
3. Translate every key. Keys must match `en.json` exactly, including `{variables}`; `check_i18n.py` refuses missing
   keys, extra keys and changed variables, and also refuses English left in `index.html` outside a `data-i18n`
   element.
4. `python tests/check_i18n.py`, then restart the stack: `LANGUAGES` is read from the folder at import.

The same `_meta` block feeds the page's `/api/languages`, the settings' language menus and the recogniser's language,
so no other file needs editing.

## Adding or editing a persona

`brain/persona_default/deep.txt`, `surface.txt` and `thinking.txt` are the prompt templates that ship, with their
fragments in `brain/persona_default/shared/`. `python -m scripts.install` copies them into `brain/persona/` and never
overwrites a file that is already there: `brain/persona/` is the personal copy, git-ignored, and it is what the brain
reads (the page's persona editor writes there too). To change what a fresh install gets, edit
`brain/persona_default/`. The Settings page's **Her persona → Restore the default persona** button copies the shipped
files back over `brain/persona/`, hot-reloads the prompts and re-runs the contract check.

They use `{placeholders}` from the
contract: `{current_time}`, `{conversation_history}`, `{memories_block}`, `{pending_mind}`, `{blurt_block}`,
`{say_marker}`, `{deep_instruction}`, `{language_line}` for the deep; `{detected_lang}` for the surface;
`{thinking_history}` and `{deep_request}` for the reflection; and `{user_name}`, `{persona_name}`, `{city}` anywhere.
They must also contain the five emotion vocabulary lines (`polite: …`, `casual: …`, …), the nine sound-effect names and
the deep format example.

Shared fragments live in `brain/persona_default/shared/*.txt` and are injected with `{shared_<name>}` (preserving the
placeholder line's indentation). After editing:

```bash
python -m contract --check-templates brain/persona_default
```

The brain also runs this check at boot and reports the result in `/api/status` (`template_check`); it never refuses
to start, so a broken template shows up as a warning on the page.

The identity fields (names, city, time zone, language) are not in the templates: they come from `settings.json → app`
and are hot-applied on save. Changing `persona_name` updates prompts immediately; memory rendering picks it up after a
restart.

## Adding a tool server

1. Add an entry under `mcpServers` in `config/mcp_servers.json` (copy the shape from
   `config/mcp_servers.example.json`): `command` + `args` for stdio (`command: "python"` means the app interpreter),
   or `url` (+ `headers`) for a remote server.
2. Set `"enabled": true`. Nothing else is needed: every tool it exposes becomes callable, appears in her `[Your tools]`
   block and in the clerk's prompt, and its results are relayed to her after the next turn.
3. If it is an agent with its own process, add `autostart` (`{command, args, cwd, env}`) and optionally `kind: "agent"`
   so the launcher brings it up and the page's health logic probes it. Only the name `hermes` is treated as an agent
   today.
4. Test it from the page's Tools area (test connection, start, job list) or `hearthside check`; then read
   `brain.log` for `[tools]` lines.

Use `tests/test_messengers.py`, `tests/test_tools_clerk.py` and `tests/_agent_fakes.py` as models for tests that need
no network: they fake the transport and assert on the calls.

**Remember the security model:** a tool server is not sandboxed, and agent approvals are granted automatically. See
[SECURITY.md](SECURITY.md).

## Adding a chat channel

The interface is `messengers/base.py`'s `Channel`: `start(stop)`, `stop()`, `status()`, `send_text(chat_id, text)` and
`notify_proactive(text)`. A Discord adapter would need:

1. `messengers/<channel>.py` implementing `Channel` (its own poll loop or gateway client, its own error redaction).
2. A block in `config/messengers.json`'s defaults and validation (`messengers/config.py`), plus a `channel_enabled`
   rule and a status port if it needs one.
3. A switch in `messengers/service.py`'s channel selection and its `light()` row.
4. Pre-flight rows in `hearthside/service.py` (`messenger_checks`) so `hearthside check` says what is missing.
5. A section on the settings page and its i18n keys in every dictionary.
6. The same brain link: a channel emits `message` with `channel` and `voice: false` and reads the turn's events
   (`messengers/brain.py` shows the contract).

## Conventions

- One environment variable prefix: `HEARTHSIDE_`. Secrets never in code, tests, docs or logs; the `*.example.json`
  files use placeholders.
- Settings are read through `hearthside/config.py`; hot reload compares the file's mtime and keeps the last good
  document on a parse error.
- Every write route goes through the origin guard and the `X-Hearthside-Action` header check.
- New UI strings go into every dictionary, and `check_i18n.py` must stay green.
- Tests must not touch the network, a GPU, `config/settings.json` or `data/`.
- Commit small and logical. Do not commit `config/*.json`, `data/`, `envs/`, `vendor/` or `downloads/`.
