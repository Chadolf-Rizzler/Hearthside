"""The builder's actions: generate a draft with the deep model, save an edit, validate, approve, disable, delete.

Every action that writes disk takes an `origin`. It is "ui" from the Setup page (whose header guard the routes
check) or "user_message" from a direct user message in chat. Nothing else is accepted, so tool output, a web page,
an email or a Hermes report can describe a tool but never create, change or approve one. Approval itself is the
page's alone, and it re-pins the hash of every file.
"""


from __future__ import annotations

from servers_builder import prompt, store, validate
from tools import config as tools_config

_ctx = None                     # the brain's AppContext, set by brain.servers_builder.register_builder


def install(ctx) -> None:
    global _ctx
    _ctx = ctx


def current_root(explicit=None):
    """The Hearthside folder the builder works in: the caller's, else the brain's own root."""
    if explicit is not None:
        return explicit
    return getattr(_ctx, "root", None) or store.ROOT


def _complete():
    """The deep role's completion call, or None when no model is set up yet."""
    ctx = _ctx
    call = getattr(ctx, "role_complete", None) if ctx is not None else None
    return call if callable(call) else None


def _parse(text):
    if not isinstance(text, str):
        return None
    doc = tools_config._parse_llm_json(text)
    return doc if isinstance(doc, dict) else None


def status_payload(root=None) -> dict:
    """What the Setup page shows: every server this builder owns, its status and its files."""
    servers = []
    for doc in store.list_servers(root):
        name = str(doc.get("name") or "")
        folder = store.folder_for(name, root)
        files = {}
        for filename in store.FILES:
            try:
                files[filename] = (folder / filename).read_text("utf-8")
            except OSError:
                continue
        entry = store.registered_entry(name, root)
        servers.append({"name": name, "description": doc.get("description") or "", "status": doc.get("status"),
                        "tools": doc.get("tools") or [], "created_at": doc.get("created_at"),
                        "created_by": doc.get("created_by"), "invalidated_files": doc.get("invalidated_files") or [],
                        "files": files, "registered": entry is not None,
                        "enabled": bool((entry or {}).get("enabled"))})
    return {"ok": True, "servers": servers,
            "model_ready": _complete() is not None,
            "servers_dir": "servers",
            "limits": {"name": store.NAME.pattern, "description": 600}}


def generate(name, description, origin="ui", root=None, complete=None, created_by="user") -> dict:
    """Write a draft from the user's description. Never registers, never starts, never approves."""
    store.require_user_action(origin)
    name = store.validate_name(name, root)
    description = str(description or "").strip()
    if len(description) < 3:
        raise ValueError("Describe what the server should do.")
    if len(description) > 600:
        raise ValueError("Keep the description under 600 characters.")
    call = complete or _complete()
    if call is None:
        raise RuntimeError("No model is set up yet: configure one in Settings → Models by role.")
    result = call("deep", prompt.messages(name, description), phase="mcp_builder", turn_id="")
    doc = _parse((result or {}).get("text") if isinstance(result, dict) else result)
    if doc is None:
        raise ValueError("The model did not answer with a JSON object.")
    source = doc.get("server_py") if isinstance(doc.get("server_py"), str) else ""
    problem = validate.syntax_error(source)
    if problem:
        raise ValueError(f"The generated server.py does not compile ({problem}); try again with a clearer request.")
    readme = doc.get("readme") if isinstance(doc.get("readme"), str) and doc.get("readme").strip() else _fallback_readme(name, description)
    files = {"server.py": source, "README.md": readme}
    requirements = _requirements(doc.get("requirements"))
    if requirements:
        files["requirements.txt"] = requirements
    manifest = store.create_draft(name, description, files, origin, created_by=created_by, root=root)
    manifest["tools"] = _tools(doc.get("tools"))
    store.write_manifest(name, manifest, root)
    return manifest


def _requirements(value) -> str:
    """The optional requirements.txt: names only, one per line. Nothing is ever installed for the user."""
    if isinstance(value, str):
        value = [value]
    lines = []
    for item in value if isinstance(value, list) else []:
        text = str(item or "").strip()
        if text and text not in lines and len(text) <= 120:
            lines.append(text)
    return "\n".join(lines[:20]) + "\n" if lines else ""


def _tools(value) -> list:
    out = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        tool_name = str(item.get("name") or "").strip()[:80]
        if tool_name:
            out.append({"name": tool_name, "description": str(item.get("description") or "")[:300]})
    return out[:20]


def _fallback_readme(name: str, description: str) -> str:
    return (f"# {name}\n\n{description}\n\nAn MCP server Hearthside wrote for this request. Review `server.py` "
            f"before approving it: approved code runs with your own user permissions.\n")


def save(name, files, origin="ui", root=None) -> dict:
    """An edited draft. Any edit drops the server back to draft (its approval was pinned to the old hashes)."""
    return store.save_files(name, files, origin, root)


def check(name, root=None, connector=None) -> dict:
    """Syntax, AST warnings, then a real start that lists its tools. Adds no approval."""
    return validate.run(name, root=root, connector=connector)


def approve(name, root=None, connector=None) -> dict:
    """Approve in the Setup page only, after a passing check; then register the server, switched off."""
    report = validate.run(name, root=root, connector=connector)
    if not report.get("ok"):
        raise ValueError(f"The check did not pass: {report.get('error') or 'see the warnings'}.")
    manifest = store.set_status(name, "approved", "ui", root)
    entry = store.register(name, root)
    store.record_connect_error(name, None, root)     # a new version starts from a clean slate
    return {"manifest": manifest, "validation": report, "registered": entry}


def disable(name, root=None) -> dict:
    """Mark disabled and switch the registered entry off (the user's own click)."""
    manifest = store.set_status(name, "disabled", "ui", root)
    store.record_connect_error(name, None, root)
    entry = store.registered_entry(name, root)
    if entry is not None and entry.get("enabled"):
        servers = store.config.load_mcp_servers(root) or {}
        servers[name] = {**servers[name], "enabled": False}
        store.config.write_mcp_servers(servers, root)
        store._invalidate_tools_config()
    return manifest


def delete(name, root=None) -> None:
    """Remove the folder and, when it was registered, its config entry — a dangling entry would fail every turn."""
    was_registered = store.registered_entry(name, root) is not None
    store.delete(name, "ui", root)
    store.record_connect_error(name, None, root)
    if was_registered:
        servers = store.config.load_mcp_servers(root) or {}
        servers.pop(name, None)
        store.config.write_mcp_servers(servers, root)
        store._invalidate_tools_config()


# ── the chat path: a draft and a notice, never an approval ──
def chat_draft(name, description, quote, user_text, root=None, complete=None) -> dict:
    """A server asked for in the user's own words: the quote must be in this turn's message.

    It can only ever produce a draft plus a notice: approval is not reachable from here."""
    if not tools_config.quote_ok(quote, user_text):
        raise PermissionError("A server can only be created from the user's own words in this turn.")
    manifest = generate(name, description, origin="user_message", root=root, complete=complete, created_by="chat")
    return {"status": "draft", "name": manifest["name"],
            "notice": (f"Draft {manifest['name']} is ready in servers/{manifest['name']}/. It is not registered and "
                       f"not running: review the code in Settings → My tools, then approve it there.")}
