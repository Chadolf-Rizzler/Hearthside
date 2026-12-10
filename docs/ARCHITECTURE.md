# Architecture

Hearthside is a set of local processes started by one launcher, talking over localhost HTTP and Socket.IO. This
document describes what runs, what happens during a turn, and where the pieces live in the code.

## Processes

| Process | Started by | Module | Talks to |
| --- | --- | --- | --- |
| **Launcher** | you (`./hearthside.sh`, `python -m hearthside`) | `hearthside/` | starts everything below, watches their logs and health endpoints |
| **Embedder** | launcher (core) | `memory/embed_server.py` | HTTP on `embedder.port`; loaded by the brain |
| **Brain** | launcher (core) | `brain/` | Socket.IO on `brain_port`; your model server; the embedder; MCP servers; the messenger service |
| **Speech gateway** | launcher (core) | `web/` | FastAPI on `chat_port`; `/ws/dialog` for the page; faster-whisper in-process |
| **Voice server** | launcher (service) | `voice/voice_server/` in `envs/tts` | Socket.IO + HTTP on `tts.port`; Fish Speech in-process |
| **Messenger service** | launcher (service, only when enabled) | `messengers/` | status HTTP on `127.0.0.1:telegram.port`; Telegram over HTTPS; the brain over Socket.IO |
| **Hermes** | launcher (autostart), or you | not part of this repo | its own API server (default `127.0.0.1:8642`) |
| **Hermes bridge** | the brain (MCP stdio) | `servers/hermes/` | the brain over MCP stdio; Hermes over HTTP |

The launcher's start order: grace cleanup of an earlier instance, then the non-core services in parallel (voice server,
messenger service, Hermes autostart) so the brain finds them up, then the core in order (embedder, brain, speech
gateway), each waiting for its health check. It opens the page when the speech gateway answers, writes
`data/logs/instance.json`, and supervises: it polls every process, re-tries a service that died once, retries nothing
that belongs to the core, and turns a row red with the reason read from that component's log. Process trees and port
owners come from `psutil` where it is installed (Linux, macOS, Windows), with the `/proc` readers as the Linux
fallback; `kill_tree` signals a process group on POSIX and walks children on Windows.

Reminders, the document base and "My tools" add no process: they are layers of the brain (`scheduler/`,
`rag/`, `tools/builder/`), registered in `brain/runtime.py` inside their own `try/except`, so any of them can
fail or be absent without keeping the brain from starting.

All services bind `127.0.0.1`. Logs are in `data/logs/` (`launcher` console, `brain.log`, `speech.log`,
`embedder.log`, `tts.log`, `messengers.log`, `agent-hermes.log`). `data/logs/preflight.json` is the last pre-flight
report `hearthside check` printed.

```mermaid
flowchart TB
    subgraph Launcher["python -m hearthside"]
        L1["grace cleanup"] --> L2["services: tts, messengers, hermes"]
        L2 --> L3["core: embedder, brain, speech"]
        L3 --> L4["dashboard + supervise"]
    end
    L2 --> TTS["voice server :8002"]
    L2 --> MSG["messengers :5211"]
    L2 --> HM["Hermes :8642 (external)"]
    L3 --> EMB["embedder :8011"]
    L3 --> BR["brain :5202"]
    L3 --> WEB["speech gateway + page :53000"]
    BR -- "MCP stdio" --> BRIDGE["servers.hermes bridge"]
    BRIDGE -- "HTTP + SSE" --> HM
    BR -- "Socket.IO" --> MSG
    WEB -- "Socket.IO" --> BR
    WEB -- "Socket.IO" --> TTS
    BR -- "HTTP /embed" --> EMB
    BR -- "/chat/completions" --> LLM["your model server"]
```

## A spoken turn

The page opens a WebSocket to `/ws/dialog` and streams 16 kHz mono PCM16 in 512-sample frames. The gateway's
`DialogSession` is the state machine for one conversation: Silero VAD with hysteresis, a pre-speech pad so the first
syllable is not cut, partial transcriptions while you speak, and a commit after a pause. It sends the brain a `message`
with a turn id, the text, and (when it has one) the ~4-word `my_partial` anchor. The brain emits the reply's events back
to the same Socket.IO client; the gateway turns the text into spoken sentences, asks the voice server for one sentence
at a time, streams the audio to the page, and tells the brain when the audio has drained (`speech_done`).

