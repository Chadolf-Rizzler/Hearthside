# Third-party licenses

What Hearthside includes in this repository, and what its installer or the app downloads to your computer. Hearthside's own code is under the [MIT license](LICENSE), which covers none of this. Checked on 2026-12-23 from the files' headers, the packages' metadata and the pages of the projects and models. This is an inventory, not legal advice.

## Needs your attention

| What | Included or downloaded | License | What it means |
|---|---|---|---|
| **fish-speech 1.5 weights** | downloaded (default speech server) | CC BY-NC-SA 4.0 | **Non-commercial use only.** |
| **Live2D Cubism Core** (`web/vendor/live2d/live2dcubismcore-25ae938.min.js`) | **included** | Live2D Proprietary Software License | **Proprietary.** Its header calls it "Redistributable Code": section 5 of the agreement allows redistributing it unmodified, inside a work made with it, whose users must be bound by equivalent terms. Whether a public source repository meets this is **uncertain**: Live2D does not publish it on GitHub itself. |
| **Live2D Cubism Web Framework** (inside `pixi-live2d-display`) | **included** | Live2D Open Software License | Not an open source license in the usual sense. Businesses with 10 million JPY or more of yearly revenue need a release license from Live2D. |
| **NVIDIA CUDA libraries** (cuBLAS, cuDNN, and others) | downloaded with torch on an NVIDIA card, or by hand for speech recognition | NVIDIA proprietary | Free to use under NVIDIA's terms. Not redistributed here. |
| **`onnx-community/bge-reranker-v2-m3-ONNX`** | downloaded (component `embeddings`) | none stated | **Uncertain.** The original model, `BAAI/bge-reranker-v2-m3`, is Apache-2.0. |
| **G2PWModel** (Chinese pronunciation) | downloaded by GPT-SoVITS itself from ModelScope | not stated for the model; its original project, `GitYCC/g2pW`, is Apache-2.0 | **Uncertain.** |
| **`kaldiio`** (NTT) | downloaded with fish-speech, and with GPT-SoVITS, through `funasr` | NTT "Software License Agreement for Evaluation" | **Proprietary, evaluation only**: internal testing and evaluation, no redistribution. fish-speech loads `funasr`, which loads it, when it starts. |
| **`pytorch-wpe`** (NTT) | the same way | the same kind of evaluation license | **Proprietary, evaluation only.** |
| **PyAV wheels** (`av`) | downloaded with the `voice` component | BSD-3-Clause, but with FFmpeg, x264 and x265 inside | x264 and x265 are GPL. No effect on using it; matters if you redistribute an installed copy. |

## Included in this repository

The license texts are in [`web/vendor/LICENSES.txt`](web/vendor/LICENSES.txt).

