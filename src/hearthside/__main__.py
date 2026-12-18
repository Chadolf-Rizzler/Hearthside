import logging
import os
from pathlib import Path

import uvicorn

from .app import create_app
from .content import Content


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("HEARTHSIDE_PORT", "8765"))
    content = Content(Path(os.environ.get("HEARTHSIDE_CONTENT", "content")))
    data_dir = Path(os.environ.get("HEARTHSIDE_DATA", "data"))
    uvicorn.run(create_app(content, port, data_dir), host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
