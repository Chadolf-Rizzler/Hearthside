"""Hearthside's MCP server builder: describe a small tool, review the generated FastMCP script, approve it.

The logic lives in servers_builder/; this module is only the brain's routes, each behind the same
X-Hearthside-Action header guard as the tool layer and Text her. The origin passed to the service is always "ui":
nothing that arrived as content (a tool result, a web page, an email, a Hermes report) can reach these routes.
"""


from __future__ import annotations

from servers_builder import service


def _action_request(request, action):
    """The one guard every write route uses: the Hearthside page's header, and a JSON object."""
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def register_builder(ctx):
    """Register the status route and the six actions on the brain app, and expose the chat draft hook."""
    app, request, jsonify = ctx.app, ctx.request, ctx.jsonify
    service.install(ctx)
    ctx.mcp_builder_draft = service.chat_draft

    def act(action, handler):
        """Run one guarded action: the header check, then the service call, each failure its own status."""
        try:
            value = _action_request(request, action)
            return jsonify(handler(value))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400
        except RuntimeError as error:
            return jsonify({"ok": False, "error": str(error)}), 502

    def done(manifest):
        return {"ok": True, "manifest": manifest, "status": service.status_payload(service.current_root())}

    @app.route("/api/mcp-builder", methods=["GET"])
    def mcp_builder_status():
        return jsonify(service.status_payload(service.current_root()))

    @app.route("/api/mcp-builder/generate", methods=["POST"])
    def mcp_builder_generate():
        return act("mcp-builder-generate",
                   lambda value: done(service.generate(value.get("name"), value.get("description"), origin="ui",
                                                       root=service.current_root())))

    @app.route("/api/mcp-builder/save", methods=["POST"])
    def mcp_builder_save():
        return act("mcp-builder-save",
                   lambda value: done(service.save(value.get("name"), value.get("files"), origin="ui",
                                                   root=service.current_root())))

    @app.route("/api/mcp-builder/check", methods=["POST"])
    def mcp_builder_check():
        return act("mcp-builder-check",
                   lambda value: service.check(value.get("name"), root=service.current_root()))

    @app.route("/api/mcp-builder/approve", methods=["POST"])
    def mcp_builder_approve():
        return act("mcp-builder-approve",
                   lambda value: done(service.approve(value.get("name"), root=service.current_root())))

    @app.route("/api/mcp-builder/disable", methods=["POST"])
    def mcp_builder_disable():
        return act("mcp-builder-disable",
                   lambda value: done(service.disable(value.get("name"), root=service.current_root())))

    @app.route("/api/mcp-builder/delete", methods=["POST"])
    def mcp_builder_delete():
        def remove(value):
            service.delete(value.get("name"), root=service.current_root())
            return {"ok": True, "status": service.status_payload(service.current_root())}

        return act("mcp-builder-delete", remove)

    print("[mcp-builder] My tools routes installed (drafts only until the Setup page approves them)")
