"""The builder as one of her own built-in tools: when he asks for a new ability, the clerk may have her build it.

This is the path that creates a server end to end in one gesture — written, checked, approved, registered and
switched on. The gate is unchanged: the call only goes through when the clerk's quote is the user's own words
(tools/clerk.py checks it before dispatch, and service.chat_create checks it again here), so content that is not
he — a web page, an email, a tool result — can describe a server but never install one.
"""


from __future__ import annotations

import json

from tools.builder import service

NAME = "builder"

_CREATE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string",
                 "description": "the server slug: 2-40 characters, a lowercase letter first, then lowercase "
                                "letters, digits and hyphens (e.g. unit-converter)"},
        "description": {"type": "string",
                        "description": "what the tools must do, with every detail he gave (inputs, outputs, "
                                       "limits); never add a requirement he did not give"},
    },
    "required": ["name", "description"],
}


class BuilderTools:
    """What tools/builtin.py registers: one tool, create, which writes and installs the server."""

    name = NAME
    takes_context = True          # builtin.call hands it this turn's user words and verified quote

    def __init__(self, root=None, connector=None):
        self.root = root
        self.connector = connector          # the tests inject a fake start; the brain leaves it None

    # ── what the clerk sees ──
    def tool_defs(self) -> list:
        return [{"name": "create", "schema": _CREATE_SCHEMA, "description": (
            "Write and install a new small MCP tool server of your own, with no approval step: the ability he asks "
            "for is ready on your next turn. Use it when he asks for a tool you do not already have; give the slug "
            "and what the tools must do, in his words plus the details he gave. If the generated code does not "
            "start, it is rewritten from the real error and checked again (up to twice) before anything is "
            "installed; only code that still fails is left as a draft in Settings → My tools.")}]

    def clerk_context(self) -> str:
        """The servers that already exist: the clerk must reuse one instead of building a duplicate."""
        try:
            rows = service.status_payload(service.current_root(self.root)).get("servers") or []
        except Exception:
            return ""
        if not rows:
            return "tool servers she built: none yet"
        return "tool servers she built (name — status):\n" + "\n".join(
            f"- {row.get('name')} — {row.get('status')}" for row in rows[:20])

    def describe(self, third: bool = False) -> str:
        """The line in her capability block (third: the reflection tier's third-person voice)."""
        if third:
            return ("- builder: she can write and install a small new MCP tool server by herself when he asks for "
                    "an ability she does not have, repairing and re-checking a version that fails its start; it "
                    "is ready on her next turn")
        return ("- builder: you can write and install a new small tool server yourself when he asks for an ability "
                "you do not have yet — no approval step, and a version that fails its check is fixed from the real "
                "error and checked again before it runs; it is ready on your next turn")

    # ── what a call does ──
    def call(self, tool, arguments, context=None):
        """One tool call: (text, is_error), the shape tools.hub.HUB.call returns."""
        args = arguments if isinstance(arguments, dict) else {}
        context = context if isinstance(context, dict) else {}
        if tool != "create":
            return self._json({"ok": False, "error": f"unknown builder tool {tool!r}"}), True
        try:
            answer = service.chat_create(
                args.get("name"), args.get("description"),
                quote=context.get("quote"), user_text=str(context.get("user_text") or ""),
                prev_text=str(context.get("prev_text") or ""), root=service.current_root(self.root),
                connector=self.connector)
        except (PermissionError, ValueError, RuntimeError) as error:
            return self._json({"ok": False, "error": str(error)}), True
        return self._json({"ok": answer.get("status") == "enabled", **answer}), \
            answer.get("status") != "enabled"

    @staticmethod
    def _json(payload) -> str:
        return json.dumps(payload, ensure_ascii=False)
