# Tools (MCP)

Her tool layer is an MCP client: each configured server is either a stdio command or a
streamable-HTTP address, and the tools it exposes become callable by her. The layer is **off until
you switch it on**, and it is meant to be turned on one server at a time.

## Turning it on

1. Set `"enabled": true` in the `tools` section of `config/settings.json`.
2. Create `config/mcp_servers.json` from `config/mcp_servers.example.json` and edit the servers
   there. This file is the source; the Tools page writes it too.
3. Restart her, or use the Tools page, which posts to the brain through the gateway.

The `tools` section itself holds:

| Key | Meaning |
| --- | --- |
| `enabled` | The master switch. False by default. |
| `clerk_role` | Which model role runs the post-speech clerk: `surface`, `deep`, `reflection` or `memory_write`. `surface` is the cheap one and enough. |
| `limits` | Per-layer limits, empty by default. |

## `config/mcp_servers.json`

```json
{"mcpServers": {"name": {"command": "python", "args": ["-m", "tools", "hermes"], "env": {}, "cwd": "."}}}
```

| Key | Applies to | Meaning |
| --- | --- | --- |
| `command`, `args`, `cwd`, `env` | stdio servers | The program to run. `command: "python"` means the brain's own interpreter; a relative `cwd` is taken from the Hearthside folder. |
| `url`, `headers` | remote servers | A streamable-HTTP MCP endpoint and its headers. |
| `enabled` | all | Per-server switch, in addition to the master one. |
| `kind` | all | `"agent"` marks a personal task agent behind `python -m tools` (the `ask`, `status`, `answer`, `stop` tools). While one is on, a placeholder stands in for it on the stage. |
| `autostart` | agents | `{command, args, cwd}` run when the server is not running. `%VARIABLES%` work in its command, args and cwd. |
| `persona_note` | all | What she is told about this server, in character; `{user_name}` is your name. |

The example file ships one agent ("hermes"), disabled, with its address and key in its `env`.

## What happens to a turn

1. Her reply is final.
2. The clerk — one small metered call on the `clerk_role` model — reads what you asked and what she
   said out loud, and outputs only the calls she actually agreed to, each with a quote from your own
   words. The quote is checked against the turn, so a call she never promised is dropped.
3. Each call runs against its server; a receipt (arguments, result, milliseconds, outcome) is kept
   for the Tools page, and agent jobs are polled until they finish.
4. A broken configuration, a dead server or a missing `mcp` package never breaks a turn: the layer
   turns transport errors into status.

## Approval policy

There is none, and that is deliberate: **every tool of an enabled server is callable directly, with
no per-tool allowlist and no confirmation prompt.** An agent that asks for approval gets it from the
brain the moment the request is seen — nobody is asked (`tools/jobs.py`). An agent's *question* does
reach you, through her.

So the switch that matters is the per-server `enabled` flag. Enable one server, use it, then add the
next. A stdio server is a program the brain runs with your user's rights; a `command` you would not
type yourself should not be in the file.

## Routes

The Tools page goes through the gateway, which refuses any write that does not come from her own
page (`Origin`) with the matching `X-Hearthside-Action` header, then forwards to the brain:
`POST /api/tools/config`, `POST /api/tools/test`, `POST /api/tools/start`, `POST /api/tools/job`.
The read side is `GET /api/tools`. These are the same powers the model has — see
[SECURITY.md](SECURITY.md).
