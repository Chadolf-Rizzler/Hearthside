"""The tool layer's routes: its state, the saved config, a job's stop or answer, all from the brain's context."""


from __future__ import annotations

import re

from tools import clerk
from tools import config
from tools import hub
from tools import jobs
from tools.config import SECTION, _AUTOSTART, _DIALOGUE, _HEALTH, _JOBS, _LOG, _RELAY_QUEUE


def _public_job(job: dict) -> dict:
    return {k: job.get(k) for k in ("server", "job", "task", "state", "step", "pending", "started", "updated",
                                    "result", "error", "turn_id")}


def _status_payload():
    cfg = config._config()
    servers = {}
    for name, scfg in (cfg.get("mcpServers") or {}).items():
        if not isinstance(scfg, dict):
            continue
        discovered = hub.HUB.tools.get(name, [])
        tools = [{"name": tool["name"], "description": tool.get("description") or ""} for tool in discovered]
        servers[name] = {
            "transport": "http" if scfg.get("url") else "stdio",
            "target": scfg.get("url") or " ".join([str(scfg.get("command") or "")] + [str(a) for a in (scfg.get("args") or [])]),
            "enabled": bool(scfg.get("enabled")),
            "connected": bool(hub.HUB.status.get(name, {}).get("connected")),
            "error": hub.HUB.status.get(name, {}).get("error"),
            "health": _HEALTH.get(name),   # agent servers only: {ok, reason, detail, version, at}
            "autostart": ({k: v for k, v in hub.autostart_config(scfg).items() if k != "env"}
                          if hub.autostart_config(scfg) else None),
            "kind": "agent" if hub.is_agent_server(scfg, discovered) else "mcp",
            "persona_note": str(scfg.get("persona_note") or ""),
            "tools": tools,
        }
    jobs = sorted((_public_job(j) for j in _JOBS.values()), key=lambda j: j["started"] or 0)
    # "config" is the raw file set (settings.json → tools plus mcp_servers.json): the page's raw editor and
    # every save are built from it, so the fields the cards do not show (env, cwd, headers) survive a click.
    return {"ok": True, "enabled": bool(cfg.get("enabled")), "clerk_role": cfg.get("clerk_role") or "surface",
            "limits": cfg.get("limits") or {}, "servers": servers, "config": cfg,
            "dialogue": list(_DIALOGUE)[-80:],
            "jobs": jobs[-20:], "relay_queue": len(_RELAY_QUEUE), "log": list(_LOG)[-50:]}


def register_tools(ctx):
    """Register the clerk, the capability block and the /api/tools* routes on the brain app."""
    config._ctx = ctx
    ctx.tools_after_turn = clerk.after_turn
    ctx.tools_capabilities = clerk.capability_block

    app, request, jsonify = ctx.app, ctx.request, ctx.jsonify
    _install_status(app, jsonify)
    _install_config(app, request, jsonify)
    _install_agent_routes(app, request, jsonify)
    _install_job(app, request, jsonify)
    hub._ensure_health_thread()
    print("[tools] MCP tool layer installed "
          f"(config: settings.json '{SECTION}', enabled={config._config().get('enabled')}, clerk_role={config._config().get('clerk_role')})")


def _clean_config(doc):
    """The parts of a submitted config document the layer keeps, validated (a ValueError says what is wrong)."""
    clerk_role = doc.get("clerk_role") if doc.get("clerk_role") in ("surface", "deep", "reflection", "memory_write") else "surface"
    clean = {"enabled": bool(doc.get("enabled")), "clerk_role": clerk_role,
             "limits": doc.get("limits") if isinstance(doc.get("limits"), dict) else {},
             "mcpServers": {}}
    servers = doc.get("mcpServers")
    if isinstance(servers, dict):
        for name, scfg in servers.items():
            clean["mcpServers"][name] = _server_entry(name, scfg)
    return clean


def _server_entry(name, scfg):
    """One server entry as it is saved: what it needs to start again, and nothing it did not send."""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) or not isinstance(scfg, dict):
        raise ValueError(f"Invalid server entry: {name!r}")
    entry = {"enabled": bool(scfg.get("enabled"))}
    if scfg.get("url"):
        entry["url"] = str(scfg["url"])
        if isinstance(scfg.get("headers"), dict):
            entry["headers"] = {str(k): str(v) for k, v in scfg["headers"].items()}
    else:
        if not scfg.get("command"):
            raise ValueError(f"Server {name!r} needs a command or url.")
        entry["command"] = str(scfg["command"])
        entry["args"] = [str(a) for a in (scfg.get("args") or [])]
        if isinstance(scfg.get("env"), dict):
            entry["env"] = {str(k): str(v) for k, v in scfg["env"].items()}
        if scfg.get("cwd"):
            entry["cwd"] = str(scfg["cwd"])
    if scfg.get("kind") in ("agent", "mcp"):
        entry["kind"] = scfg["kind"]
    auto = scfg.get("autostart")
    if isinstance(auto, dict) and str(auto.get("command") or "").strip():
        entry["autostart"] = {"command": str(auto["command"]).strip(),
                              "args": [str(a) for a in (auto.get("args") or [])]}
        if auto.get("cwd"):
            entry["autostart"]["cwd"] = str(auto["cwd"])
        if isinstance(auto.get("env"), dict):
            entry["autostart"]["env"] = {str(k): str(v) for k, v in auto["env"].items()}
    elif isinstance(auto, str) and auto.strip():
        entry["autostart"] = auto.strip()
    note = scfg.get("persona_note")
    if isinstance(note, str) and note.strip():
        entry["persona_note"] = note.strip()[:600]
    return entry


