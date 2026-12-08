"""The entry point of her voice server."""


from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from voice.voice_server import config
from voice.voice_server.config import parse_args, setup_logging
from voice.voice_server.server import Server


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    setup_logging(args.verbose)
    for p in ("fish_dir", "speakers_dir", "checkpoint"):
        setattr(args, p, Path(getattr(args, p)).expanduser().resolve())
    server = Server(args)
    try:
        return asyncio.run(server.run())
    except KeyboardInterrupt:
        config.LOG.info("stopped")
        return 0
    finally:
        # queued requests are dropped; a synthesis already running is not waited for (daemon worker thread)
        server.pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    raise SystemExit(main())
