"""The app's port: 4228, or the next free one when another program holds it."""

import os
import socket
from pathlib import Path

import httpx

from core.paths import PORT
from core.settings import SettingsStore

LAST_PORT = 4237


def port_free(port: int) -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # as the app binds it (hearthside.py): a port left a moment ago is free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def is_hearthside(port: int) -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0, trust_env=False).json().get("app") == "hearthside"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def find_port(saved: int = PORT) -> int:
    """The saved port, else the first free one up to LAST_PORT. 0: none is free. A port Hearthside itself holds is
    returned as it is: the caller says it is already running rather than start a second one on the same data."""
    if port_free(saved) or is_hearthside(saved):
        return saved
    return next((p for p in range(PORT, LAST_PORT + 1) if p != saved and port_free(p)), 0)


def save_port(data_dir: Path, port: int) -> None:
    store = SettingsStore(Path(data_dir) / "settings.json")
    if store.value.port != port:
        store.update({"port": port})