def _action_request(request, action):
    """The one guard every write route uses: the header the Hearthside page sends, and a JSON object."""
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def _install_status(app, jsonify):
    @app.route("/api/tools", methods=["GET"])
    def tools_status():
        return jsonify(_status_payload())


def _install_config(app, request, jsonify):
    @app.route("/api/tools/config", methods=["POST"])
    def tools_config():
        try:
            value = _action_request(request, "tools-config")
            doc = value.get("config")
            if not isinstance(doc, dict):
                raise ValueError("Send {config: {...}} with the full document (settings.json → tools plus "
                                 "mcp_servers.json).")
            clean = _clean_config(doc)
            config._save_config(clean)
            # drop connections of servers that were removed or disabled
            for name in list(hub.HUB.status):
                scfg = clean["mcpServers"].get(name)
                if scfg is None or not scfg.get("enabled"):
                    hub.HUB.disconnect(name)
                    hub.HUB.tools.pop(name, None)
            hub._connect_fail_until.clear()
            _AUTOSTART.clear()
            hub._kick_health()
            return jsonify(_status_payload())
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400


def _install_agent_routes(app, request, jsonify):
    @app.route("/api/tools/start", methods=["POST"])
    def tools_start():
        """Start an agent's own process now (config `autostart`)."""
        try:
            value = _action_request(request, "tools-start")
            name = value.get("server")
            scfg = (config._config().get("mcpServers") or {}).get(name)
            if not isinstance(scfg, dict):
                raise ValueError("Unknown server.")
            if not scfg.get("enabled"):
                raise ValueError("Enable the server first.")
            if hub.autostart_config(scfg) is None:
                raise ValueError("No start command configured for this server (autostart).")
            hub.HUB.ensure_connected(name, scfg)
            rec = hub.start_agent(name, scfg, force=True)
            hub._kick_health()
            return jsonify({"ok": True, "server": name, "health": _HEALTH.get(name),
                            "started": bool(rec and rec.get("proc") is not None)})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400
        except RuntimeError as error:
            return jsonify({"ok": False, "error": str(error)}), 502


    @app.route("/api/tools/test", methods=["POST"])
    def tools_test():
        try:
            value = _action_request(request, "tools-test")
            name = value.get("server")
            cfg = config._config()
            scfg = (cfg.get("mcpServers") or {}).get(name)
            if not isinstance(scfg, dict):
                raise ValueError("Unknown server.")
            tools = hub.HUB.connect(name, scfg)
            hub._connect_fail_until.pop(name, None)
            probe = hub.probe_health(name, scfg, force=True)
            return jsonify({"ok": True, "server": name, "kind": "agent" if hub.is_agent_server(scfg, tools) else "mcp",
                            "health": probe,
                            "tools": [{"name": t["name"], "description": t.get("description") or ""} for t in tools]})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400
        except RuntimeError as error:
            return jsonify({"ok": False, "error": str(error)}), 502


def _install_job(app, request, jsonify):
    @app.route("/api/tools/job", methods=["POST"])
    def tools_job():
        """{server, job, action: stop|answer, text?} — stop a job or answer its question from her pages."""
        try:
            value = _action_request(request, "tools-job")
            job = jobs._find_job(str(value.get("job") or ""), str(value.get("server") or "") or None)
            if job is None:
                raise ValueError("Unknown job.")
            action = value.get("action")
            if action == "stop":
                text, ok = jobs._job_control(job, "stop", {"job": job["job"]}, job.get("turn_id", ""), quote="Use page")
            elif action == "answer":
                answer = str(value.get("text") or "").strip()
                if not answer:
                    raise ValueError("Give the answer text.")
                text, ok = jobs._job_control(job, "answer", {"job": job["job"], "text": answer}, job.get("turn_id", ""), quote="Use page")
            else:
                raise ValueError("action must be stop or answer.")
            return jsonify({"ok": ok, "result": text[:500], "job": _public_job(job)})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400
