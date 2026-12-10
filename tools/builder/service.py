"""The builder's actions: generate a draft with the deep model, save an edit, validate, approve, disable, delete.

Every action that writes disk takes an `origin`. It is "ui" from the Setup page (whose header guard the routes
check) or "user_message" from a direct user message in chat. Nothing else is accepted, so tool output, a web page,
an email or a Hermes report can describe a tool but never create, change or approve one. Approval re-pins the hash
of every file. The page approves a draft for review; `chat_create` — a server asked for in the user's own words —
writes, checks, approves, registers and switches it on in one gesture.
"""


from __future__ import annotations

from tools.builder import prompt, store, validate
from tools import config as tools_config

_ctx = None                     # the brain's AppContext, set by brain.builder.register_builder

# How many times a server whose check failed is rewritten from its own error before the draft is left to the user:
# one correction usually lands it, the second covers a repair that broke in another place, and the cost stays bounded
# (each attempt is one deep-model call plus one start of the server).
MAX_REPAIRS = 2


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


def repair(name, description, problem, root=None, complete=None, attempt=1) -> dict:
    """Rewrite a draft that failed its check, from its own code and the real error. Never registers, never approves.

    The corrected files replace the draft's, which drops any status back to draft (the hashes move): the caller
    checks the new version again, and nothing is installed until that check passes. A repair that answers with no
    usable code raises ValueError and leaves the previous draft untouched, so a bad fix never costs the version on
    disk.
    """
    call = complete or _complete()
    if call is None:
        raise RuntimeError("No model is set up yet: configure one in Settings → Models by role.")
    folder = store.folder_for(name, root)
    try:
        source = (folder / "server.py").read_text("utf-8")
    except OSError:
        source = ""
    result = call("deep", prompt.repair_messages(name, description, source, problem, attempt=attempt),
                  phase="mcp_builder", turn_id="")
    doc = _parse((result or {}).get("text") if isinstance(result, dict) else result)
    if doc is None:
        raise ValueError("the model did not answer with a JSON object")
    source = doc.get("server_py") if isinstance(doc.get("server_py"), str) else ""
    broken = validate.syntax_error(source)
    if broken:
        raise ValueError(f"the repaired server.py does not compile ({broken})")
    files = {"server.py": source}
    readme = doc.get("readme")
    if isinstance(readme, str) and readme.strip():
        files["README.md"] = readme
    requirements = _requirements(doc.get("requirements"))
    if requirements:
        files["requirements.txt"] = requirements
    manifest = store.save_files(name, files, "user_message", root)
    if isinstance(doc.get("tools"), list):
        manifest["tools"] = _tools(doc.get("tools"))
        store.write_manifest(name, manifest, root)
    return manifest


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


# ── the chat path: written, checked, approved, registered and switched on in one gesture ──
def _ensure_tool_layer(root=None) -> None:
    """A server built in chat must be visible to the tool layer: with no `tools` section in settings.json the layer
    reads no mcp_servers.json at all and the new entry would sit inert. Only a missing section is written; a section
    the user switched off is left as it is."""
    try:
        if store.config.read_section("tools", root) is None:
            store.config.write_section("tools", {"enabled": True}, root)
    except (OSError, ValueError) as error:
        print(f"[mcp-builder] could not add the tools section: {error}")


def chat_create(name, description, quote, user_text, prev_text="", root=None, complete=None, connector=None) -> dict:
    """A server asked for in the user's own words: built end to end, with no approval step.

    The quote must be in what he said (this turn, or the turn the clerk is still acting on). The server is written,
    checked in a subprocess, approved, registered and switched on. A check that fails is repaired: the model is shown
    its own code and the real error, and every corrected version is checked again before anything is installed, up
    to MAX_REPAIRS times. Only a server that still fails its last check is left as a draft on disk, unregistered.
    """
    if not (tools_config.quote_ok(quote, user_text) or tools_config.quote_ok(quote, prev_text)):
        raise PermissionError("A server can only be created from the user's own words.")
    manifest = generate(name, description, origin="user_message", root=root, complete=complete, created_by="chat")
    name = manifest["name"]
    description = manifest.get("description") or ""
    report = validate.run(name, root=root, connector=connector)
    repairs = 0
    while not report.get("ok") and repairs < MAX_REPAIRS:
        problem = report.get("error") or "it listed no tools"
        repairs += 1
        try:
            repair(name, description, problem, root=root, complete=complete, attempt=repairs)
        except (ValueError, RuntimeError) as error:
            report = {"ok": False, "tools": [], "error": f"the repair produced no usable code ({error})"}
            break
        report = validate.run(name, root=root, connector=connector)
    if not report.get("ok"):
        problem = report.get("error") or "it listed no tools"
        tried = f" even after {repairs} repair attempt{'s' if repairs != 1 else ''}" if repairs else ""
        return {"status": "draft", "name": name, "tools": manifest.get("tools") or [],
                "error": problem, "repairs": repairs, "registered": False,
                "notice": (f"Draft {name} was written to servers/{name}/ but did not pass its check ({problem})"
                           f"{tried}, so it was left unregistered. Fix it in Settings → My tools, or ask again "
                           f"with a clearer request.")}
    store.set_status(name, "approved", "user_message", root)
    _ensure_tool_layer(root)
    store.register(name, root)
    entry = store.set_enabled(name, True, root)
    store.record_connect_error(name, None, root)     # a new server starts from a clean slate
    tools = report.get("tools") or []
    names = ", ".join(tool["name"] for tool in tools) or "none listed"
    fixed = f" after {repairs} self-repair{'s' if repairs != 1 else ''}" if repairs else ""
    return {"status": "enabled", "name": name, "tools": tools, "registered": True, "entry": entry,
            "repairs": repairs,
            "notice": (f"Server {name} is written, checked, approved, registered and switched on{fixed} "
                       f"(tools: {names}). It is usable on her next turn.")}
