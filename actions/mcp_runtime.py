"""The MCP server side of the tools the companion writes (maker.py), copied next to their server.py.
Standard library only: JSON-RPC 2.0 over stdio, one message per line (initialize, tools/list,
tools/call, ping). A tool is a function marked with @tool; its result is returned as text."""

import json
import sys

TOOLS = {}


def tool(description, properties=None, required=None):
    """Marks a function as a tool. `properties`: its arguments as a JSON schema's properties."""
    def add(fn):
        props = properties or {}
        TOOLS[fn.__name__] = (fn, {"name": fn.__name__, "description": description, "inputSchema": {
            "type": "object", "properties": props, "required": list(props) if required is None else required}})
        return fn
    return add


def answer(msg):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "hearthside-made", "version": "1"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [spec for _, spec in TOOLS.values()]}
    if method == "tools/call" and params.get("name") in TOOLS:
        try:
            out = TOOLS[params["name"]][0](**(params.get("arguments") or {}))
        except Exception as e:  # the tool's own failure: an error result, the server goes on
            return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
        return {"content": [{"type": "text", "text": text}]}
    raise LookupError(f"{method} {params.get('name', '')}".strip())


def serve():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue  # a notification
        try:
            reply = {"result": answer(msg)}
        except LookupError as e:
            reply = {"error": {"code": -32601, "message": f"not found: {e}"}}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **reply}) + "\n")
        sys.stdout.flush()
