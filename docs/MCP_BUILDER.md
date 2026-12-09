# My tools — Hearthside writes her own MCP servers

Hearthside can write a small [MCP](https://modelcontextprotocol.io) server for a tool you want her to have: read a
calendar file, convert units, search a notes folder. She writes the code, you read it, and only after you approve it
does it appear in `config/mcp_servers.json` — switched off, until you turn it on.

Nothing generated here is trusted. A new server is a **draft on disk**: not registered, not running, invisible to
her. Approval is a human decision, pinned to the exact bytes you reviewed.

## Where things live

```
servers/<name>/
  server.py        the FastMCP server (stdio transport)
  manifest.json    name, description, tools, created_at, created_by, status, sha256 of every file
  README.md        what it does and what to install
  requirements.txt optional; listed, never installed for you
```

`<name>` is the slug you choose: `^[a-z][a-z0-9-]{1,39}$`. Reserved names are refused (`hermes`, anything already
under `servers/`, anything already in `config/mcp_servers.json`), and a name can never point outside its own folder.

Because a folder name may contain hyphens, the server cannot be started with `python -m`. The entry written on
approval launches it **by file path**, using the interpreter `hearthside/config.py` resolves
(`settings.json` → `app_python`, else the brain's own interpreter):

```json
"my-tool": {
  "command": "<absolute path of the app interpreter>",
  "args": ["<absolute path>/servers/my-tool/server.py"],
  "cwd": "servers/my-tool",
  "enabled": false,
  "kind": "mcp",
  "scrub": true
}
```

The check and the tool layer resolve `command`, `args` and `cwd` with the same rule: a relative path is taken
from the Hearthside folder (never from the server's own folder), so the shipped `"envs/app/bin/python"` works
as written. The check starts the server exactly as the entry will, and the subprocess gets the same short
environment in both cases.

## Using it

1. Open her page → **Settings** → **My tools**.
2. Describe the tool ("convert between units and currencies offline"), give it a name, press **Create draft**.
   Hearthside asks the deep model for one strict FastMCP script and writes it to `servers/<name>/` as a draft.
3. Read `server.py` in the form. You can edit it and **Save changes** (an edit always drops it back to a draft).
4. Press **Check it**: syntax, an AST scan for risky imports and calls (warnings you judge, not a block), then the
   server is started in a subprocess with a scrubbed environment and asked for its tool list over MCP.
5. Press **Approve**. Approval re-hashes every file and adds the entry to `config/mcp_servers.json` with
   `"enabled": false`.
6. Turn the server on in the tool list (`"enabled": true`). The tool layer must itself be on: settings.json needs
   `"tools": {"enabled": true, ...}` (the Tools page creates that section). Without it the entry stays inert and she
   never sees the tool. The tool layer hot-reloads `mcp_servers.json`; no restart is needed. Her next turn discovers
   the new tools, and she can say what they are.
7. **Disable** switches the entry off; **Delete** removes the folder and the entry.

If any file changes after approval, the next time the builder looks at that folder the status falls back to
`draft` (with the changed file names in `invalidated_files`): the approval only ever covered the bytes whose hashes
were recorded. Approving a new version of an already registered server rewrites its entry and switches it back to
`"enabled": false` — the new code never starts on the strength of the old approval.

### When it does not start

If the server dies during **Check it**, the report shows the exit or transport error plus the tail of the child's
stderr (secrets redacted), and the same line goes to the brain's log. If it starts for the check but fails later,
`/api/tools` and the Tools page show the connection error the tool layer recorded (`[tools] <name>: connect failed:
…` in the log too). The brain also saves that redacted message to `data/builder_errors.json`, so `hearthside check`
shows a **builder servers** row with how many are enabled and a warning line with the last start failure. Approving
a new version, disabling or deleting the server clears it, and an entry whose folder or `mcp_servers.json` entry is
gone is pruned automatically (on the next listing or recorded failure), so the file never keeps a server that no
longer exists.

### From chat

A direct message can also ask for a tool. That path can only produce a **draft and a notice** — it cannot approve
anything, ever. Approval is the Setup page's alone.

## Why a generated tool appears like any other server

Approved servers are ordinary `mcpServers` entries, so the existing tool layer discovers them exactly like
Hermes or a hand-written server: the clerk offers their tools, the capability block in her prompt lists them with
their docstrings, and the tool dialogue shows each call. Nothing about the builder is special at runtime.

## Threat model — read this before approving

**This is not a sandbox.** Approved Python is started with your own user account and your own filesystem
permissions. It can do anything you can do. The check that runs before approval helps you spot problems; it does
not contain a malicious server.

What the builder does to keep the risky part small:

- **Generation is inert.** Writing a draft never registers it, never starts it, never touches `mcp_servers.json`.
- **Approval is human and pinned.** Only the page's guarded route (`X-Hearthside-Action` + no `Origin`) can
  approve, and approval records the sha256 of every file. A later edit invalidates it.
- **Only user actions may create or change a server.** `servers_builder/store.py` accepts two origins: `ui` (the
  page) and `user_message` (the user's own words, checked against a quote from this turn). Anything that arrived as
  content — a tool result, a web page, an email, a Hermes report — is refused. This is the prompt-injection
  boundary: content can describe a tool, only a person can make one. A test asserts it.
- **The subprocess environment is scrubbed.** It gets a short allowlist (`PATH`, `HOME`, `TEMP`, locale, …) and
  nothing else, so the brain's API keys and Hermes's key never reach generated code. `cwd` is the server's own
  folder.
- **No pip install, ever.** `requirements.txt` is written only if the generated code needs a package, and it is
  shown to you; you install it yourself.
- **Bounded runtime.** A check or a call is bounded by a timeout; a server that dies is retried once by the tool
  layer, like every other stdio server.

What it does **not** do:

- It does not analyse intent. The AST scan flags `subprocess`, `socket`, `requests`/`httpx`, `eval`/`exec`,
  `os.system` and file access outside the folder — as warnings, so a calendar reader that opens a path you meant is
  not silently blocked, and a clever evasion is not promised to be caught.
- It does not stop an approved server from misbehaving later; the only protection there is that you review it, and
  that you can disable it.
- It does not sandbox network access.

**So: read the code.** The diff between "a useful little tool" and "something that phones home" is usually a few
lines, and the review page puts them in front of you.

## Files

- `servers_builder/store.py` — names, folders, manifest, hashes, registration, scrubbed env, the origin gate
- `servers_builder/prompt.py` — the strict FastMCP template prompt
- `servers_builder/validate.py` — syntax, AST scan, MCP subprocess tool listing
- `servers_builder/service.py` — generate, save, check, approve, disable, delete, the chat draft
- `brain/servers_builder.py` — the `/api/mcp-builder*` routes (guarded like the tool layer's)
- `web/static/js/use/builder.js` — the My tools section
