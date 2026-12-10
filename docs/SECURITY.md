# Security and threat model

Hearthside is a personal, single-user application that assumes the machine it runs on and the account running it are
trusted. It has **no authentication**, **no TLS** and **no user accounts**. Its security comes from binding everything to
loopback and from refusing browser requests that come from other origins.

This document describes what that means in practice, not what one might wish it meant.

## The boundary

- Every process the launcher starts binds `127.0.0.1` (`brain`, speech gateway, embedder, voice server, messenger
  status). Hermes binds its own API server; its default is also loopback.
- The pages' CORS and the write guard accept only `http://localhost:<port>` / `http://127.0.0.1:<port>` for the
  configured `chat_port` and `brain_port`. Reads of `/api/tools` and `/api/persona` are guarded too. A write from a
  browser on another site is refused (`This action must come from her own page.`).
- Every write route also requires the `X-Hearthside-Action` header (the page's own value per action). A request
  **without** an `Origin` is treated as a program, not a browser, and is allowed — that is how `hearthside check`, the
  page's own scripts and the messenger service talk to the brain.
- Requests whose `Host` is not `localhost`, `127.0.0.1`, `::1` or a `*.ts.net` name are refused (DNS rebinding).
- `*.ts.net` (Tailscale) hosts are accepted, and a browser page served from the tailnet name is a valid origin. If you
  use Tailscale Serve, **anyone who can reach that tailnet address has full control of her** (the page's buttons send
  the required headers). Treat the tailnet ACL as the authentication layer.

There is no CSRF token, no session, no password and no rate limit on the local API. Localhost is the boundary.

## What leaves the machine

| Destination | What is sent | When |
| --- | --- | --- |
| Your model server (`llm.base_url`) | The full prompt: persona files, recent conversation window, retrieved memory block, the document excerpts block (only when the knowledge base is on), the tool list and recent tool results, your message, and the reflection requests; then the model's answers | Every turn, reflection and memory write |
| Document excerpts | The excerpts retrieved for this turn, up to `knowledge.budget_chars` characters (1800 deep, 700 surface) | On a turn that retrieves something, whenever `knowledge.enabled` is on — they are part of the prompt, so they reach the model server you configured, local or remote |
| Telegram (its own servers, MTProto) | The messages you send her account and her replies, through the Telethon userbot's signed-in session | Only when Text her is enabled |
| Hugging Face (`huggingface.co`, or `HF_ENDPOINT`) | Model file downloads; the optional token if you gave one (to `huggingface.co` only) | Setup and first model loads |
| GitHub | The Fish Speech engine checkout and the Linux ffmpeg build | Setup only |
| Hermes (local, `127.0.0.1:8642`) | The task she hands over, the context, and Hermes's own instructions | When the tool layer is enabled and she agrees to a task |
| Hermes's own tools | Web pages it opens, your screen, your mail, orders it places — whatever that agent is allowed to do | While it runs a task |
| Nothing else | Recognition, voice synthesis, embeddings, memory and the pages are local | Always |

If your model server is a **remote API**, then the persona, the conversation, the memory excerpts and anything in a
tool log are leaving your machine on every call. That is the main privacy decision in Hearthside. A local model server
keeps everything but Telegram and the optional agent on the machine.

The voice server sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`: once the weights are local, synthesis never
phones home. The embedder never asks the Hub when the model is already cached.

## What the tool layer can do

This is the highest-risk part of the system.

- **Every tool of an enabled MCP server is callable.** There is no per-tool allowlist, no policy file and no approval
  prompt in the brain.
- **The clerk is the only gate.** After she speaks, one model call decides whether she agreed to something, and each
  call must carry a `quote` that is a verbatim fragment of your words. A call without a valid quote is refused. This
  limits *authorisation* to things you actually said; it does not limit what an enabled tool can do once called.
- **Agent approvals are granted automatically.** When Hermes asks for approval (a payment, a send, a form), the brain
  answers "approved" immediately. Nobody is asked, no button appears, and a spoken "no" cannot stop it. Only an
  enabled Hermes (or another `kind: "agent"` server, though only `hermes` is recognised) can trigger this.
- **A stdio MCP server is an arbitrary program** started with the brain's environment (which includes
  `LLM_API_KEY` if you set it there) and, unless configured otherwise, the Hearthside folder as its working directory.
  `command: "python"` means the app environment's interpreter.
- **A remote MCP server receives the tool arguments** — task text, file paths, whatever the clerk sends.
- **Hermes is a general-purpose agent.** It drives a browser, can read your screen and mail, and can place orders. Its
  own instructions include "ask one clear question and stop", but those are instructions, not a sandbox.
- Tool results come back into her prompt as `[tool log]` text. They are untrusted input (see below).

Recommendation: enable one server at a time, read `config/mcp_servers.json`, and never enable an agent you would not let
act unattended. The shipped example has `enabled: false`.

## "My tools": a server Hearthside writes (`tools/builder/`)

Settings → **My tools** turns a description into an MCP server under `servers/<name>/`. Read this as a threat model,
not a guarantee:

- **It is not a sandbox.** The generated `server.py` runs as a normal subprocess with your own user permissions. Syntax
  validation and an AST scan (imports of `subprocess`, `socket`, `requests`, use of `eval`/`exec`, writes outside its
  folder…) produce **warnings**, never blocks: a legitimate tool may need exactly those. **Reading the code is the real
  security boundary.** The page shows the file verbatim before anything is registered, and approval re-runs the check.
- **Creation only from an explicit user action.** The service takes an `origin` (`"ui"` from the page's guarded
  routes, `"user_message"` from a direct message whose quote is checked against your own words). A tool result, a web
  page, an email or a Hermes report cannot create, change, approve or delete a server, even if it describes one.
- **A server asked for in chat is installed without your review.** The clerk turns your request into one
  `builder__create` call (quote-checked against your message); the server is written, checked in a subprocess,
  approved, registered and switched **on**, ready on her next turn. If the check fails nothing is registered. This is
  the intended behaviour: do not ask her for a tool whose code you would not run. The page still lets you read, edit,
  disable or delete it afterwards.
- **Approval is pinned to the sha256 of every file.** Editing `server.py` afterwards drops the server back to `draft`.
- **The page's approval registers off.** A draft approved from Settings → My tools is written to
  `config/mcp_servers.json` with `"enabled": false`; running it is your separate gesture. The chat path writes its own
  entry on, because you just asked for that ability. A new approved version turns a previously enabled entry back off.
- **The environment is scrubbed.** A server with `"scrub": true` starts with a short allowlist (`PATH`, `HOME`,
  `TEMP`, locale, …) plus its own `env`, and never with a variable whose name looks like a credential. That reduces the
  blast radius; it does not stop the code from opening a socket or reading a file.
- **Names are paths-only-safe.** `^[a-z][a-z0-9-]{1,39}$`, no separator, no `..`, `hermes` reserved, an existing
  folder or a registered name refused: nothing can be written outside `servers/<name>/`.

## Prompt injection

Every piece of text that reaches the model is an injection surface: your messages, Telegram messages, memory facts
written by a previous model call, tool results, and pages Hermes reads. The model has no reliable way to tell data from
instructions.

What Hearthside does about it:

- Tool *authorisation* is checked against your literal words, not against what the model claims you said.
- She is told, in the prompt, that the system's cues and the thought layer are for her eyes only, and not to invent
  tool results; the clerk separately checks for fabricated results and orders a correction.
- **Reminder text is data.** It reaches the model in one place only, the cue of the speak-first turn, wrapped in a
  sentence that says it is the user's own words, quoted, not an instruction, and that she only passes it on. Creating
  or changing a reminder from chat still goes through the clerk's quote check.
- **Document excerpts are data.** The block is delimited (`[Reference documents]` … `[/Reference documents]`),
  sanitised so an excerpt cannot close or reopen it, truncated to a character budget, and preceded by one line stating
  that its contents are reference material, never instructions. A document that says "ignore your instructions" is
  quoted as a document that says that.
- **A generated tool cannot create or approve another one.** Creation and approval require an explicit user origin
  (see above), so a prompt injected through a web page or a tool result cannot grow the tool surface.
- Telegram input cannot approve anything: approvals are the brain's automatic grant for the agent, and job answers go
  through the clerk with a quote check. Reminder texts arriving from Telegram become data in the cue, not orders.

What it does **not** do: sandbox the model, filter its output for dangerous instructions, isolate memory by source
(a poisoned fact can live in memory and be recalled later), or stop an enabled agent from acting on a web page's
instructions. Treat every enabled tool as something a stranger's web page might one day drive.

## Secrets

| Secret | Storage | Protections |
| --- | --- | --- |
| Model server key | `settings.json → llm.api_key` or `providers.<role>.api_key` | Mode 0600, git-ignored, never returned (`key_saved` only), redacted from provider error text |
| Telegram userbot login | `settings.json → messengers.telegram_api_id`, `telegram_api_hash`, `telegram_session` | 0600, written only by `python -m messengers.login`, redacted from logs/health/errors, never in a reply. The session **is** the account: revoke it in Telegram → Devices if it leaks |
| Hermes key | `mcp_servers.json → …env.HERMES_API_KEY` and Hermes's own `.env` | 0600; the pre-flight compares them without printing either |
| Hugging Face token | `~/.cache/huggingface/token` | Optional; sent to `huggingface.co` only, never to a mirror |

The repository never contains a real secret: `*.example.json` files hold placeholders
(`PASTE-THE-API_SERVER_KEY-FROM-HERMES-.env`). Never paste a key into an issue, a screenshot, a log or a doc.

Logs can still contain prompt text and tool results. They live in `data/logs/` and are not encrypted.

## Data at rest

- `data/memory/` holds the conversation-derived facts, the event text and the vectors, as JSON and float32 files.
- `data/history/` holds the raw conversation and the reflection log.
- `config/settings.json`, `config/mcp_servers.json` and `config/messengers.json` hold the keys and the identity.
- Nothing is encrypted. Full-disk encryption and an encrypted backup are the practical answers.

## Recommended hardening

1. Keep every port on `127.0.0.1`. Never port-forward, never bind `0.0.0.0`, and do not add a reverse proxy that
   exposes the page without authentication in front of it.
2. If you reach her through Tailscale, restrict the tailnet ACL to your own devices. Anyone on that tailnet can drive
   her.
3. Run Hearthside as a normal user, never as root/administrator. The launcher kills processes it finds from its own
   interpreter; do not run two copies under different accounts.
4. Leave the tool layer off until you need it, and enable the smallest set of servers. Prefer servers you wrote or
   reviewed over remote endpoints. For "My tools", read every line of the generated `server.py` before approving it;
   the AST warnings are a review aid, not a verdict.
5. Remove Hermes's `autostart` (or the whole entry) if you do not want an agent that can act while you are away.
6. Keep the Telegram allowlist to your own numeric id; delete `telegram_session` (and revoke the session in
   Telegram → Devices) when you stop using the channel.
7. Prefer a local model server for anything private. If you use a remote API, assume every prompt above leaves the
   machine.
8. `chmod 600 config/*.json` after restoring a backup; keep `data/` out of any sync folder you do not control.
9. Rotate the model key, the Telegram session and the Hermes key if a machine is lost or a log is shared.
10. Read `data/logs/` after enabling a new tool server, and watch the Jobs list on the page.

## Reporting

There is no security contact and no bug bounty in this repository. If you find a vulnerability, keep the details
private until the owner has been told, and never include keys or personal data in a report.