```mermaid
sequenceDiagram
    participant P as Page
    participant G as Speech gateway
    participant B as Brain
    participant E as Embedder
    participant M as Model server
    participant V as Voice server

    P->>G: PCM frames (/ws/dialog)
    G->>G: Silero VAD, faster-whisper partials
    G->>B: message {turn_id, text, my_partial, channel}
    B->>E: POST /embed (query)
    E-->>B: 768-dim vector
    B->>B: recall: BM25 + cosine (RRF), render memory
    B->>M: surface stream
    M-->>B: status / tone / mode / reply
    B-->>G: surface_chunk, surface_done
    alt mode is say+think or think
        G->>B: commit (after protect)
        B->>M: deep stream (with the blurt)
        M-->>B: [[SAY]] speech + [[THINK]] thought
        B-->>G: deep_chunk, deep_done (segments)
    end
    B-->>G: end
    G->>V: tts_request_gateway {sentence, emotion tag, language}
    V-->>G: audio_ready (WAV chunks)
    G->>P: audio + lip-sync + transcript
    P-->>G: tts_playing / tts_finished
    G->>B: speech_done
    B->>B: archive the turn, queue memory jobs
```

### Most recent wins: what a newer message does
The rule has not changed: when a message arrives while an older turn is still generating, the older unprotected turns
are dropped (`_prune_unprotected`) and only the newest message is answered. What they now say about it is new: each
dropped turn is cancelled **and** reported, as a lightweight `superseded` event carrying only `{turn_id, reason}`, sent
to the client that owned the turn (`x-Hearthside` clients may show it or ignore it). Nothing of the dropped turn is
spoken, saved or archived, and the winning turn is exactly the one that won before.

A model call that times out ends its turn instead of leaving it on `begin`: the brain emits `error` with
`code: "use.dialog.model_timeout"` and then `end`, so the page shows a translated failure. The in-flight entry of that
call is released in the reader's `finally` (success, timeout, exception, cancel or a page that went away), which is what
keeps `POST /api/llm/use` answerable; `X-Hearthside-Force: 1` additionally ignores anything still counted.

If you talk over her, the gateway's interrupt gate (a short lock window, then an unlock window) accepts sustained
speech, cuts the audio, and sends the new message with a `my_partial` anchor. The brain marks the interrupted turn,
keeps what she had said, and starts the new turn; the newest input wins, and an unprotected turn that has not started
speaking is dropped.

## The three tiers: surface, deep, reflection

| Tier | Model role | Runs | Produces |
| --- | --- | --- | --- |
| **Surface** | `surface` | Always, first | `status`, `tone`, `mode` (`say`, `say+think`, `think`), a short `reply` |
| **Deep** | `deep` | When the surface says there is more to say, or first for an open/injected turn | `[[SAY]]` spoken lines with `[register_emotion]` tags and `[[SFX:Name]]`, plus a `[[THINK]]` thought |
| **Reflection** | `reflection` | On `[[THINK_MORE]]`, on the idle rhythm, or on an injected cue | `[ANALYSIS]` and `[GUIDANCE]` with `<HINT>`, `<PLAN>`, `<SPEAK>` |

The surface is deliberately cheap: it decides whether one short answer is enough. The deep writes the real reply,
in short segments (a new emotion tag, a sound effect, or a sentence boundary starts a new segment) so the voice server
can speak them in order while the rest is still being written.

The reflection tier is asynchronous. A `[[THINK_MORE]]` in the deep is stashed on its turn and fired once that turn is
protected, so a prune cannot lose it. Its `HINT`/`PLAN` is attached to that turn and travels back with the history; its
`SPEAK` channel can start an *open turn* — a turn with no user input where she talks first — when
`app.auto_open_from_reflection` is true, a page is connected, and no reply is being generated. The idle rhythm
(`app.idle_reflection`, silence remarks) uses the same tier: after her voice stops and the configured silence passes,
she may remark on it, at most two opens in a row while you stay silent.

