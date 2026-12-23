"""MCP tool servers, the ones the companion wrote (approved here), the external Hermes agent, and Home Assistant."""

import secrets
import shlex
from typing import Annotated

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool, StringConstraints, ValidationError

from conversation.chat import Chat
from content.schemas import Strict
from actions.hermes import HermesError
from actions.home import modes
from actions.maker import MakerError
from core.settings import HomeEntity, SettingsStore, ToolServer

from routes import invalid

class ToolIn(Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    command: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8192)]
    env: dict[str, Annotated[str, StringConstraints(max_length=4096)]] | None = Field(None, max_length=50)  # None: keep
    enabled: bool = True
    isolated: bool = True
    off: list[Annotated[str, StringConstraints(max_length=200)]] = Field([], max_length=500)
    auto: list[Annotated[str, StringConstraints(max_length=200)]] = Field([], max_length=500)


class DecisionIn(Strict):
    allow: StrictBool


class HermesIn(Strict):
    enabled: bool = False
    url: str = Field("", max_length=500)
    key: str | None = Field(None, max_length=500)  # None or empty: keep the saved one (the page never has it)


class HomeIn(Strict):
    enabled: bool = False
    url: str = Field("", max_length=500)
    token: str | None = Field(None, max_length=1000)  # None or empty: keep the saved one (the page never has it)
    entities: list[HomeEntity] = Field([], max_length=50)


class AnswerIn(Strict):
    text: str = Field(min_length=1, max_length=1000)


class ApprovalIn(Strict):
    id: str = Field(min_length=1)  # the request the person saw: never another one that came since
    allow: StrictBool


def routes(chat: Chat, settings: SettingsStore) -> APIRouter:
    api = APIRouter()

    def _save_tools(servers: list[ToolServer]) -> JSONResponse | dict:
        try:
            settings.update({"tools": [x.model_dump() for x in servers]})
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.tools.refresh()
        return chat.tools.status()

    def _tool_server(sid: str, t: ToolIn, old: ToolServer | None) -> ToolServer | JSONResponse:
        try:
            command = shlex.split(t.command)  # argv, never run by a shell
        except ValueError:
            return invalid([{"loc": ("command",), "msg": "unbalanced quotes"}])
        env = old.env if old else {}
        if t.env is not None:  # an empty value keeps the saved one (the page never sees them)
            env = {k: v or env[k] for k, v in t.env.items() if v or k in env}
        try:
            return ToolServer(id=sid, name=t.name, command=command, env=env, enabled=t.enabled,
                              isolated=t.isolated, off=t.off, auto=t.auto)
        except ValidationError as e:
            return invalid(e.errors())

    @api.get("/api/tools")
    def tools_status():
        return chat.tools.status()

    @api.post("/api/tools")
    async def tool_add(t: ToolIn):
        new = _tool_server(secrets.token_hex(4), t, None)
        return new if isinstance(new, JSONResponse) else _save_tools([*settings.value.tools, new])

    @api.put("/api/tools/{sid}")
    async def tool_edit(sid: str, t: ToolIn):
        old = next((x for x in settings.value.tools if x.id == sid), None)
        if old is None:
            return JSONResponse({"error": "no such tool server"}, status_code=404)
        new = _tool_server(sid, t, old)
        if isinstance(new, JSONResponse):
            return new
        return _save_tools([new if x.id == sid else x for x in settings.value.tools])

    @api.delete("/api/tools/{sid}")
    async def tool_remove(sid: str):
        out = _save_tools([x for x in settings.value.tools if x.id != sid])
        if not isinstance(out, JSONResponse):
            chat.tools.maker.forget(sid)  # a made tool: its code goes too
            out = chat.tools.status()
        return out

    @api.post("/api/tools/{sid}/approve")
    async def tool_approve(sid: str):
        try:
            new = chat.tools.maker.approve(sid)
        except MakerError as e:
            return JSONResponse({"error": e.code}, status_code=404 if e.code == "no_tool" else 409)
        return _save_tools([*settings.value.tools, new])

    # Not under /api/tools: the phone may answer a request, not change the tools (LOCAL_ONLY).
    @api.get("/api/tool-calls")
    async def tool_calls():  # async, like the click: both change the list, on the event loop
        return chat.tools.pending_status()

    @api.post("/api/tool-calls/{pid}")
    async def tool_call_decide(pid: str, d: DecisionIn):
        if not chat.tools.decide(pid, d.allow):
            return JSONResponse({"error": "expired"}, status_code=404)
        return chat.tools.pending_status()

    @api.get("/api/hermes")
    def hermes_status():
        return chat.hermes.status()

    @api.put("/api/hermes")
    async def hermes_put(h: HermesIn):
        value = {**h.model_dump(exclude={"key"}), "url": h.url.strip(),
                 "key": (h.key or "").strip() or settings.value.hermes.key}
        try:
            settings.update({"hermes": value})
        except ValidationError as e:
            return invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.hermes.changed()
        return chat.hermes.status()

    @api.post("/api/hermes/test")
    async def hermes_test():
        return {**await chat.hermes.test(), "status": chat.hermes.status()}

    @api.get("/api/home")
    def home_status():
        return chat.home.status()

    @api.put("/api/home")
    async def home_put(h: HomeIn):
        saved, url, token = settings.value.home, h.url.strip().rstrip("/"), (h.token or "").strip()
        for i, e in enumerate(h.entities):
            if e.mode not in modes(e.id):
                return invalid([{"loc": ("entities", i, "mode"), "msg": "not a mode of this kind of device", "type": "literal_error"}])
        value = {**h.model_dump(), "url": url, "token": token or saved.token}
        if url != saved.url.rstrip("/"):  # another server: the saved token never goes there, and its devices are other ones
            if saved.token and url and not token:
                return invalid([{"loc": ("home", "token"), "msg": "the address changed: give the token again",
                                 "type": "home_new_address"}])
            value |= {"token": token, "entities": []}
        try:
            settings.update({"home": value})
        except ValidationError as e:
            return invalid(e.errors())
        except OSError:
            return JSONResponse({"error": "cannot save settings"}, status_code=500)
        chat.home.changed((value["url"], value["token"]) != (saved.url, saved.token))
        return chat.home.status()

    @api.post("/api/home/test")
    async def home_test():
        return {**await chat.home.test(), "status": chat.home.status()}

    async def _hermes_do(action) -> JSONResponse | dict:
        try:
            await action
        except HermesError as e:
            return JSONResponse({"error": e.code}, status_code={"no_task": 404, "not_configured": 409}.get(e.code, 502))
        return chat.hermes.status()

    @api.post("/api/hermes/tasks/{job}/answer")
    async def hermes_answer(job: str, a: AnswerIn):
        return await _hermes_do(chat.hermes.answer(job, a.text))

    @api.post("/api/hermes/tasks/{job}/approval")
    async def hermes_approval(job: str, a: ApprovalIn):
        return await _hermes_do(chat.hermes.approve(job, a.id, a.allow))

    @api.post("/api/hermes/tasks/{job}/stop")
    async def hermes_stop(job: str):
        return await _hermes_do(chat.hermes.stop(job))

    @api.delete("/api/hermes/tasks/{job}")
    async def hermes_forget(job: str):
        if not chat.hermes.forget(job):
            return JSONResponse({"error": "no_task"}, status_code=404)
        return chat.hermes.status()

    return api
