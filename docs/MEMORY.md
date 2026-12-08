# Memory

Her memory is an *evidence memory*: every fact she keeps is backed by the quoted speech that
supports it, and the original exchanges stay searchable next to the facts. Extraction, embedding and
answering all happen through metered model calls; the memory itself never calls a model on its own.

## What is stored

- **Events** — the turns, with who said what and when.
- **Facts** — short statements extracted from those events, each carrying the ids of the events it
  came from, a date, and the kind of source.
- **Vectors** — one embedding per stored document, kept apart from the JSON (see below).
- **Jobs** — the journal of extraction work, so a crash or a restart resumes instead of losing a turn.

Facts whose source is a reflection, an injection, a system note, a recap of recalled memory or the
persona itself are rejected by design (`memory/base.py`): she remembers what was said, not what she
thought about it.

## Embeddings

`memory/embed_server.py` serves **BAAI/bge-m3** on port 8011: fp16, CLS pooling, no instruction
prompts, truncated to **768 dimensions**, with an L2 normalization before and after the truncation.
Queries and documents use the same model with a `task_type` of `query` or `document`.

The service is plain standard-library HTTP (no FastAPI), so it starts without the speech stack:

- `GET /health` — model, tag, dimensions, device, load time, request count.
- `POST /embed` — `{"texts": [...], "task_type": "query"|"document"}`.

Its first start downloads about 2.3 GB of weights; the launcher allows ten minutes for that.

## Storage layout

Under `data/memory/<profile>/`, where the profile is `app.memory_profile` (`live` by default,
`validation` for testing):

```
state.json                     events and facts
state.vectors-<digest>.f32     the vectors: float32 rows, little-endian, in the id order of state.json
jobs/                          pending extraction jobs
jobs/completed/                finished jobs, moved aside so the worker reads only what is pending
totals.json                    running counts
llm_receipts/                  one JSON receipt per model call
quarantine/                    extractions whose facts failed validation
```

The vectors live in a binary sidecar rather than inside `state.json` because a production profile
with about 12,700 vectors spent 206 MB of a 218 MB JSON file on decimal text, re-serialized after
every job (`memory/store.py`). Rows are only appended — an id's vector never changes once stored,
and a conflicting one is refused. Every write goes to a temporary file, is fsynced, then renamed;
there is never a half-written memory.

## Extraction

When a turn is finished and protected, the turn becomes a job. The `memory_write` role reads the
exchange and returns isolated facts with quotes. The answer is validated against a schema; facts
that fail validation are written to `quarantine/` with their source ids and reasons instead of being
silently dropped or accepted.

If the model call fails transiently, the job can wait in `retry_wait` and be resumed at its last
durable stage with a back-off, at most a bounded number of times (`app.memory_auto_retry`, on by
default). After that the job blocks, visibly, rather than inventing facts.

The memory day boundary is 5 a.m. (`brain/state.py`), so a conversation that runs past midnight
stays with the day it belongs to.

## Recall

A turn builds a memory block for the prompt from two signals — the dense vectors and a lexical
match — and keeps the result small enough to fit the prompt budget. The conversation itself is
rendered from the turn history, not from memory: memory supplies what is older or what was never in
the current context. Retrieval is metered like any other call, with the embedder recorded as a local
provider.

The writer prompt, the label used for her own documents and the speaker names all follow
`app.persona_name`, so renaming the character does not split her memory in two.

## Limits and repair

- One memory profile is one folder: copying or deleting a folder is the whole operation.
- A vector sidecar left by a failed write is ignored; the current one is the one the digest in
  `state.json` names.
- To start over, stop her and remove the profile folder. To keep her memory, back up the folder —
  `state.json` and its sidecar belong together.
