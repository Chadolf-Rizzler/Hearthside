"""Where a request may come from: her own pages, and no other site. Every write asks here first (Origin and Host),
because any site can post to 127.0.0.1 or rebind a domain to it; `.ts.net` hosts (Tailscale) are hers."""


from __future__ import annotations

import json
from pathlib import Path

from flask import jsonify, request


WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
# routes that read her own files and settings: a page from another origin may not read them either
PRIVATE_PREFIXES = ("/api/tools", "/api/persona")
LOCAL_NAMES = ("localhost", "127.0.0.1", "::1", "[::1]")
TAILNET_SUFFIX = ".ts.net"
DEFAULT_PORTS = {"chat_port": 53000, "brain_port": 5202}


def _port(root, key):
    """settings.json's port, or the default the setup writes when the file is absent or unreadable."""
    try:
        value = json.loads((Path(root) / "config" / "settings.json").read_text("utf-8-sig")).get(key)
        return int(value or DEFAULT_PORTS[key])
    except (OSError, ValueError, TypeError, AttributeError):
        return DEFAULT_PORTS[key]


def allowed_origins(root):
    """Her own pages: settings.json's chat_port and brain_port on localhost and 127.0.0.1."""
    ports = {_port(root, key) for key in DEFAULT_PORTS}
    return frozenset(f"http://{name}:{port}" for name in ("localhost", "127.0.0.1") for port in ports)


def _hostname(host):
    """The name of a Host header: no port, and an IPv6 literal with its brackets."""
    name = str(host or "").strip().lower()
    if name.startswith("["):
        return name.split("]", 1)[0] + "]"
    return name.rsplit(":", 1)[0]


def allowed_host(host):
    """One of her names: a local one, or this machine's name on the tailnet (Tailscale Serve passes it)."""
    name = _hostname(host)
    return bool(name) and (name in LOCAL_NAMES or name.endswith(TAILNET_SUFFIX))


def allowed_origin(origin, *, host, scheme, root):
    """The one origin rule: the page that asked, from its own address, or no browser at all (a request
    without an Origin is a program; her action header still gates every control it may send)."""
    if not origin:
        return True
    return str(origin).lower() in allowed_origins(root) or origin == f"{scheme}://{host}"


def refusal(method, path, *, origin, host, scheme, root):
    """Why this request is refused ("" when it may go on)."""
    verb = str(method or "").upper()
    if verb not in WRITE_METHODS and not str(path or "").startswith(PRIVATE_PREFIXES):
        return ""
    if not allowed_host(host):
        return f"{host} is not one of her addresses (localhost, 127.0.0.1 or this machine's tailnet name)."
    if not allowed_origin(origin, host=host, scheme=scheme, root=root):
        return "This action must come from her own page."
    return ""


# ── The brain's one write guard: her own page, and no other site.
def install(app, root):
    """Refuse (403) every write from another origin, and every request whose Host is not one of her names."""

    @app.before_request
    def _guard():
        reason = refusal(request.method, request.path, origin=request.headers.get("Origin"),
                                 host=request.host, scheme=request.scheme, root=root)
        if reason:
            return jsonify({"ok": False, "error": reason}), 403
        return None
