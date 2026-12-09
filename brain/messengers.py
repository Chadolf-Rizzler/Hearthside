"""The Text her channel on the brain: the config the page saves, its live status, a test message, and the one
proactive hook a reflection-initiated turn may use. Nothing here runs a Telegram call itself: the messenger
service owns the bot, and the service's own status is what the page and `hearthside check` read.
"""


from __future__ import annotations

import threading

import requests as http_requests

from messengers import config as messenger_config
from messengers.text import reply_text

TIMEOUT_S = 3.0


def _service_url():
    return f"http://127.0.0.1:{messenger_config.service_port()}"


def _call(method, path, payload=None):
    """(answer, error): one call to the local messenger service; its URL holds no secret."""
    try:
        response = http_requests.request(method, _service_url() + path, json=payload, timeout=TIMEOUT_S)
    except Exception as error:
        return None, f"the messenger service is not answering ({type(error).__name__})"
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return None, f"the messenger service answered HTTP {response.status_code}"
    return body, ""


def _status():
    """The page's whole view: the saved config (never the token), and the running service's own report."""
    doc = messenger_config.current()
    view = messenger_config.public(doc)
    service, error = _call("GET", "/status")
    return {"ok": True, "enabled": view["enabled"], "telegram": view["telegram"],
            "token_set": view["token_set"],
            "service": service or {"ok": False, "running": False, "error": error}}


def _action_request(request, action):
    """The same guard every write route uses: her page's header, and a JSON object."""
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def _notify_proactive(turn_id, deep_parsed):
    """Forward one of her quiet remarks to the chat channel; the adapter applies quiet hours and the daily cap."""
    doc = messenger_config.current()
    if not messenger_config.channel_enabled(doc) or not (doc.get("telegram") or {}).get("proactive"):
        return False
    text = reply_text("", (deep_parsed or {}).get("speech") or "")
    if not text:
        return False
    threading.Thread(target=_call, args=("POST", "/proactive", {"text": text}),
                     daemon=True, name="messengers-proactive").start()
    return True


def _notify(text, reason=""):
    """One line he asked to be told (a reminder): on the channel whenever it is enabled, past the proactive switch,
    quiet hours and the daily cap — those govern her own remarks, not what he asked for. False when it did not go.
    """
    doc = messenger_config.current()
    line = str(text or "").strip()
    if not messenger_config.channel_enabled(doc) or not line:
        return False
    answer, _error = _call("POST", "/notify", {"text": line[:4000], "reason": str(reason or "")[:40]})
    return bool(isinstance(answer, dict) and answer.get("sent"))


def register_messengers(ctx):
    """Register /api/messengers* on the brain app, the proactive hook and the explicit notify path."""
    app, request, jsonify = ctx.app, ctx.request, ctx.jsonify
    ctx.notify_proactive = _notify_proactive
    ctx.notify = _notify

    @app.route("/api/messengers", methods=["GET"])
    def messengers_status():
        return jsonify(_status())

    @app.route("/api/messengers/config", methods=["POST"])
    def messengers_config():
        try:
            value = _action_request(request, "messengers-config")
            doc = value.get("config")
            if not isinstance(doc, dict):
                raise ValueError("Send {config: {...}} with the messengers document.")
            token = value.get("token") if isinstance(value.get("token"), str) else None
            messenger_config.save(doc, token)
            return jsonify(_status())
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    @app.route("/api/messengers/test", methods=["POST"])
    def messengers_test():
        try:
            value = _action_request(request, "messengers-test")
            chat_id = value.get("chat_id")
            answer, error = _call("POST", "/test", {"chat_id": chat_id} if chat_id else {})
            if answer is None:
                return jsonify({"ok": False,
                                "error": f"{error} — start the stack with Text her enabled, then try again."}), 502
            return jsonify(answer)
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    print("[messengers] Text her routes installed (Telegram; the token lives in settings.json, never in a reply)")
