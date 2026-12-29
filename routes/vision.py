"""The webcam: a picture, a sign that the camera is still on, off, its state, and the settings' Test button."""

from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError

from channels.vision import VisionError, test
from conversation.chat import Chat
from conversation.llm import LLMError
from core.settings import SettingsStore

from routes import invalid
from routes.settings import ModelsIn, probe

MAX_IMAGE = 256 * 1024

# Headers, not a query: that would end up in the access log.
Session = Annotated[str, Header(alias="x-camera", min_length=8, max_length=64)]
Consent = Annotated[str, Header(alias="x-camera-consent", max_length=64)]


class TestIn(ModelsIn):
    model: str = Field(min_length=1, max_length=200)


def routes(chat: Chat, settings: SettingsStore) -> APIRouter:
    api = APIRouter()

    def refused(code: str, status: int) -> JSONResponse:
        return JSONResponse({"code": code}, status_code=status)

    @api.get("/api/vision")
    async def state():
        return chat.vision.state()

    @api.post("/api/vision/image")
    async def image(request: Request, session: Session, consent: Consent):
        picture = bytearray()
        async for chunk in request.stream():
            picture += chunk
            if len(picture) > MAX_IMAGE:
                return refused("too_big", 413)
        if not (picture.startswith(b"\xff\xd8\xff") and picture.endswith(b"\xff\xd9")):
            return refused("not_jpeg", 415)
        try:
            chat.vision.show(session, consent, bytes(picture))
        except VisionError as e:
            return refused(e.code, 409)
        return chat.vision.state()

    @api.post("/api/vision/presence")
    async def presence(session: Session, consent: Consent):
        """The camera is on and shows the same thing: the description stays valid, without a new call to the model."""
        try:
            chat.vision.present(session, consent)
        except VisionError as e:
            return refused(e.code, 409)
        return chat.vision.state()

    @api.post("/api/vision/off")
    async def off(session: Session):
        chat.vision.off(session)
        return chat.vision.state()

    @api.post("/api/vision/test")
    async def try_model(req: TestIn):
        try:
            role = probe(settings, req, 120.0)
            role.model = req.model
            return {"seconds": await test(chat.http, role)}
        except ValidationError as e:
            return invalid(e.errors())
        except LLMError as e:
            return JSONResponse({"code": e.code, "detail": e.detail}, status_code=502)

    return api
