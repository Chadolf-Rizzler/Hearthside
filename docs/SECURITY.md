# Security

This page describes what the code actually does, including what it does not protect. Read it before
you move Hearthside off `localhost`.

## The short version

- There is **no user authentication**: no account, no password, no session, no token for the page.
- Her routes are guarded by an **origin check plus an action header**, which stops a browser on
  another site from driving her. It does not stop a local program.
- **A request that sends no `Origin` header is accepted** by design.
- **Tools give the model real powers** — running commands, reading and writing files, browsing,
  handing tasks to an agent. The only switch is the per-server `enabled` flag.

## What is guarded

`web/origins.py` is the single rule, applied by both the gateway (`web/app.py`) and the brain
(`brain/server.py`), before any route runs:

1. For a write (`POST`, `PUT`, `PATCH`, `DELETE`) or for a read of `/api/tools` and `/api/persona`,
   the `Host` header must be one of her names: `localhost`, `127.0.0.1`, `::1`, or a host ending in
   `.ts.net` (Tailscale Serve keeps working).
2. The `Origin`, when present, must be one of her own pages — `http://localhost:<port>` or
   `http://127.0.0.1:<port>` for `chat_port` and `brain_port` — or exactly the origin the request
   was addressed to.

The `Host` check is what makes DNS rebinding fail: a domain that resolves to `127.0.0.1` still sends
its own name in `Host`, and is refused.

On top of that, every control route requires an action header: the brain's write routes compare
`X-Hearthside-Action` against the action they implement (`brain/roles.py`), and the gateway forwards
a control only when the header matches and the body is JSON with the right content type
(`web/control.py`). A page on another origin cannot set that header, because the browser will not
let it send a custom header cross-origin without a preflight, and the preflight fails her origin
rule.

CORS is limited to her own page origins for both the Flask app and the Socket.IO server.

## What is not guarded

- **No authentication.** Anyone who can reach the port can open the page. The origin rule assumes
  the caller is a browser or a program that means well; a local script can simply omit `Origin`.
- **`Origin`-less requests are allowed.** That is what lets the launcher, the pre-flight and her own
  processes call her without pretending to be a browser. It also means a curl command on the same
  machine has her full API.
- **No TLS.** Everything is plain HTTP on loopback; the model server key and every conversation
  travel unencrypted between her processes.
- **The servers are development servers.** The brain runs Flask's built-in server through Socket.IO
  (`allow_unsafe_werkzeug=True`); the gateway runs uvicorn. Neither is hardened for hostile traffic.
- **The tool layer is all-or-nothing per server.** Every tool of an enabled server is callable
  directly, there is no per-tool allowlist and no confirmation prompt, and an agent's approval
  request is granted by the brain itself (`tools/jobs.py`). See [TOOLS.md](TOOLS.md).
- **Prompt injection is a real path.** She reads web pages, mail and files through tools; any text
  she reads can try to steer her. The clerk's quote check reduces accidental calls, not deliberate
  ones.

## Where the secrets are

| Secret | Where | Protection |
| --- | --- | --- |
| Model server key | `config/settings.json` → `llm.api_key`, or `LLM_API_KEY` | file written `0600`, git-ignored; the API only reports whether a key is saved, never the key |
| MCP server tokens | `config/mcp_servers.json` (`env`, `headers`) | file written `0600`, git-ignored |
| Hugging Face token | `HF_TOKEN`, or a saved `hf auth login` | never printed or saved by the installer; sent to huggingface.co only |
| Agent key (for example Hermes) | the agent's own `.env`, or the server's `env` | the pre-flight reads it and never shows it |

## Recommendations

- **Keep her on localhost.** Her default bind addresses already are `127.0.0.1`. Do not open her
  ports in the firewall, and do not put her behind a public reverse proxy.
- **If you need remote access, tunnel it** — SSH port forwarding or a private tailnet — instead of
  exposing the port. If you use Tailscale Serve, her `.ts.net` host check is what lets the page work,
  but remember that everyone who can reach that host can use her API.
- **Enable tools one at a time**, after reading what the server does. A stdio server is a program
  running with your rights. Remove the server from `config/mcp_servers.json` when you are done with
  it, rather than leaving it enabled and unused.
- **Review `persona_note`** for a tool server: it is what she is told the tool is for, and it shapes
  when she reaches for it.
- **Keep configuration out of git.** The shipped `.gitignore` covers her settings files, `data/`,
  `vendor/`, `envs/`, `.env` and the caches. Check `git status` before you commit anything new.
- **Treat her memory as private.** `data/memory/` holds conversations in clear text, including what
  was quoted as evidence.
