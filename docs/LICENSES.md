# Licenses

## Hearthside's own code

**No license has been chosen for the source in this repository.** There is no `LICENSE` file, and
nothing here grants a license for the code itself. Until the author picks one, the default applies:
the code is under copyright and no rights are granted beyond what the law allows. This document does
not decide that question; it only lists the third-party components and their terms.

## Components with restrictions

### Voice packs and Live2D models — personal use only, not installed or shipped

- **What:** a voice pack (`data/voice/`) or a Live2D model (`data/model/`)
  that you install yourself. The pack shipped with earlier revisions, `MekaHime_Amika`, came from the
  Hugging Face repository `MekaHime/MekaHime_Amika`.
- **License:** that pack is under MekaHime's personal-use license: personal use only, you must be 18
  or older, social media and fan merchandise up to US$1,000 are allowed under the creator's rules.
- **Commercial use: not permitted** as that license is displayed. The full text is the `LICENSE` file
  of that repository.
- **Redistribution:** Hearthside's setup no longer downloads or installs any voice pack or Live2D
  model, and none is shipped in this repository.

### Live2D Cubism Core — proprietary

- **What:** `web/static/js/vendor/live2dcubismcore.min.js`.
- **License:** Live2D Inc.'s proprietary software license agreement, referenced in the file's own
  header. The file identifies itself as "Redistributable Code" under that agreement.
- **Commercial use:** governed by Live2D's agreement and its own terms for the Cubism SDK, not by an
  open-source license. Check those terms before any commercial distribution.

### Cubism 4 renderer bundle — terms not stated in the file

- **What:** `web/static/js/vendor/cubism4.min.js`.
- **License:** the bundled file carries no license header. It is a third-party Cubism 4 renderer for
  pixi.js, and its terms must be confirmed with the package it was built from before redistribution.

### FFmpeg build — GPL build, downloaded not shipped

- **What:** the optional static ffmpeg/ffprobe build fetched by `scripts/install_voice.py`.
- **License:** the release asset the script selects is named as a GPL build (`…-linux64-gpl-…`), so it
  is distributed under the GPL. It is downloaded at install time into `vendor/`, not included here.
  WAV output works without ffmpeg.

## Components with permissive licenses

| Component | Where | License |
| --- | --- | --- |
| Fish Speech, tag v1.5.0 (commit `7902e408…`) | `vendor/tts-engine/fish-speech` (cloned by the setup) | Apache License 2.0 (the `LICENSE` file of the checkout) |
| pixi.js-legacy 6.5.8 | `web/static/js/vendor/pixi-legacy.min.js` | MIT (the file's header) |
| Whisper weights, as CTranslate2 conversions used by faster-whisper | Hugging Face cache, downloaded by the setup | MIT (stated in `scripts/install_voice.py`: the models are conversions of OpenAI's Whisper weights) |
| BAAI/bge-m3 | Hugging Face cache, downloaded by the setup | MIT (the model card) |
| Flask | `requirements.txt` | BSD-3-Clause (Pallets' `LICENSE.rst`) |
| FastAPI | `requirements.txt` | MIT |
| uvicorn | `requirements.txt` | BSD-3-Clause |
| torch, torchaudio | `requirements.txt` | BSD-3-Clause |
| faster-whisper | `requirements.txt` | MIT |
| sentence-transformers | `requirements.txt` | Apache-2.0 |
| transformers | `requirements.txt` | Apache-2.0 |
| numpy | `requirements.txt` | BSD-3-Clause (and 0BSD, MIT, Zlib, CC0-1.0 components) |
| MCP Python SDK | `requirements.txt` | MIT |
| soundfile | `requirements.txt` | BSD-3-Clause (Bastian Bechtold's copyright) |

The remaining wheels in `requirements.txt` and `requirements-tts.txt` each carry their own license;
the installed metadata in `envs/app` and `envs/tts` names it. Review them before you redistribute an
environment.

## Summary for commercial use

| Component | Commercial use |
| --- | --- |
| Her voice pack and Live2D model | **Not permitted** (personal use, 18+) |
| Live2D Cubism Core | **Per Live2D's agreement** only |
| Cubism 4 renderer bundle | **Unknown from the file** — confirm before use |
| FFmpeg GPL build | **GPL obligations apply** if you redistribute it |
| Fish Speech, pixi.js, Whisper, bge-m3, the Python dependencies | Permitted by their permissive licenses |
| Hearthside's own code | **Undecided** — no license file exists yet |
