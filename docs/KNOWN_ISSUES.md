# Known issues and limits

Everything below was observed in this repository, not guessed. Nothing here is a promise of a fix.

## Setup

1. **The setup creates `data/voice/` and `data/model/` but installs no voice pack or Live2D model.** Both are yours
   to add (a `README.txt` in each folder says what goes there); the pre-flight rows `her voice` / `Live2D model` stay
   red until you do. See [INSTALL.md](INSTALL.md#6-the-voice-pack-and-the-live2d-model).
2. **No voice pack is shipped.** Without one, the voice server serves nothing usable and she stays silent even though
   the engine is installed.
3. **The Hugging Face download is the slow part** (about 29 GB with the voice half). There is no resume UI and no
   progress on the page, only the terminal output.
4. **`ffmpeg` is only auto-installed on Linux x86_64,** from BtbN's GPL build. Elsewhere you install it yourself; it is
   optional (WAV output needs none).

## Platforms

5. **Linux is the tested path.** The launcher script `hearthside.sh` is bash; there is no `.bat` or `.ps1`, and the
   documented start command on Windows/macOS is `python -m hearthside` from the app environment. Windows has not been
   exercised end to end.
6. **Process and port-owner detection is Linux-only.** `hearthside/platform_compat.py` reads `/proc` to find which
   process holds a port, to build a process tree and to kill it. On macOS and Windows the "held by pid" details and
   `kill_tree` degrade: `hearthside stop` cannot reliably stop children started from another session, and a port row
   says "in use" without naming the owner. Two copies of Hearthside can therefore collide on Windows/macOS in ways the
   Linux launcher prevents.
7. **`venv_python` is `bin/python`.** A Python installation laid out with `Scripts\python.exe` is only read when
   `bin/python` also exists.

## Tests and quality

8. **`pytest`, `pytest-subtests` and `ruff` are not in `requirements.txt`.** They live in `requirements-dev.txt`, with
   the dependencies the offline suite imports; a fresh machine can run the gate only after installing that file.
9. **The six checks run in CI, but not on the installers' behalf.** `.github/workflows/ci.yml` runs them on Linux with
   Python 3.11 and 3.12 for every push; locally they are still started by hand.
10. **The browser tests are excluded from the default gate** and need Node.js 24 + pnpm + Playwright + Chromium. They
    are not run by the installers.

## Behaviour worth knowing

11. **Agent approvals are granted automatically.** When an enabled agent (Hermes) asks for approval, `tools/jobs.py`'s
    `_auto_approve` answers yes immediately: no button, no confirmation, and a spoken refusal cannot stop it. This is
    the highest-risk behaviour in the project; see [SECURITY.md](SECURITY.md).
12. **The tool layer has no per-tool policy.** Enabling a server exposes every tool it lists, and the only gate is the
    clerk's quote check on your own words.
13. **The local API has no authentication.** Everything relies on loopback binding plus an origin/header guard for
    browser writes. Requests without an `Origin` are allowed by design. If you expose the page beyond localhost (for
    example through Tailscale), you are also exposing full control.
14. **The builder's chat hook is exposed but nothing calls it.** `ctx.mcp_builder_draft` is set by
    `register_builder`, but the turn loop does not use it: a tool server can only be created from Settings → My tools
    today. A drafted server is useless until a human reads the code and approves it anyway.
15. **Two interface tabs cannot share a conversation.** A second tab gets "Hearthside is open in another tab", and
    service controls are refused while a turn or a memory write runs ("Wait for … to finish … or press Unlock").
16. **Voice and avatar need local assets.** Empty `data/voice/` or `data/model/` produce a silent voice and an empty
    stage with a placeholder, not an error.
17. **The memory block is rendered in English for every language.** `memory_language` is fixed to `en` (the flat
    label sets), while the reply language follows `app.user_language` and the documents may be in any language.
18. **Document OCR covers PDFs only.** A page with no text layer is read with poppler + tesseract when both are
    installed, but an image (`.jpg`, `.png`) is not an accepted format: save it as a PDF first.
19. **The reminder panel, the documents panel and My tools were not inspected in a browser here.** No Chrome was
    available; their ids, i18n keys and route guards are covered by the suite, but layout, mobile width and the four
    language switches need a human look.

## Licensing

20. **No license has been chosen.** The repository ships no `LICENSE` file at all.
21. **The voice weights are non-commercial.** Fish Speech 1.5 weights are CC-BY-NC-SA-4.0, so a build that uses them
    cannot be used or sold commercially without Fish Audio's permission.
22. **Live2D Cubism Core is proprietary.** `web/static/js/vendor/live2dcubismcore.min.js` is under Live2D's own
    agreement, whose redistribution conditions must be checked.
23. **`silero-vad`'s license is ambiguous in practice.** Its repository says MIT; some package metadata has shown
    CC BY-NC 4.0. Verify the version you install.

## Unverified

24. **The Fish Speech ABI is pinned to tag `v1.5.0`** (commit `7902e408…`) and its weights to revision `275a984d…`.
    Upgrading the engine is untested and would change the license.
25. **Provider-specific model quirks** (EU endpoints, models that reject `chat_template_kwargs`, servers that answer
    without usage data) are handled defensively but not tested against every provider.
26. **CPU-only operation is supported but slow** and has not been benchmarked here; the documented CPU defaults come
    from the code, not from a measured run.
27. **bge-m3 latency on the CPU is unmeasured.** The retrieval numbers in [RAG.md](RAG.md) come from a deterministic
    fake embedder; the real 768-dimension model was not available in the integration environment.
28. **The `builder servers` pre-flight row is deliberately shallow.** It counts the written servers, checks that an
    enabled one still has its `servers/<name>/server.py`, and repeats the last start failure the brain recorded; a draft
    is not checked, and a server's tool list is only validated when it is approved.
29. **A generated server is not sandboxed.** See [MCP_BUILDER.md](MCP_BUILDER.md) and [SECURITY.md](SECURITY.md):
    approving code is running code, with your own permissions.
30. **Several behaviour verdicts are the substitute model's, not the code's.** The QA run measured chat with models
    other than the configured (silent) one; the repetition and self-reference it saw there, and the reply language on
    short or ambiguous messages, are model weaknesses the code can only lower, not remove. `reply_language: follow`
    still falls back to `user_language` when a message carries no usable signal.
31. **Voice, speech recognition and barge-in were not exercised by ear.** The integration environment has no
    microphone; the parsers and the events are covered by the suite, but latency, echo, interruption and the
    ducking of her voice need a human run with the real engine.
32. **Hermes and the real Telegram Bot API were never reached end to end here.** The Telegram channel is tested
    against a local fake (`tests/_telegram_fake.py`), and Hermes only through its pre-flight rows and the tool
    layer's offline tests.
33. **The `alert()` the QA run saw at load in headless Chromium is not in any shipped file.** `grep alert(` finds
    nothing in `web/static/js/` (including the three vendored bundles `live2dcubismcore.min.js`, `pixi-legacy.min.js`
    and `cubism4.min.js`), and loading the page in headless Chromium with a static server and stubbed APIs opened no
    dialog. It most likely comes from a Cubism bundle installed outside the repository (a Live2D download, or a
    browser extension); nothing here silences `window.alert`, because hiding a runtime's own error report would be
    worse than the dialog. Re-check with the exact bundles of that run before touching the vendor files.
