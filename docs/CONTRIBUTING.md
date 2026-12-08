# Contributing

## Development environment

Work from a checkout, on Linux, with Python 3.11 or 3.12. A working install gives you the runtime
environment and her models:

```bash
python -m scripts.install --check   # what is present
python -m scripts.install           # or the full setup, once
```

Most of the suite runs without models or a GPU: the tests stub the model calls and skip what needs
the speech stack. `envs/app/bin/python` is the interpreter to use for anything that imports torch.

The project is not installed as a package. Everything imports from the checkout root (`hearthside`,
`brain`, `web`, `voice`, `memory`, `tools`, `contract`), so run commands from there.

## The checks

Run all four before opening a pull request.

```bash
python -m pytest                      # the suite
python -m ruff check .                # the linter
python scripts/check_references.py    # every quoted path resolves
python scripts/refactor_debt.py check # the cleanup's guard
```

| Check | What it enforces |
| --- | --- |
| `python -m pytest` | the unit and integration tests; `tests/smoke.py` is also runnable on its own without a model or GPU |
| `python -m ruff check .` | pyflakes only (`F` rules), line length 130, target 3.11; `vendor/`, `envs/` and `web/static/vendor` are excluded (`pyproject.toml`) |
| `python scripts/check_references.py` | every `dir/file.ext` quoted in source, docs or manifests points at something that exists; it exits 1 and lists the dead ones |
| `python scripts/refactor_debt.py check` | no unused or redefined imports, no import cycle at run time, no dead reference, no old project names |

The suite also runs with the standard library runner, which is what `tests/__init__.py` exists for:

```bash
python -m unittest discover -s tests -t .
```

The browser checks are separate and need Node and a browser:

```bash
cd tests/browser
pnpm install
pnpm test
```

`tests/test_refactor_guard.py` runs `scripts/refactor_debt.py check` as a test, so the guard fails
with the rest of the suite.

## Documentation and the reference check

`docs/` and the README are scanned by `scripts/check_references.py` like any other text file. If you
cite a path, cite one that exists; runtime-only paths (`config/settings.json`,
`config/mcp_servers.json`) and installer-built trees (`data/`, `vendor/`) are allowed to be absent.
The debt guard also scans them for old project names, so do not reintroduce a retired name in a new
document.

`REFACTOR_DEBT.md` is generated: `python scripts/refactor_debt.py measure --label after` saves a
snapshot and `python scripts/refactor_debt.py report` rewrites the report from the snapshots plus the
hand-written half in `scripts/refactor_debt/manual.md`. Edit the manual half, not the generated one.

## Style

- One module, one job; the module docstring says what the module is for and who reads it.
- Comments explain why, in the present tense, and do not restate the code.
- No dead code, no compatibility aliases for internal names, no per-file lint suppressions.
- New user-visible strings go through the interface dictionaries in `web/static/i18n/`, not into
  the JavaScript.
- The persona and the prompts are in `brain/persona/`; they are text a person edits, so keep changes
  to them reviewable on their own.

## Commits

One logical change per commit, with an `area: what changed` subject — the convention the history
already follows (`voix: réparer l'installation de Fish Speech`, `mémoire: …`, `nettoyage: …`). The
existing history is in French; English subjects are fine for new work, as long as the prefix names
the area. Explain the reason in the body when it is not obvious from the diff.

There is no CLA and no contributor license agreement. The repository has no license file yet — see
[LICENSES.md](LICENSES.md) — so be aware that the terms for a contribution are not settled either.