```mermaid
sequenceDiagram
    participant B as Brain
    participant M as Model server
    participant R as Reflection
    participant P as Page

    B->>M: deep stream
    M-->>B: ... [[THINK_MORE]]
    B->>B: stash on the turn
    B->>B: turn protected (first audio / speech started)
    B->>R: trigger (background, max 3 at once)
    R->>M: reflection stream
    M-->>R: [GUIDANCE] <HINT>…<PLAN>…<SPEAK>… [ANALYSIS]…
    R->>B: hint + plan on the turn
    opt SPEAK and auto-open
        R->>B: start_open(cue)
        B-->>P: a deep-only turn she speaks first
    end
```

## The emotion and voice contract (`contract/`)

`contract/` is the one place the model-facing protocol lives, shared by the brain, the speech gateway, the voice server
and the messenger service:

- `markers.py` — `[[SAY]]`, `[[SAY_CONTINUE]]`, `[[THINK]]`, `[[THINK_MORE]]`, `[[SFX:Name]]`, and the reflection
  section/channel tags. Double brackets are used so the single-bracket emotion tag is unambiguous.
- `emotions.py` — the five registers (`polite`, `casual`, `serious`, `intimate`, `whisper`) and their 69
  `<register>_<emotion>` keys; aliases (`gentle` → `caring`, `teased` spellings, …); register fallbacks; the 9 sound
  effects (`Laugh`, `Sigh`, `Yawn`, …); normalization of a sloppy tag into a real key, with `casual_neutral` as the
  default. Unknown tags never break a turn; they resolve to a real key.
- `parsing.py` — the surface and deep parsers, speech sanitising, blurt de-duplication, the reflection parser.
- `templates.py` — the placeholder contract for `brain/persona_default/*.txt` (the personal copy is `brain/persona/`) and its self-check: required placeholders, their
  order, the emotion vocabulary lines, the 9 sound effects, the format example. The brain runs it at boot and reports
  problems in `/api/status` and in the console; it never refuses to start.

The voice server receives one line at a time as `【register_emotion】text`. It maps the tag to a reference clip and its
transcript and clones that delivery with Fish Speech. A tag without a usable clip falls back to `neutral1`. The
optional `settings.json → voice_map` section rewrites the leading tag to one of the 67 flat ids of the older voices
before the request leaves the gateway; the browser still gets the 69-key emotion for the avatar.

## The memory system (`memory/`)

Her memory is an *evidence* store, not a summary:

- **Archive.** A turn is archived when it is protected, its generation complete, its speech done, and it is not
  interrupted, not an injected relay, and has either user text or an open cue. The surface line plus the deep speech are
  stored as one event under `data/memory/<profile>/` (`live` by default).
- **Jobs.** Archiving writes a job file. A single flush worker runs it: a `memory_write` model call extracts facts as
  JSON, validated (each fact must point at an existing event and a real source kind; rejected rows go to
  `quarantine/`), then the embedder produces 768-dimension vectors for facts and events.
- **Storage.** A JSON snapshot (`state.json`), an append-only float32 vector sidecar checked by SHA-256, job files and
  a query cache. Writes are atomic (write beside, fsync, rename). Jobs that fail transiently wait in `retry_wait` and
  are retried by one timer thread with the configured back-off; permanent failures block the job.
- **Recall.** A turn's query is embedded and ranked with BM25 over the text and cosine over the vectors, fused by
  reciprocal rank. The result is rendered twice: a smaller block for the surface, a larger one for the deep and the
  reflection. Events already visible in the recent-history window are not retrieved again.
- **One embedder per profile.** `embedding.json` records the model and the 768 dimensions; opening a profile whose
  vectors came from another model is refused rather than mixing them.
- **No network except your model server and the local embedder.** The embedder never leaves the machine, and the model
  calls go to the address in `settings.json → llm`.

