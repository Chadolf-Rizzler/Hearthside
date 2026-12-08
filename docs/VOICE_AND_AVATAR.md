# Voice and avatar

Her speech pipeline is three steps with two local servers: recognize, answer, synthesize. Her avatar
runs in the browser and is driven by the same reply stream.

## The pipeline

```
microphone → VAD → faster-whisper → brain (surface + deep) → sentence splitter → Fish Speech → speakers
```

- **Capture and end of speech.** 16 kHz mono, 512-sample frames, Silero VAD with hysteresis (0.60 to
  start speaking, below 0.45 to stop), 500 ms of silence to commit an utterance. A 200 ms
  pre-speech buffer is kept so the first syllable survives (`voice/dialog.py`).
- **Recognition.** faster-whisper: `large-v3-turbo` in `float16` on the GPU, `small` in `int8` on the
  CPU, in `app.user_language` (`voice/asr.py`). The same recognizer answers `POST /api/v1/asr` for a
  clip uploaded from the page.
- **Reply.** The brain streams the surface and deep tiers; each spoken line arrives with an emotion
  tag from the 69-key internal vocabulary (`contract/emotions.py`).
- **Synthesis.** The gateway cuts sentences as they arrive (`voice/sentences.py`), maps the emotion
  key to the installed voice's tag (`voice/adapter.py`), and asks the voice server for one WAV clip
  per sentence (`voice/tts.py`). Audio is requested as WAV because the browser's Web Audio decoder
  needs a container.
- **Playback.** The page plays the clips in order and drives the avatar's mouth and motions from the
  audio.

## Her voice: Fish Speech v1.5.0

The voice server is a Socket.IO service around Fish Speech, running in its own environment because
its pins (torch 2.9.1, numpy ≤ 1.26.4) cannot share the app's.

| Piece | Path | Notes |
| --- | --- | --- |
| Fish Speech checkout | `vendor/tts-engine/fish-speech` | upstream `fishaudio/fish-speech`, tag v1.5.0, commit `7902e408c85b37193ce3f3c2361ca3c76be0d533`; unmodified |
| Model weights | `vendor/tts-engine/fish-speech/checkpoints/fish-speech-1.5` | `model.pth`, the Firefly decoder, the tokenizer and its config |
| Voice pack | `data/voice/` | `character.json`, `references/emotions.json`, one reference clip and its transcript per emotion tag |
| Voice environment | `envs/tts` | Python 3.11 venv with `requirements-tts.txt` |
| Voice server code | `voice/voice_server/` | the process the launcher starts on `tts.port` (8002) |

Her voice is cloned from the reference clips and their transcripts. Hearthside installs no voice
pack of its own: the one in `data/voice/` is yours to provide.

`voice/voice_server/__main__.py` imports the checkout's `tools/inference_engine`, so the commit is
verified at start-up and by `--verify`.

## The voice pack

Hearthside installs no voice of its own: `scripts/install_voice.py` builds the voice server and never
downloads a character. A voice pack is `data/voice/` itself (a folder per voice under it also works) with:

- `character.json` — `character_id` (the id the launcher sends as `tts.character`), `name`, `language`;
- `references/emotions.json` — one entry per emotion tag, naming its clip and its transcript.

Fish Speech clones the voice from the clip and its transcript together, so a tag with no usable pair
falls back to `neutral1`. The voice server lists every pack in that folder and the launcher sends its
`tts.character` — left empty, it speaks with the first pack in `data/voice/`. The Use page finds a
Live2D model the same way, in `data/model/` (or a folder under it).

```bash
python -m scripts.install                     # the voice server, as part of the full setup
python scripts/install_voice.py               # the voice server on its own
python scripts/install_voice.py --cpu         # no NVIDIA GPU
python scripts/install_voice.py --verify      # check the voice server's files, install nothing
```

## Pinned files

The Fish Speech checkout is pinned by tag and by the commit that tag points at, and the files the
server imports are checked too. Its weights and the optional Linux ffmpeg build (WAV output works
without it) are pinned by **size and SHA-256** in `scripts/install_voice.py`.

A download that does not match its pin fails at once instead of being retried. `--verify` compares
what is on disk with the pins and reports each missing or different file; it is the repair check.

```bash
python scripts/install_voice.py --verify
```

`--self-test` starts the voice server once and synthesizes a line, which is the end-to-end check.

## The avatar

The page loads her Live2D model through Cubism Core, vendored in `web/static/js/vendor/`, and renders
it with pixi.js. `web/avatar.py` lists the installed models, their motions and their expression
banks; `web/static/js/live2d/` holds the stage, motion, playback and lip-sync layers. Emotion tags
choose motions and expressions; the mouth follows the audio the page is playing.

Live2D Cubism Core is proprietary software under Live2D's own agreement — see
[LICENSES.md](LICENSES.md) before redistributing anything that includes it.
