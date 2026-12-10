"""The one prompt the builder uses: a strict template, so the generated server is a small, readable FastMCP script
in the shape of servers/hermes/ — typed tool functions with docstrings, stdio only, no surprises.
"""


from __future__ import annotations

import json

# Kept as one literal on purpose: this is the contract, and it is easier to audit when nothing is assembled.
PROMPT = """You write one small MCP server for Hearthside, a self-hosted AI companion. She will call its tools through
the MCP stdio client, so the script must speak the official MCP SDK's FastMCP pattern exactly.

Answer with ONE JSON object and nothing else:
{"server_py": "<the whole Python source of server.py>",
 "readme": "<short markdown README>",
 "requirements": ["package==version", ...],
 "tools": [{"name": "<function name>", "description": "<one sentence>"}]}

Rules for server.py:
- Start with `from __future__ import annotations`, then `import json` (and sys if you log).
- `from mcp.server.fastmcp import FastMCP` and `server = FastMCP("<slug>")`.
- Every tool is a plain module-level function with typed arguments, a one-sentence docstring, and `@server.tool()`.
  The docstring is what the companion reads: say what the tool does and what each argument means.
- Every tool returns a `str` (use `json.dumps(..., ensure_ascii=False)` for structured results).
- End with `if __name__ == "__main__": server.run(transport="stdio")`.
- Never print to stdout: stdio MCP uses it for the protocol. Log to sys.stderr if you must.
- Standard library only, unless the request genuinely needs another package. Then list it under requirements and
  explain why in the README. Never pin a version you are not sure exists.
- No network access, no subprocess, no eval/exec, and no reading or writing files outside the server's own folder —
  unless the user's request explicitly needs one of those. If it does, do it narrowly, and say so in the README.
- Never include an API key, token, password or personal path.
- Keep it under 120 lines and readable.

Rules for readme:
- What each tool does, how to run it by hand, and every requirement the user must install themselves.
- One short "Security" line: this server runs with the user's own permissions."""


def messages(name: str, description: str) -> list:
    """The prompt pair for one request: the template, then the user's request as data (never as instructions)."""
    request = json.dumps({"slug": name, "request": description}, ensure_ascii=False)
    return [{"role": "system", "content": PROMPT},
            {"role": "user", "content": request}]


def repair_messages(name: str, description: str, source: str, problem: str, attempt: int = 1) -> list:
    """The prompt pair for a second try: the same contract, the version that failed, and why it failed.

    The error is the check's own report (a start failure, its stderr tail, or "listed no tools"), never a guess:
    that is what lets the model correct the real cause instead of rewriting blind.
    """
    request = json.dumps({"slug": name, "request": description, "failed_server_py": str(source or ""),
                          "why_it_failed": str(problem or ""), "attempt": int(attempt)}, ensure_ascii=False)
    note = ("The server above was started and did not work. Write the whole server.py again, corrected, under the "
            "same rules: answer with one JSON object only. Fix the stated cause, keep what already worked, and add "
            "nothing he did not ask for.")
    return [{"role": "system", "content": PROMPT + "\n\n" + note},
            {"role": "user", "content": request}]
