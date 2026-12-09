# Third-party notices

Hearthside's own code is not licensed yet (see [LICENSE.TODO](LICENSE.TODO)). It uses the software and models below.
Nothing here is legal advice: verify the linked license before redistributing, and keep the notices when you do.

No Python dependency is vendored in this repository: they are installed by `scripts/install.py` from `requirements.txt`
and `requirements-tts.txt`. Three JavaScript files are vendored in `web/static/js/vendor/`. Models are downloaded into
the Hugging Face cache or `vendor/` at setup time, not committed.

## App environment (`requirements.txt`)

| Package | License | Notes |
| --- | --- | --- |
| Flask | BSD-3-Clause | |
| flask-cors | MIT | |
| flask-socketio | MIT | |
| simple-websocket | MIT | |
| requests | Apache-2.0 | |
| python-dotenv | BSD-3-Clause | |
| numpy | BSD-3-Clause | |
| tzdata | Apache-2.0 | IANA time-zone database |
| mcp | MIT | The tool layer's MCP client |
| httpx | BSD-3-Clause | Hermes bridge |
| starlette | BSD-3-Clause | Used directly by `web/avatar.py` |
| typing-extensions | PSF-2.0 | |
| torch | BSD-3-Clause | The CUDA wheels bundle NVIDIA runtime libraries under NVIDIA's own terms (to verify for your build) |
| torchaudio | BSD-2-Clause | |
| soundfile | BSD-3-Clause | libsndfile is LGPL-2.1 (system library) |
| faster-whisper | MIT | |
| silero-vad | MIT | The repository's `LICENSE` is MIT; PyPI metadata has also shown "CC BY-NC 4.0" — **to verify** for the version you install |
| fastapi | MIT | |
| uvicorn | BSD-3-Clause | |
| websockets | BSD-3-Clause | |
| python-multipart | Apache-2.0 | |
| python-socketio | MIT | |
| aiohttp | Apache-2.0 | |
| sentence-transformers | Apache-2.0 | |
| transformers | Apache-2.0 | |
| huggingface_hub | Apache-2.0 | |
| pypdf | BSD-3-Clause | The document base reads a PDF's text layer with it (pinned `>=4,<7`). License taken from its PyPI metadata (`license_expression`); it was not installed in the integration environment, so the wheel's own `LICENSE` file was not read. |

Python itself is distributed under the PSF License.

## Voice environment (`requirements-tts.txt`)

| Package | License |
| --- | --- |
| torch, torchaudio | BSD-3-Clause / BSD-2-Clause (NVIDIA components under NVIDIA's terms) |
| numpy | BSD-3-Clause |
| scipy | BSD-3-Clause |
| librosa | ISC |
| soundfile | BSD-3-Clause |
| resampy | ISC |
| natsort | MIT |
| tqdm | MPL-2.0 AND MIT |
| loguru | MIT |
| hydra-core | MIT |
| omegaconf | BSD-3-Clause |
| click | BSD-3-Clause |
| transformers | Apache-2.0 |
| tiktoken | MIT |
| vector-quantize-pytorch | MIT |
| einx | MIT |
| einops | MIT |
| zstandard | BSD-3-Clause |
| pydantic | MIT |
| rich | MIT |
| PyYAML | MIT |
| psutil | BSD-3-Clause |
| safetensors | Apache-2.0 |
| lightning | Apache-2.0 |
| loralib | MIT |
| opencc-python-reimplemented | Apache-2.0 |
| cn2an | MIT (to verify) |
| pypinyin | MIT |
| python-socketio | MIT |
| aiohttp | Apache-2.0 |

## Vendored front-end files (`web/static/js/vendor/`)

| File | Project | License | Notes |
| --- | --- | --- | --- |
| `pixi-legacy.min.js` | PixiJS | MIT | |
| `cubism4.min.js` | `pixi-live2d-display` (Cubism 4 build) | MIT | The wrapper; it loads the Cubism Core below. Exact build/provenance **to verify** |
| `live2dcubismcore.min.js` | Live2D Cubism Core | **Proprietary** — Live2D Proprietary Software License Agreement | See below. This is the restrictive one. |

**Live2D Cubism Core** is not open source. The Live2D Proprietary Software License Agreement allows use and
publication of a derivative work for individuals and small businesses under Live2D's revenue threshold, with
conditions, and requires a separate agreement above it and for some distribution models. Read
<https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html> and the Cubism SDK release terms
before you redistribute this file or a build that contains it. A Live2D model you add under `data/model/` is also
subject to Live2D's terms and to the model author's own license.

## Models downloaded by the installers

| Model | Used for | License | Notes |
| --- | --- | --- | --- |
| OpenAI Whisper `large-v3-turbo` / `small` (via faster-whisper) | Speech recognition | MIT | OpenAI states that Whisper's code **and model weights** are MIT |
| `BAAI/bge-m3` | Memory embeddings (cut to 768 dims) | MIT | |
| `fishaudio/fish-speech-1.5` weights | Voice synthesis | **CC-BY-NC-SA-4.0** | **Non-commercial.** Share-alike; attribution required. Commercial use needs a separate license from Fish Audio. |
| Fish Speech code, tag `v1.5.0` (commit `7902e408…`) | The voice server's engine | Apache-2.0 | The v1.5.0 README says the codebase is Apache-2.0 and the weights are CC-BY-NC-SA-4.0 |
| Silero VAD model (inside the `silero-vad` package) | Voice activity detection | MIT | Same "to verify" note as the package |

The Fish Speech ABI changed after v1.5.0 and the project relicensed its later releases; Hearthside pins v1.5.0 and that
commit deliberately, so do not "upgrade" the checkout without checking both the API and the license.

## External programs

| Program | License | Notes |
| --- | --- | --- |
| ffmpeg | LGPL-2.1+ or GPL, depending on the build | The setup downloads **BtbN's `gpl` static build** for Linux x86_64 (it includes GPL-only components). Redistributing a bundle that contains it carries GPL obligations. On other systems, install your own ffmpeg; WAV output needs none. |
| Hermes Agent | Its own license (to verify) | Not bundled. Hearthside only talks to its local API server. |
| Live2D Cubism SDK / Core | Proprietary (see above) | |
| NVIDIA CUDA runtime libraries (inside the torch wheels) | NVIDIA's license terms | Redistribution is restricted; the wheels are installed, not committed |

## What this means for a license

Any license the owner picks for Hearthside's own code cannot relicense the third-party parts. In particular:

- the Fish Speech **weights** are non-commercial, so a build that ships or downloads them cannot be sold or used
  commercially without Fish Audio's permission;
- the **Live2D Cubism Core** file is proprietary and its redistribution is conditional;
- a **GPL ffmpeg** build, if bundled, brings GPL obligations;
- the vendored JavaScript and the Python packages keep their own notices, which must be preserved.

Read [LICENSE.TODO](LICENSE.TODO) before choosing.