| What | Version | License |
|---|---|---|
| PixiJS | 6.5.10 | MIT |
| pixi-live2d-display | 0.4.0 | MIT, with the Cubism Web Framework inside (above) |
| Live2D Cubism Core | 25ae938 | proprietary (above) |
| three.js, with GLTFLoader and BufferGeometryUtils | 0.180.0 | MIT |
| three-vrm | 3.6.1 | MIT |
| ONNX Runtime Web | 1.31.1 | MIT |
| Silero VAD (model) | 6.3 | MIT |
| Fonts: Baloo 2, Cormorant Garamond, Fraunces, Inter, JetBrains Mono, Plus Jakarta Sans, Rajdhani, Space Grotesk | Latin subsets | SIL OFL 1.1 |
| Default avatar, Vita (`setup/defaults/avatars/default/vita.vrm`): a VRoid Studio sample model by pixiv, from [vrm-samples](https://github.com/madjin/vrm-samples/tree/master/vroid/beta), its textures made smaller | beta sample | CC0 1.0, stated in the file |
| Vita's four gestures (`setup/defaults/avatars/default/animations/*.vrma`): "clapping", "idle-listening", "confused" and "shiver" from [Mesh2Motion](https://github.com/Mesh2Motion/mesh2motion-app/tree/342da14956893dab0d2a4687588c2ce09f423e01/static/assets/human/animations), converted to `.vrma`, upper body only | commit `342da14` | CC0 1.0 for all its animations, stated in its README and [`LICENSE-CC0.MD`](https://github.com/Mesh2Motion/mesh2motion-app/blob/342da14956893dab0d2a4687588c2ce09f423e01/LICENSE-CC0.MD) |
| Default voice, Vita's (`setup/defaults/voices/default/caro.wav`): Caro Davy reading for LibriVox, from [Voice-Zero](https://github.com/OwenTyme/voice-zero) through [Kyutai's TTS voices](https://huggingface.co/kyutai/tts-voices), its volume evened out | | CC0 1.0 |

No language model is included. The avatars and voices you import have their own licenses.

## Models downloaded

| What | When | License |
|---|---|---|
| `Systran/faster-whisper-small`, `-medium` | installer, `voice` | MIT |
| `dropbox-dash/faster-whisper-large-v3-turbo` | installer, `voice` | MIT |
| `fishaudio/fish-speech-1.5` | installer, `tts` | **CC BY-NC-SA 4.0** |
| `lj1995/GPT-SoVITS` (v2 set) | installer, `tts` with GPT-SoVITS | MIT. It contains copies of `chinese-hubert-base` (MIT) and `chinese-roberta-wwm-ext-large` (Apache-2.0) |
| `Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` | first use of local embeddings | Apache-2.0 |
| `onnx-community/bge-reranker-v2-m3-ONNX` | installer, `embeddings` | **not stated** (above) |
| RapidOCR's models (PaddleOCR) | inside the `rapidocr-onnxruntime` package | Apache-2.0 |

## Programs downloaded

| What | When | License |
|---|---|---|
| uv | installer, if you accept | MIT or Apache-2.0 |
| Python | by uv, if there is none | PSF-2.0 |
| fish-speech 1.5.1 (code) | `tts` | Apache-2.0 |
| GPT-SoVITS 20250606v2pro (code) | `tts` with GPT-SoVITS | MIT |
| torch, torchaudio | `tts` | BSD-3-Clause |
| Docker image `python:3.12-slim` | made tools, without `bwrap` | PSF-2.0 for Python, and the licenses of Debian's packages (GPL among them) |

## Hearthside's Python packages

From `uv.lock`, all components.

- **MIT**, MIT-0 or MIT-CMU: annotated-doc, annotated-types, anyio, attrs, cffi, charset-normalizer, ctranslate2, fastapi, faster-whisper, filelock, h11, http-ece, loguru, mmh3, onnxruntime, pillow, py-rust-stemmers, pyclipper, pydantic, pydantic-core, pyyaml, six, truststore, typing-inspection, urllib3, win32-setctime
- **BSD**: av (see above), click, colorama, fsspec, httpcore, httpcore2, httpx, httpx2, httpx2-jsfetch, idna, numpy (with 0BSD, MIT, Zlib and CC0 parts), protobuf, psutil, pycparser, shapely (its wheels contain GEOS, LGPL-2.1), starlette, uvicorn
- **Apache-2.0**: aiohttp (and MIT), aiosignal, fastembed, flatbuffers, frozenlist, hf-xet, huggingface-hub, multidict, opencv-python (its wheels contain FFmpeg and Qt, LGPL), opentelemetry-api, propcache, rapidocr-onnxruntime, requests, tokenizers, yarl
- **Apache-2.0 or BSD**: cryptography, packaging, pypdfium2 (with PDFium)
- **PSF-2.0**: aiohappyeyeballs, typing-extensions
- **MPL-2.0**: certifi, py-vapid, pywebpush, tqdm (and MIT). Its source sharing applies to changed files of these packages; Hearthside changes none.

## The speech servers' packages

They live in their own environment, and Hearthside talks to them over HTTP.

- **fish-speech**: about 180 packages, read from an install on Linux with an NVIDIA card. All MIT, BSD, Apache-2.0, ISC or PSF, except: NVIDIA's libraries (proprietary), frozendict (LGPL-3.0), soxr (LGPL-2.1 or later), certifi, tqdm and meteorjson (MPL-2.0), kaldiio and pytorch-wpe (NTT, above).
- **GPT-SoVITS**: **not checked**, except for the packages named above. The list is long and changes with the system.
