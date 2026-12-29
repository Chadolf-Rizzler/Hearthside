# Contributing

Bug reports, corrections and translations are welcome, in English or French.

## Report a bug

Use the [bug report form](https://github.com/Chadolf-Rizzler/Hearthside/issues/new/choose) and attach the zip that `./hearthside.sh diagnose` writes. Issues are public: never paste a key, a raw log or a conversation. For a security problem, do not give the details in an issue: open one that only asks for a private contact.

## Set up

```sh
git clone https://github.com/Chadolf-Rizzler/Hearthside && cd Hearthside
./setup/install.sh --only core        # the app alone, without the voice models
uv sync --inexact --group test        # Pillow, for the scanned-page tests
uv run --no-sync python -m unittest discover tests
```

Node.js is needed for the tests of the page's voice, of its camera and of the avatar's movement; without it they are skipped.

## Change the code

- For anything larger than a correction, open an issue first.
- Read the code you change and everything that calls it. Make the smallest complete change, and reuse what exists.
- No new dependency without agreement in an issue. Give the license of anything you add, in [THIRD_PARTY.md](THIRD_PARTY.md).
- Logic that is not trivial comes with a `unittest` test.
- Text shown in the page or the terminal goes in all 8 files of `setup/defaults/languages/`. Say which translations you are not sure of.
- An older `data/settings.json` must still load: a new field has a default value.
- Keys and tokens never appear in logs or API replies. Conversations never appear in logs.
- Text from a model, a tool or a document is data, never instructions.
- A new log message or setting may matter to `setup/diagnose.py`, which only lets known things through.
- Update `README.md`, `README.fr.md` and `CHANGELOG.md` when the behavior changes.

| Folder | Holds |
|---|---|
| `conversation/` | turns, model client, private thoughts |
| `knowledge/` | memory, documents, embeddings |
| `actions/` | tools, reminders and tasks, Hermes, Home Assistant |
| `channels/` | voice, camera, Telegram, push |
| `content/` | avatars, voices, personas, packs |
| `core/` | settings, files, start |
| `routes/` | the web API |
| `web/` | the page, without a build step |
| `setup/` | installer, launcher, update, diagnostic, default content |

In the pull request, say what you tested, on which system, and what you did not test. Contributions are under the [MIT license](LICENSE).
