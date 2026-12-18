import logging
import os
import socket
from pathlib import Path

import uvicorn

from .routes import create_app
from .content.loader import Content

log = logging.getLogger("hearthside")


def loopback_sockets(port: int) -> list[socket.socket]:
    """127.0.0.1 and ::1 only, never a wildcard address: the app must not be reachable from the network.
    No IPv6 on this machine is not an error: IPv4 alone is used."""
    sockets = []
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            log.info("no %s support, skipping %s", family.name, host)
            continue
        try:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((host, port))
            sockets.append(s)
        except OSError as e:
            s.close()
            if family == socket.AF_INET:
                raise
            log.info("cannot listen on [%s]:%d (%s), IPv4 only", host, port, e.strerror)
    return sockets


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("HEARTHSIDE_PORT", "8765"))
    content = Content(Path(os.environ.get("HEARTHSIDE_CONTENT", "user-content")))
    data_dir = Path(os.environ.get("HEARTHSIDE_DATA", "data"))
    # Bounded: an open page keeps its event stream alive forever, which would block the shutdown.
    # Host names of a private-network HTTPS proxy (e.g. `tailscale serve`), comma-separated: for the phone.
    remote = [h.strip() for h in os.environ.get("HEARTHSIDE_REMOTE", "").split(",") if h.strip()]
    config = uvicorn.Config(create_app(content, port, data_dir, remote=remote), host="127.0.0.1", port=port,
                            timeout_graceful_shutdown=3)
    uvicorn.Server(config).run(sockets=loopback_sockets(port))


if __name__ == "__main__":
    main()
