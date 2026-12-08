"""Hermes's MCP tools: ask / status / answer / stop, plus health (is Hermes up?)."""


from __future__ import annotations

import argparse
import json
import sys
import time

from mcp.server.fastmcp import FastMCP

from hearthside.config import HERMES
from servers.hermes.adapter import HermesAdapter
from servers.hermes.bridge import JobStore


def _dump(doc) -> str:
    return json.dumps(doc, ensure_ascii=False)


def _ask_tool(server, store, adapter, settle_s):
    @server.tool()
    def ask(task: str, context: str = "") -> str:
        """Hand a task to {label} (read mail, write a draft, look things up, watch the screen, order online…); task: say
        what needs doing in a sentence or two, plain language; context: background. Returns a job id — follow it with status."""
        job = store.start(adapter, task.strip(), (context or "").strip())
        deadline = time.time() + settle_s
        while time.time() < deadline and not job.terminal and job.pending is None:
            time.sleep(0.1)
        return _dump(job.snapshot())
    return ask


def _status_tool(server, store):
    @server.tool()
    def status(job: str = "", cursor: int = 0) -> str:
        """Progress of a job: state (running / waiting_approval / waiting_question / done / failed / stopped), step,
        events (new after cursor), pending (what the user must answer/approve), result (the report). Empty job: list them."""
        if not job:
            return _dump({"jobs": [j.brief() for j in store.all()]})
        found = store.get(job)
        if found is None:
            return _dump({"error": f"unknown job {job!r}"})
        return _dump(found.snapshot(int(cursor or 0)))
    return status


def _answer_tool(server, store, adapter):
    @server.tool()
    def answer(job: str, text: str = "", approval_id: str = "", approved: bool = True) -> str:
        """Answer {label}: when it waits for approval, use approved=true/false (only once the user has clearly agreed);
        when it waits for information, answer with text; a finished job continues the same conversation as a follow-up."""
        found = store.get(job)
        if found is None:
            return _dump({"error": f"unknown job {job!r}"})
        try:
            outcome = adapter.answer(found, text=text or "", approval_id=approval_id or "", approved=bool(approved))
        except Exception as error:
            return _dump({"error": f"{type(error).__name__}: {str(error)[:300]}", **found.snapshot()})
        return _dump({"outcome": outcome, **found.snapshot()})
    return answer


def _stop_tool(server, store, adapter):
    @server.tool()
    def stop(job: str) -> str:
        """Stop a job that is still running."""
        found = store.get(job)
        if found is None:
            return _dump({"error": f"unknown job {job!r}"})
        try:
            outcome = adapter.stop(found)
        except Exception as error:
            return _dump({"error": f"{type(error).__name__}: {str(error)[:300]}", **found.snapshot()})
        return _dump({"outcome": outcome, **found.snapshot()})
    return stop


def _health_tool(server, adapter):
    @server.tool()
    def health() -> str:
        """Whether {label} itself is up: is its program running, is the key right (ok / reason / detail).
        Starts no job; the system calls it periodically, so there is no need to call it yourself."""
        started = time.time()
        try:
            doc = adapter.health()
        except Exception as error:
            doc = {"ok": False, "reason": "error", "detail": f"{type(error).__name__}: {str(error)[:200]}"}
        doc = dict(doc or {})
        doc.setdefault("ok", False)
        doc.setdefault("reason", "ok" if doc["ok"] else "error")
        doc["agent"] = adapter.name
        doc["ms"] = int((time.time() - started) * 1000)
        return _dump(doc)
    return health


def _describe(server, label, tools):
    """FastMCP takes the docstring as the description; fill in the agent's name."""
    for tool in tools:
        try:
            registered = server._tool_manager.get_tool(tool.__name__)
            registered.description = (registered.description or "").replace("{label}", label)
        except AttributeError:      # an SDK that keeps its descriptions elsewhere
            pass


def build_server(adapter, store: JobStore | None = None, settle_s: float = 1.5) -> FastMCP:
    store = store or JobStore()
    server = FastMCP(f"hearthside-{adapter.name}")
    tools = [_ask_tool(server, store, adapter, settle_s), _status_tool(server, store),
             _answer_tool(server, store, adapter), _stop_tool(server, store, adapter),
             _health_tool(server, adapter)]
    _describe(server, adapter.name, tools)
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="servers.hermes",
                                     description="Expose Hermes to Hearthside as MCP tools.")
    parser.add_argument("agent", nargs="?", default=HERMES, choices=[HERMES],
                        help="the one agent this bridge talks to (hermes)")
    parser.add_argument("--settle", type=float, default=1.5,
                        help="seconds `ask` waits for an immediate failure before returning (default 1.5)")
    parser.add_argument("--timeout", type=float, default=900.0,
                        help="seconds a job may run before it is marked failed (default 900)")
    args = parser.parse_args(argv)
    adapter = HermesAdapter(timeout_s=args.timeout)
    print(f"[hermes] bridge → {adapter.base}", file=sys.stderr, flush=True)
    build_server(adapter, settle_s=args.settle).run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