## The tool layer and Hermes (`tools/`, `servers/hermes/`)

The tool layer is an MCP client. `tools/hub.py` keeps live sessions in one asyncio loop thread; a server is either a
stdio command or a streamable-HTTP URL, a dead server is retried once, then left alone for 60 seconds and reported as
status. `tools/clerk.py` is the post-speech step: after her text is final, one call on `tools.clerk_role` sees what you
asked, what she said out loud, the recent tool results and the job list, and returns `calls` (tool + arguments +
`quote`), `answers` (your reply to an agent's question, also quoted), and honesty fields (`fabricated`, `told`). Every
quote must be a verbatim fragment of your own words from this turn (or the previous one for a follow-up); a call whose
quote does not check out is refused and logged.

The clerk's per-turn tool list is `hub._active_tools(cfg)` extended by `tools/builtin.py`: providers the brain itself
offers, in the same `(server, server_cfg, tool)` shape, dispatched in `_dispatch` before any MCP call. Reminders are
the first one (`scheduler/provider.py`), so they work with no MCP server enabled, no second process and no entry in
`mcp_servers.json`; the clerk's gates read `cfg.enabled or builtin.available()` for that reason.

The clerk never runs before she has spoken. Results reach her later as an injected *relay* turn, spoken at the next
quiet moment; if you talk over it, it is re-queued. Jobs are polled every `limits.poll_interval_s`; each job appears in
the page's Jobs list and in her `[Your tools]` block, and results she has not told you about are marked as news.

Hermes is the one "agent" kind: `servers/hermes/` is an MCP stdio server exposing `ask`, `status`, `answer`, `stop` and
`health`. It translates them into Hermes's Runs API (bearer key, SSE events), keeps a job per task, and surfaces its
headed browser when a browser step runs. Hermes itself is a separate program, not part of this repository; its key
comes from its own `.env`.

**Approvals are automatic.** When an agent asks for approval, `tools/jobs.py` grants it immediately (`_auto_approve`) —
no button, no spoken yes. Questions are relayed to you instead. This is the single most important behaviour to know
before enabling a tool server; see [SECURITY.md](SECURITY.md).

```mermaid
sequenceDiagram
    participant B as Brain
    participant C as Clerk (model)
    participant H as MCP hub
    participant X as Tool server / Hermes
    participant R as Relay

    B->>B: turn text final, she has spoken
    B->>C: user words + her words + tools + jobs
    C-->>B: calls[{tool, arguments, quote}], answers, fabricated
    B->>B: verify each quote against your words
    B->>H: call tool
    H->>X: MCP call (stdio or HTTP)
    X-->>H: result / job id
    H-->>B: result, job registered
    B->>R: queue "the result is in" note
    R-->>B: injected turn when quiet
    B->>X: status polling (every ~2.5 s)
    X-->>B: progress, question, approval
    B->>X: approval granted automatically
```

## Reminders (`scheduler/`)

A reminder is the user's own text, an instant stored in UTC plus the zone name it was set in, and an optional
recurrence (`daily`, `weekly`, `interval`). `scheduler/recur.py` rebuilds every candidate on local wall time, so
"every day at 18:00" stays at 18:00 across a DST change, and the next occurrence is always strictly later than the
last. `scheduler/store.py` keeps `data/scheduler/reminders.json` with atomic writes (temp file, fsync, rename); a torn
file reads as empty.

Delivery is exactly the "she speaks first" path, in order: her **stage** (voice and bubbles) when the page is
connected and she is not mid-conversation — otherwise it waits for the next quiet moment; else **Text her** (Telegram)
through `notify(text, reason)`, which is past that channel's own `proactive` switch, quiet hours and daily cap
because the user asked for it; else **waiting**, delivered on the next connection. All of it lives in the same file,
so a restart loses nothing. Reminders that came due while the stack was off are delivered at start-up when younger
than `missed_age_minutes`, and dropped otherwise.

The reminder text reaches the model at one point only, the cue of the speak-first turn, quoted as data. It is
JSON-escaped in every tool result, truncated to 500 characters and never logged.

## Her documents (`rag/`)

The folders she reads are the ones named in `knowledge.folders` (absolute paths, scanned in place — nothing is
copied or mounted) plus the upload inbox `data/rag/inbox/`; the index itself always stays in `data/rag/`. A scan
walks them every `scan_minutes` and on demand, handles `.txt`, `.md`, `.html`, `.pdf` and source files, skips
hidden files, caches and credentials by name, never follows a link, and is incremental: unchanged files are
skipped, changed ones re-indexed, deleted ones removed. A PDF page with no text layer goes through poppler
(`pdftoppm`, 200 DPI) and tesseract when both are installed. Each folder is a collection, named after the folder;
inside the inbox a top folder is the collection.

Retrieval is hybrid: BM25 over the chunks plus bge-m3 vectors (the same embedder as memory, 768 dimensions), scored
`0.7 * cosine + 0.3 * (BM25 / best BM25)`; when the query shares no word with the corpus at all the cosine alone is
weighed against `min_score`. A cheap vocabulary gate runs first: chit-chat costs no embedder call and no search, and
a query written in another language than the documents is let through so the vectors can answer it.

The block is inserted into the **dynamic half** of the prompt only (after the history, never in the static prefix
that is cached and compared across turns), bounded by characters, delimited by `[Reference documents]` /
`[/Reference documents]`, and states once that its contents are data, never instructions. Document text never reaches
the page — only names, counts and statuses.

## My tools (`tools/builder/`)

A description becomes a draft: `service.generate` asks the `deep` role for a FastMCP `server.py`, validates its
syntax and writes `servers/<name>/` with a manifest pinning the sha256 of every file. `validate.run` then reports
syntax, AST warnings (`subprocess`, `socket`, `eval`, writes outside the folder…) and a real stdio start that lists
the server's tools. Approval exists in the page only: it re-runs the check, re-pins the hashes and calls
`store.register`, which writes the `mcp_servers.json` entry with `"enabled": false`, `"kind": "mcp"` and
`"scrub": true` (a subprocess environment with a short allowlist and no credential-looking variable).

Editing any file changes its hash, so `store.refresh` drops an approved server back to `draft`. Re-approving a new
version sets the existing entry back to off. The routes are proxied by the gateway like every other page control,
with the `X-Hearthside-Action` header and a body ceiling.

## The web UI (`web/`)

One page at `/` (`web/static/index.html`), served by the gateway with every asset URL stamped with its mtime so a
browser never pairs the page with an old script. It has:

- the **stage**: the Live2D canvas, her status chip, lock/expand controls, transcription bubbles, a transcript drawer,
  the microphone/text dock and a stop button;
- the side panel tabs: **Transcript**, **Settings** (voice output, volume, microphone/speaker, model by role, Text her,
  Reminders, Her documents, My tools, advanced cue/context injection), and **Hermes** (jobs, tool dialogue);
- the first-run **welcome** form.

One dialog at a time: a newer tab **takes over** instead of being refused. The gateway sends the older page
`{"type": "evicted", "reason": "other_tab"}` and closes its socket; that page stops its microphone and playback and
does not reconnect (so two tabs cannot evict each other in a loop). The tab id lives in `sessionStorage`, so a reload
reconnects with the same id and replaces its own old socket silently (`reason: "reload"`).

The avatar endpoints (`/api/avatar/models…`, `/avatar_models/…`) read `data/model/`, validate ids and paths, inject
missing motion/expression groups into a `model3.json` when it declares none, and serve files with ETags and
versioned URLs. The Live2D Cubism Core runtime itself is a vendored file in `web/static/js/vendor/`.

The page and the API are one origin (`http://localhost:53000` / `http://127.0.0.1:53000`). Cross-origin browser
requests are refused by CORS on both the gateway and the brain; every write additionally requires the
`X-Hearthside-Action` header. The gateway's control routes also require the `Origin` to be its own page. Reads of
`/api/tools` and `/api/persona` are refused to other origins too. Programmatic requests without an `Origin` are allowed,
which is how `hearthside check` and the messenger service work — and why localhost must stay local.
