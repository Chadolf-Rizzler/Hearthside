# Architecture

Hearthside is a set of long-lived local processes that talk over loopback sockets, plus her page in
a browser. One launcher starts and supervises them; nothing listens on a public interface by default.

## Processes and ports

| Process | Started by | Module | Default port | What it is |
| --- | --- | --- | --- | --- |
| Brain | launcher | `python -m brain` | 5202 (`brain_port`) | Flask + Socket.IO; her model roles, prompts, turn history, memory wiring, tool layer |
| Speech gateway | launcher | `python -m web` | 53000 (`chat_port`) | FastAPI; her pages, speech recognition, the speech WebSocket, the TTS link, the avatar and status routes |
| Memory embedder | launcher | `python -m memory.embed_server` | 8011 (`embedder.port`) | Standard-library HTTP server around BAAI/bge-m3 (768 dimensions) |
| Voice server | launcher | `python -m voice.voice_server` | 8002 (`tts.port`) | Socket.IO server around Fish Speech v1.5.0 |
| MCP tool servers | optional | any command or URL | their own | Tools the model may call (`config/mcp_servers.json`) |
| Model server | you | any OpenAI-compatible server | its own | The language model behind the four roles |

The launcher reads `config/settings.json` and refuses duplicate or out-of-range ports
(`hearthside/launcher.py`). Running a module by hand is possible: `python -m brain` alone falls back
to 5202 when `HEARTHSIDE_BRAIN_PORT` is unset, `python -m web` falls back to 53000.

## The launcher

`./hearthside.sh` picks the interpreter (`config/settings.json` → `app_python`, else
`envs/app/bin/python`, or `HEARTHSIDE_PYTHON`) and runs `python -m hearthside`. The package has one
command, `start` (the default), plus `stop` and `check` (`hearthside/__main__.py`).

1. `hearthside/preflight.py` builds the plan: the services and agents from `config/settings.json` →
   `tools` and `config/mcp_servers.json`, then the core (embedder, brain, speech).
2. `hearthside/launcher.py` starts the services and agents in parallel, then the core in order, each
   waiting for its health endpoint. Starting does not run the pre-flight: that is the `check` command
   below, and the report it saves is what her pages' health light reads.
3. `hearthside/service.py` turns a failed start into a sentence with a cause and a fix (a missing
   module, a port already in use, a model that does not fit in memory).
4. The dashboard prints a live line per process; `data/logs/instance.json` records what this folder
   started, so `stop` never touches anything else. Each process writes `data/logs/<name>.log`.

`hearthside check` is the pre-flight: one `OK` / `--` / `!!` line per check, saved to
`data/logs/preflight.json`. A row is a file or port check only, unless `check` asks for the deep
probe: no model is loaded and no API request is made.

## A turn, from microphone to speaker

1. **Capture.** The page opens the speech WebSocket (`/ws/dialog`) and streams 16 kHz mono PCM. The
   gateway cuts it into 512-sample frames (32 ms), the size Silero VAD requires
   (`voice/dialog.py`).
2. **End of speech.** VAD uses hysteresis (0.60 to start, below 0.45 to stop); 500 ms of silence
   commits the utterance (900 ms when the brain or the voice is offline). A short pre-speech buffer
   is spliced in front so the first syllable is not lost.
3. **Recognition.** `voice/asr.py` runs faster-whisper on the clip: `large-v3-turbo` in `float16` on
   the GPU, `small` in `int8` on the CPU, in the language set by `app.user_language`.
4. **To the brain.** The gateway's brain client (`voice/dialog_brain.py`) connects to
   `HEARTHSIDE_BRAIN_URL` and emits `message` with the text, a `turn_id`, and a `speculative` flag
   when the reply may start before the transcript is confirmed.
5. **Two tiers of reply.** The brain runs the *surface* model first (a short structured triage:
   `status`, `tone`, `mode`, `reply`) and then the *deep* model, which writes quoted speech with
   emotion tags, plus her thoughts and actions. Both are parsed by `contract/` (markers, emotion
   vocabulary, parsers). The brain streams `begin`, `surface_chunk`, `surface_done`, `deep_chunk`,
   `deep_done` and `end` events.
6. **Speech extraction and splitting.** The gateway's extractors (`voice/parser.py`,
   `voice/parser_deep.py`) turn the streamed text into `(emotion, text)` pieces; the streaming
   splitter (`voice/sentences.py`) cuts sentences as they arrive, keeping the first one short so she
   starts speaking quickly. `voice/adapter.py` maps her internal emotion vocabulary to the one the
   installed voice understands.
