# Known issues and limits

Everything below was observed in this repository, not guessed. Nothing here is a promise of a fix.

## Setup

1. **The setup creates `data/voice/` and `data/model/` but installs no voice pack or Live2D model.** Both are yours
   to add (a `README.txt` in each folder says what goes there); the pre-flight rows `her voice` / `Live2D model` stay
   red until you do. See [INSTALL.md](INSTALL.md#7-the-voice-pack-and-the-live2d-model).
2. **No voice pack is shipped.** Without one, the voice server serves nothing usable and she stays silent even though
   the engine is installed.
3. **The Hugging Face download is the slow part** (about 29 GB with the voice half). There is no resume UI and no
   progress on the page, only the terminal output.
4. **`ffmpeg` is only auto-installed on Linux x86_64,** from BtbN's GPL build. Elsewhere you install it yourself; it is
   optional (WAV output needs none).

## Platforms

5. **Linux is the tested path.** `hearthside.sh`, `hearthside.ps1` and `hearthside.bat` all ship, but only the Linux
   launcher and process handling were exercised end to end here. Windows has not been run on a real machine, and
   macOS has neither a shell launcher nor a run.
6. **Process and port-owner detection is cross-platform in code, Linux-verified in practice.**
   `hearthside/platform_compat.py` uses `psutil` (installed with the app environment) on Linux, macOS and Windows, and
   falls back to the `/proc` readers on Linux when it is absent. The macOS and Windows branches (`psutil` process
   iteration, socket owners, and the child-walking `kill_tree`) are covered by fakes in the suite, not by a run on
   those systems.
7. **`pytest`, `pytest-subtests` and `ruff` are not in `requirements.txt`.** They live in `requirements-dev.txt`, with
   the dependencies the offline suite imports; a fresh machine can run the gate only after installing that file.

## Tests and quality

8. **The six checks run in CI, but not on the installers' behalf.** `.github/workflows/ci.yml` runs them on Linux with
   Python 3.11, 3.12, 3.13 and 3.14 for every push; locally they are still started by hand. Her voice server remains
   on 3.11/3.12, which CI does not exercise (there is no GPU or model there).
9. **The browser tests are excluded from the default gate** and need Node.js 24 + pnpm + Playwright + Chromium. They
   are not run by the installers.

## Behaviour worth knowing

10. **Agent approvals are granted automatically.** When an enabled agent (Hermes) asks for approval, `tools/jobs.py`'s
    `_auto_approve` answers yes immediately: no button, no confirmation, and a spoken refusal cannot stop it. This is
    the highest-risk behaviour in the project; see [SECURITY.md](SECURITY.md).
11. **The tool layer has no per-tool policy.** Enabling a server exposes every tool it lists, and the only gate is the
    clerk's quote check on your own words.
12. **The local API has no authentication.** Everything relies on loopback binding plus an origin/header guard for
    browser writes. Requests without an `Origin` are allowed by design. If you expose the page beyond localhost (for
    example through Tailscale), you are also exposing full control.
13. **A tool server asked for in chat is installed without review.** `builder__create` (tools/builder/provider.py)
    writes, checks, approves, registers and switches the server on in one gesture; its only gate is the clerk's quote
    check on your own words plus the start-up check. That is the requested behaviour, but it means a model-written
    program runs with your permissions without a human reading it first. Create drafts from Settings → My tools if you
    want the review step.
14. **One dialog at a time.** A second tab no longer gets a refusal: it takes the dialog over and the older tab is
    disconnected (`evicted`, shown as "Hearthside opened in another tab"). The older tab stops its microphone and
    playback and does not reconnect, so the two cannot ping-pong; a reload of the same tab replaces its own socket
    silently. Two tabs still cannot talk side by side, and a turn the evicted tab had started ends with its socket.
15. **Voice and avatar need local assets.** Empty `data/voice/` or `data/model/` produce a silent voice and an empty
    stage with a placeholder, not an error.
16. **The memory block is rendered in English for every language.** `memory_language` is fixed to `en` (the flat
    label sets), while the reply language follows the person's message and the documents may be in any language.
17. **Document OCR covers PDFs only.** A page with no text layer is read with poppler + tesseract when both are
    installed, but an image (`.jpg`, `.png`) is not an accepted format: save it as a PDF first.
18. **The reminder panel, the documents panel and My tools were not inspected in a browser here.** No Chrome was
    available; their ids, i18n keys and route guards are covered by the suite, but layout, mobile width and the four
    language switches need a human look.

## Licensing

19. **No license has been chosen.** The repository ships no `LICENSE` file at all.
20. **The voice weights are non-commercial.** Fish Speech 1.5 weights are CC-BY-NC-SA-4.0, so a build that uses them
    cannot be used or sold commercially without Fish Audio's permission.
21. **Live2D Cubism Core is proprietary.** `web/static/js/vendor/live2dcubismcore.min.js` is under Live2D's own
    agreement, whose redistribution conditions must be checked.
22. **`silero-vad`'s license is ambiguous in practice.** Its repository says MIT; some package metadata has shown
    CC BY-NC 4.0. Verify the version you install.

## Unverified

23. **The Fish Speech ABI is pinned to tag `v1.5.0`** (commit `7902e408…`) and its weights to revision `275a984d…`.
    Upgrading the engine is untested and would change the license. That pin is also what keeps the voice environment
    on Python 3.11/3.12: `numpy 1.26.4` publishes wheels only up to cp312 (checked against PyPI on 9 December 2026).
24. **Provider-specific model quirks** (EU endpoints, models that reject `chat_template_kwargs`, servers that answer
    without usage data) are handled defensively but not tested against every provider.
25. **CPU-only operation is supported but slow** and has not been benchmarked here; the documented CPU defaults come
    from the code, not from a measured run.
26. **bge-m3 latency on the CPU is unmeasured.** The retrieval numbers in [RAG.md](RAG.md) come from a deterministic
    fake embedder; the real 768-dimension model was not available in the integration environment.
27. **The `builder servers` pre-flight row is deliberately shallow.** It counts the written servers, checks that an
    enabled one still has its `servers/<name>/server.py`, and repeats the last start failure the brain recorded; a draft
    is not checked, and a server's tool list is only validated when it is approved.
28. **A generated server is not sandboxed.** See [MCP_BUILDER.md](MCP_BUILDER.md) and [SECURITY.md](SECURITY.md):
    approving code is running code, with your own permissions.
29. **Several behaviour verdicts are the substitute model's, not the code's.** The QA run measured chat with models
    other than the configured (silent) one; the repetition and self-reference it saw there are model weaknesses the
    code can only lower, not remove. The reply language *is* the code's: it follows the language of the current
    message (an explicit request wins, a very short or emoji-only message falls back to `app.user_language`), and the
    suite pins that; how a particular model then obeys the `[Language]` line is still its own discipline.
30. **Voice, speech recognition and barge-in were not exercised by ear.** The integration environment has no
    microphone; the parsers and the events are covered by the suite, but latency, echo, interruption and the
    ducking of her voice need a human run with the real engine.
31. **Hermes and the real Telegram userbot were never reached end to end here.** The Telegram channel is tested
    against a fake Telethon client (`tests/_telegram_fake.py`), and Hermes only through its pre-flight rows and the tool
    layer's offline tests.
32. **The `alert()` the QA run saw at load in headless Chromium is not in any shipped file.** `grep alert(` finds
    nothing in `web/static/js/` (including the three vendored bundles `live2dcubismcore.min.js`, `pixi-legacy.min.js`
    and `cubism4.min.js`), and loading the page in headless Chromium with a static server and stubbed APIs opened no
    dialog. It most likely comes from a Cubism bundle installed outside the repository (a Live2D download, or a
    browser extension); nothing here silences `window.alert`, because hiding a runtime's own error report would be
    worse than the dialog. Re-check with the exact bundles of that run before touching the vendor files.
33. **Python 3.13 and 3.14 run her app suite, and the installer no longer refuses them**, but a full install and a
    real run on 3.13/3.14 were not performed here: `torch`/`torchaudio 2.10.0` do publish cp314 wheels, while her
    voice half is deliberately skipped on those versions. The app's CI matrix now includes both, so the suite is the
    evidence, not a live stack.
34. **The Windows launchers and the Windows/macOS process paths are untested on real machines.** They are written
    against `psutil` and Windows' own rules (`Scripts\python.exe`, `creationflags`, `taskkill`), and the suite drives
    them with fakes; nobody has started Hearthside on Windows or macOS here.
