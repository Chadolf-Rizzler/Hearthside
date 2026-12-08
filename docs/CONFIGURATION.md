# Configuration

There is one configuration file, `config/settings.json`. The setup writes it with mode `0600` from
`config/settings.example.json`; it is git-ignored because it holds her model server's key. The tool
servers live in a second file, `config/mcp_servers.json`, for the same reason.

Her ports and interpreter sit at the top level; her identity (`app`), her model server (`llm`), her
tool layer (`tools`), her voice map (`voice_map`), her ears (`stt`) and her voice server (`tts`) are
sections of the same file (`hearthside/config.py`).

## Top level

| Key | Type | Meaning |
| --- | --- | --- |
| `app_python` | string | The interpreter of her one environment, `envs/app/bin/python`. Written by the setup; `hearthside.sh` also reads it. |
| `brain_port` | integer | Her brain's port. Default 5202. Used by the launcher, the pages' origin list and the pre-flight. |
| `chat_port` | integer | Her speech gateway's port, the page's address. Default 53000. |
| `embedder` | object | The memory embedder: `port` (8011), `model` (`BAAI/bge-m3`), `device` (`cuda` or `cpu`). Required once memory is used: a missing `port` or `model` is an error (`hearthside/config.py`). |
| `stt` | object | Her ears: `device` (`cuda:0`), `model` (`large-v3-turbo`), `compute_type` (`float16`). The defaults follow the device: `small` / `int8` on the CPU. |
| `tts` | object | Her voice server: `port` (8002) and `character` (the voice pack's id; empty means the pack in `data/voice/`). |

Ports must be distinct and between 1024 and 65535 (`hearthside/launcher.py`).

## `app` — her identity and behaviour

| Key | Type | Meaning |
| --- | --- | --- |
| `user_name` | string | Your name, used in her prompts (`{user_name}`). |
| `user_language` | string | The language you speak: one of the speech-capable interface languages. It feeds her prompts **and** the recognizer, so one value covers both. Default `en`. |
| `persona_name` | string | The character's display name, used everywhere the character is named. The shipped default is in `config/settings.example.json`. |
| `timezone` | string | An IANA zone name (for example `Europe/Paris`) for her clock. An absent or invalid value falls back to the stack's original zone, Asia/Tokyo. |
| `city` | string | The city you two live in, for the `{city}` slot of her prompts. May be empty. |
| `idle_reflection` | boolean | Let the reflection tier run on a rhythm while nothing is happening. |
| `auto_open_from_reflection` | boolean | Let a reflection result become her speaking first, instead of only a private note. |
| `silence_remarks` | string | `normal`, `rare` or `off`: whether she remarks on a silence, and how often. |
| `onboarded` | boolean | Whether the first-run setup on the page has been completed. |
| `app` | string | The display name used by `/api/status` and the launcher. Defaults to Hearthside. |

Keys the code also reads from this section, though the example does not list them:

| Key | Meaning |
| --- | --- |
| `embedding_model` | The embedder's model tag used in memory metadata. Default `bge-m3-d768`. |
| `memory_profile` | `live` or `validation`: which memory profile folder under `data/memory/` she uses. |
| `memory_auto_retry` | Retry a memory job whose model call failed transiently. On by default. |
| `tts_first_audio_timeout_ms` | How long the gateway waits for the first audio before protecting the turn anyway. |
| `tts_sentence_timeout_ms` | How long a sentence may wait for audio before it is skipped. |

## `llm` — her model server and the four roles

```json
{
  "base_url": "http://127.0.0.1:1234/v1",
  "models": [{"name": "qwen3:32b"}],
  "selections": {"surface": "qwen3:32b", "deep": "qwen3:32b",
                 "reflection": "qwen3:32b", "memory_write": "qwen3:32b"},
  "detected_at": "2026-12-02T12:00:00+00:00"
}
```

| Key | Meaning |
| --- | --- |
| `base_url` | Any OpenAI-compatible server: vLLM, llama.cpp, LM Studio, LocalAI, or a hosted API; plain http or https, on this machine or elsewhere. |
| `models` | What the server's model list returned, or names typed by hand when the server lists nothing. Each entry is `{"name": ...}` and may carry `parameter_size` and `quantization` for display. |
| `selections` | One model name per role: `surface`, `deep`, `reflection`, `memory_write`. All four may be the same model. |
| `detected_at` | When the address was last probed (informational). |
| `api_key` | Optional. The key, if the server asks for one. `LLM_API_KEY` in the environment wins over it. It is never shown by the API. |

The page writes this section; hand-editing it works too. A broken section leaves the previous model
table untouched rather than half-applying (`brain/roles.py`).

## `tools` and `config/mcp_servers.json`

`tools` holds `enabled` (false until you switch the layer on), `clerk_role` (`surface` by default:
which model reads a finished turn and turns it into tool calls) and `limits`. The servers themselves
are in `config/mcp_servers.json` under `mcpServers`, one entry per server. See [TOOLS.md](TOOLS.md).

## `voice_map` — the emotion vocabulary bridge

```json
{"enabled": true, "voice": "MekaHime_Amika", "map": {"casual_happy": "happy2"}}
```

| Key | Meaning |
| --- | --- |
| `enabled` | Map her internal emotion keys to the installed voice's tags. On by default; switch off only for a voice that speaks the internal vocabulary itself. |
| `voice` | The voice pack the map targets. |
| `map` | Which tag each internal emotion becomes. A missing, partial or hand-edited map is completed with the shipped default. |

## Environment variables

Every variable read through `hearthside/config.py`'s `get()` has the `HEARTHSIDE_` prefix; no other
prefix is read there. The rest of the stack reads a small number of additional names.

| Variable | Default | Read by | Meaning |
| --- | --- | --- | --- |
| `HEARTHSIDE_BRAIN_URL` | `http://127.0.0.1:5202` | `hearthside/config.py` | The brain's address, used by the gateway and the tool layer. |
| `HEARTHSIDE_HANE_URL` | — | `hearthside/config.py` | The older name of `HEARTHSIDE_BRAIN_URL`, still read as a fallback. |
| `HEARTHSIDE_TTS_URL` | `http://127.0.0.1:8002` | `hearthside/config.py` | The voice server's address. |
| `HEARTHSIDE_TTS_CHARACTER` | the pack in `data/voice/` | `hearthside/config.py` | The fallback voice id when `tts.character` is empty. |
| `HEARTHSIDE_BRAIN_HOST` | `127.0.0.1` | `brain/server.py` | The brain's bind address. |
| `HEARTHSIDE_BRAIN_PORT` | `5201` (`python -m brain` alone) | `brain/server.py` | The brain's port when the launcher does not set it. |
| `HEARTHSIDE_HANE_HOST` | — | `brain/server.py` | The older name of the brain host. |
| `HEARTHSIDE_HANE_PORT` | — | `brain/server.py` | The older name of the brain port. |
| `HEARTHSIDE_HOST` | `127.0.0.1` | `web/__main__.py` | The gateway's bind address. |
| `HEARTHSIDE_PORT` | `53000` | `web/__main__.py` | The gateway's port. |
| `HEARTHSIDE_DEVICE` | `cuda:0` | `voice/asr.py` | The speech recognizer's device. |
| `HEARTHSIDE_WHISPER_MODEL` | device-dependent | `voice/asr.py` | The recognizer's model. |
| `HEARTHSIDE_COMPUTE_TYPE` | device-dependent | `voice/asr.py` | The recognizer's precision. |
| `HEARTHSIDE_LANGUAGE` | `en` | `voice/asr.py` | The recognizer's language. |
| `HEARTHSIDE_EMBEDDING_URL` | `http://127.0.0.1:8011` | `brain/runtime.py` | The embedder's address. |
| `HEARTHSIDE_CHAT_URL` | `http://localhost:53000` | `hearthside/preflight.py` | Handed to child processes; the page's address. |
| `HEARTHSIDE_PYTHON` | unset | `hearthside.sh` | An interpreter to use instead of the one `app_python` names. |
| `LLM_API_KEY` | unset | `brain/state.py` | The model server's key; wins over `llm.api_key`. |
| `TEMPLATE_FILE` | `brain/persona/deep.txt` | `brain/state.py` | The deep prompt template to load instead of the shipped one. |
| `HF_TOKEN` | unset | the setup scripts | A Hugging Face read token for gated downloads. |
| `HF_ENDPOINT` | unset | the setup scripts | A Hugging Face mirror. Every file is still checked against its pinned hash. |
| `HF_HOME`, `HF_HUB_CACHE` | `~/.cache/huggingface` | `memory/embed_server.py` | Where the model cache is looked for. |
| `XDG_DATA_HOME`, `XDG_CONFIG_HOME` | `~/.local/share`, `~/.config` | `hearthside/platform_compat.py` | Standard user directories for per-user paths. |
| `HERMES_URL`, `HERMES_API_KEY`, `HERMES_SESSION`, `HERMES_PROVIDER`, `HERMES_MODEL`, `HERMES_INSTRUCTIONS`, `HERMES_SURFACE_BROWSER` | — | `tools/hermes.py` | The optional agent bridge; usually set in `config/mcp_servers.json` instead. |

The launcher sets the per-process values (`HEARTHSIDE_BRAIN_HOST`, `HEARTHSIDE_BRAIN_PORT`,
`HEARTHSIDE_HOST`, `HEARTHSIDE_PORT`, `HEARTHSIDE_DEVICE`, `HEARTHSIDE_WHISPER_MODEL`,
`HEARTHSIDE_COMPUTE_TYPE`, `HEARTHSIDE_LANGUAGE`, `HEARTHSIDE_TTS_URL`, `HEARTHSIDE_TTS_CHARACTER`,
`HEARTHSIDE_EMBEDDING_URL`, `HEARTHSIDE_CHAT_URL`) from `config/settings.json` before starting each
process, so the settings file is the source and the variables are the wiring.