7. **Synthesis.** Each sentence goes to the voice server as a `tts_request_gateway` Socket.IO event;
   the answer comes back as `audio_ready` with a WAV clip. The page plays it and drives the avatar's
   mouth and motions.
8. **Commit.** `protect` marks the newest turn as spoken (the trigger for history and memory), and
   `commit` turns a speculative turn into real input. `speech_done` tells the brain the audio has
   drained, which starts the silence clock.
9. **After the turn.** The memory writer extracts facts from the finished exchange, the reflection
   tier may log a thought, and the idle rhythm may let her speak first when you have gone quiet.

## Model roles

`config/settings.json` → `llm` holds one `base_url`, the `models` the server lists, and one
`selections` entry per role. All four roles may name the same model.

| Role | Template | Job |
| --- | --- | --- |
| `surface` | `brain/persona/surface.txt` | instant reaction and triage; can speak before the deep model has finished |
| `deep` | `brain/persona/deep.txt` | what she says and thinks; the real reply |
| `reflection` | `brain/persona/thinking.txt` | the private reflection tier: guidance, plan, or a thought to raise later |
| `memory_write` | none (a JSON schema in `memory/extraction.py`) | extracts facts, with quotes, from a finished turn |

The templates are shipped with the code and edited in place; the persona name is one configuration
value read from `app.persona_name`. What the two reply tiers must produce is the shared output
contract in `contract/` — markers, emotion vocabulary, parsers — so the deep and surface parsers and
the voice side all read the same language.

## Live state and `AppContext`

`brain/state.py` is the brain's single home for everything that changes while it runs: clock and
template caches, conversation and reflection buffers with their locks, the turn table, the silence
clock, the idle rhythm, the model selections. Modules read `brain.state` instead of importing the
server, which is what removed the import cycles.

`brain/context.py` defines `AppContext`, the one explicit state object passed around: the Flask app,
the Socket.IO server, identity values, model selections, services (memory, embedder, roles, tools),
turn bookkeeping helpers, and the orchestration hooks. `brain/server.py` builds it once and passes
its hooks through the constructor; `brain/runtime.py` attaches the services it builds; route modules
take `register(app, ctx)` and read attributes only. Values a person can change while she runs are
written through `apply_identity` / `set_silence_remarks`, which update the context and the prompt-time
copies together so they cannot drift.

## What lives where

```
config/settings.json     her one configuration file (secrets included, 0600, git-ignored)
config/mcp_servers.json  the tool servers (tokens included, 0600, git-ignored)
data/                    everything machine-local: memory, history, logs, her model and voice, sound effects
data/logs/               one log per process, plus instance.json (and preflight.json after `hearthside check`)
envs/                    the two virtual environments, built by the setup
vendor/                  the voice engine built by the setup (Fish Speech at its pinned tag)
web/static/              her pages, scripts, styles, interface dictionaries
brain/persona/           her persona, shipped and edited in place
```

<details>
<summary>Diagram</summary>

```mermaid
flowchart LR
  subgraph B["Browser page"]
    MIC["Microphone<br/>16 kHz PCM"]
    UI["Chat / Use page<br/>Live2D stage"]
  end

  subgraph G["Speech gateway :53000"]
    WS["/ws/dialog"]
    VAD["Silero VAD"]
    ASR["faster-whisper"]
    SPLIT["Sentence splitter<br/>+ emotion adapter"]
    API["Pages, ASR route,<br/>status, avatar"]
  end

  subgraph BR["Brain :5202"]
    SIO["Socket.IO handlers"]
    SURF["Surface model"]
    DEEP["Deep model"]
    REFL["Reflection model"]
    CTX["AppContext"]
    STATE["brain/state.py"]
  end

  subgraph M["Memory"]
    EMB["Embedder :8011<br/>bge-m3, 768-d"]
    STORE[("data/memory<br/>snapshot + vectors")]
  end

  subgraph V["Voice server :8002"]
    FISH["Fish Speech v1.5.0"]
  end

  TOOLS["MCP tool servers"]
  LLM["OpenAI-compatible<br/>model server"]

  MIC --> WS --> VAD --> ASR
  ASR -->|message| SIO
  SIO --> SURF --> LLM
  SIO --> DEEP --> LLM
  SIO --> REFL --> LLM
  SIO -->|"surface_chunk / deep_chunk"| SPLIT
  SPLIT -->|tts_request_gateway| FISH
  FISH -->|audio_ready| UI
  SIO --- CTX
  STATE --- CTX
  CTX --> EMB --> STORE
  SIO <--> TOOLS
  API --- UI
```

</details>
