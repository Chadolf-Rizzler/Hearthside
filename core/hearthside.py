import logging
import os
import socket

import uvicorn

from routes import create_app
from content.loader import Content
from core.paths import CONTENT_DIR, DATA_DIR, PORT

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
    # The phone's private-network HTTPS proxy (Settings, General) is read once, at start.
    app = create_app(Content(CONTENT_DIR), PORT, DATA_DIR)
    # Bounded: an open page keeps its event stream alive forever, which would block the shutdown.
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, timeout_graceful_shutdown=3)
    uvicorn.Server(config).run(sockets=loopback_sockets(PORT))


if __name__ == "__main__":
    main()
