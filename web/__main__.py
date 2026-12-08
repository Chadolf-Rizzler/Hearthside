"""Hearthside's speech gateway (`python -m web`): the one FastAPI app her pages, her brain and her voice meet on.
web/app.py holds the app and its mounts; the routes are spread over the other modules of this package."""
from hearthside import config as environment
from hearthside.config import logger
from voice import asr
# Imported for its side effect: the module registers the speech websocket. The re-export spelling
# (`as` itself) says so to the linter.
from voice.dialog import DialogSession as DialogSession
from web import avatar, control, pages, status
from web.app import app


# Route order only matters where two routes could match the same request: it follows the order the gateway
# was written in.
for _routes in (pages, asr, control, status, avatar):
    app.include_router(_routes.router)


if __name__ == "__main__":
    import uvicorn

    host = environment.get("HOST", "127.0.0.1")
    port = int(environment.get("PORT", "53000"))   # her speech port
    logger.info(f"Starting server on {host}:{port}")
    uvicorn.run(app, host=host, port=port)
