"""What the review page can tell before a server is approved: does it compile, does the AST reach for anything
risky, and does it actually start and list its tools over MCP?

This is a review aid, not a sandbox. Approved Python runs with the user's own privileges — the human reading the
code is the security boundary, and both the page and docs/MCP_BUILDER.md say so.
"""


from __future__ import annotations

import ast
import asyncio
import logging
import tempfile
import threading
import time

from servers_builder import store

logger = logging.getLogger(__name__)

# Imports and calls worth putting in front of the user. They are warnings, never a block: a calendar reader may
# legitimately need pathlib, and a tool that shells out may be exactly what the user asked for.
RISKY_IMPORTS = {
    "subprocess": "starts another program",
    "socket": "opens a network connection",
    "requests": "makes HTTP requests",
    "httpx": "makes HTTP requests",
    "urllib": "opens network connections",
    "http": "opens network connections",
    "ftplib": "opens network connections",
    "smtplib": "sends mail",
    "ctypes": "calls native code",
    "multiprocessing": "starts processes",
    "shutil": "moves or deletes files",
}
RISKY_CALLS = {"eval": "evaluates code", "exec": "runs code", "compile": "compiles code",
               "__import__": "imports a module by name"}
RISKY_ATTRS = {("os", "system"): "runs a shell command", ("os", "popen"): "runs a shell command",
               ("os", "remove"): "deletes a file", ("os", "unlink"): "deletes a file",
               ("os", "rmdir"): "deletes a directory", ("os", "rename"): "moves a file",
               ("shutil", "rmtree"): "deletes a directory", ("shutil", "copy"): "copies a file",
               ("shutil", "move"): "moves a file"}
_WRITE_MODES = ("w", "a", "x", "+")
MAX_SOURCE = 200_000


def syntax_error(source) -> str | None:
    """None when the source compiles, else the compiler's message (line included)."""
    if not isinstance(source, str) or not source.strip():
        return "the file is empty"
    if len(source) > MAX_SOURCE:
        return "the file is too large to review"
    try:
        compile(source, "server.py", "exec")
    except SyntaxError as error:
        return f"line {error.lineno}: {error.msg}"
    except ValueError as error:
        return str(error)
    return None


def _outside(value) -> bool:
    """Whether a literal path leaves the server's own folder."""
    if not isinstance(value, str) or not value:
        return False
    return value.startswith(("/", "\\")) or ":" in value[:3] or ".." in value.replace("\\", "/").split("/")


def scan(source) -> list:
    """[{line, code, text}] for risky imports and calls, in source order. Never raises on odd input."""
    if not isinstance(source, str) or not source.strip():
        return []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = []

    def warn(node, code, text):
        found.append({"line": int(getattr(node, "lineno", 0) or 0), "code": code, "text": text})

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in RISKY_IMPORTS:
                    warn(node, f"import:{root}", f"imports {root} ({RISKY_IMPORTS[root]})")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in RISKY_IMPORTS:
                warn(node, f"import:{root}", f"imports {root} ({RISKY_IMPORTS[root]})")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in RISKY_CALLS:
                warn(node, f"call:{func.id}", f"calls {func.id} ({RISKY_CALLS[func.id]})")
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                key = (func.value.id, func.attr)
                if key in RISKY_ATTRS:
                    warn(node, f"call:{key[0]}.{key[1]}", f"calls {key[0]}.{key[1]} ({RISKY_ATTRS[key]})")
        if isinstance(node, ast.Call) and node.args:
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            literals = _literals(node)
            if name == "open" or name in ("write_text", "write_bytes", "read_text", "read_bytes"):
                if any(_outside(value) for value in literals):
                    warn(node, "path:outside", f"{name}() touches a path outside its own folder")
            elif name in ("remove", "unlink", "rmtree") and any(_outside(value) for value in literals):
                warn(node, "path:outside", f"{name}() touches a path outside its own folder")
            if name == "open" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) \
                    and any(mode in str(node.args[1].value) for mode in _WRITE_MODES):
                if any(_outside(value) for value in literals):
                    warn(node, "path:write", "opens a file outside its own folder for writing")
    unique = {(item["line"], item["code"], item["text"]): item for item in found}
    return [unique[key] for key in sorted(unique)]


def _literals(node) -> list:
    out = []
    for arg in list(getattr(node, "args", []) or []):
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.append(arg.value)
        elif isinstance(arg, ast.BinOp):
            out.extend(value.value for value in ast.walk(arg)
                       if isinstance(value, ast.Constant) and isinstance(value.value, str))
    return out


def _list_tools(spec, timeout) -> list:
    """Start the server with the command/cwd/env the hub will use, and list its tools over MCP (blocking).

    The child's stderr goes to a temporary file: when it dies at startup, that output (redacted) is the report."""
    async def go(errlog):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        kwargs = dict(command=spec["command"], args=list(spec.get("args") or []), env=spec.get("env"))
        try:
            params = StdioServerParameters(cwd=spec.get("cwd"), **kwargs)
        except TypeError:                 # an SDK without a cwd field
            params = StdioServerParameters(**kwargs)
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listing = await session.list_tools()
                return [{"name": tool.name, "description": (getattr(tool, "description", "") or "")[:300]}
                        for tool in (listing.tools or [])]
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errlog:
        try:
            return asyncio.run(asyncio.wait_for(go(errlog), timeout))
        except BaseException as error:
            tail = store.child_output(errlog)
            message = f"{error}"
            raise RuntimeError(f"{message} — stderr: {tail}" if tail else message) from None


def run(name, root=None, connector=None, timeout=20.0) -> dict:
    """Check one server folder: syntax, AST warnings, then start it and list its tools.

    `connector(script, cwd, timeout) -> tools` is injectable so the tests never spawn a real server."""
    folder = store.folder_for(name, root)
    script = folder / "server.py"
    try:
        source = script.read_text("utf-8")
    except OSError as error:
        return {"ok": False, "syntax": f"cannot read server.py: {error}", "warnings": [], "tools": [],
                "error": f"cannot read server.py: {error}", "checked_at": time.time()}
    problem = syntax_error(source)
    warnings = scan(source)
    if problem:
        return {"ok": False, "syntax": problem, "warnings": warnings, "tools": [],
                "error": f"syntax: {problem}", "checked_at": time.time()}
    call = connector or (lambda path, cwd, seconds: _list_tools(store.launch_spec(name, root), seconds))
    box = {}

    def worker():
        try:
            box["tools"] = call(script, folder, timeout)
        except BaseException as error:      # the server crashed, hung, or refused to speak MCP
            box["error"] = f"{type(error).__name__}: {store.redact(str(error))[:1200]}"

    thread = threading.Thread(target=worker, daemon=True, name=f"hearthside-check-{name}")
    thread.start()
    thread.join(timeout + 5)
    if thread.is_alive():
        box["error"] = f"it did not answer within {int(timeout)} s"
    tools = box.get("tools") or []
    error = box.get("error")
    if error:
        logger.warning("My tools: %s did not pass its check: %s", name, store.redact(error)[:1200])
    return {"ok": not error and bool(tools), "syntax": None, "warnings": warnings, "tools": tools,
            "error": error or (None if tools else "the server started but listed no tools"),
            "checked_at": time.time()}
