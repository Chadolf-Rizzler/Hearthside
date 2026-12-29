"""OpenAI-compatible model server client: model listing and streamed chat, with bounded waits."""

import asyncio
import contextlib
import itertools
import json
import logging
import random
import weakref
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from pydantic import Field, PrivateAttr, field_validator

from content.schemas import Strict


class Role(Strict):
    """One model role (fast reply, considered reply, muse, memory writer): its own server, key and model."""
    url: str = ""  # base address including /v1, e.g. http://127.0.0.1:11434/v1
    key: str = ""
    model: str = ""
    timeout: float = Field(120.0, gt=0, le=600)  # whole request, first token to last
    same_as_fast: bool = False  # optional roles: url and key copied from the fast role (settings.Roles)
    retries: int = Field(2, ge=0, le=5)  # new attempts after a passing failure, within timeout
    # What the person pays per million tokens, sent and written, in their own currency. None: no cost is shown.
    price_in: float | None = Field(None, ge=0, le=1_000_000, allow_inf_nan=False)
    price_out: float | None = Field(None, ge=0, le=1_000_000, allow_inf_nan=False)
    _name: str = PrivateAttr("")  # for the log only, set by settings.Roles

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and (urlsplit(v).scheme not in ("http", "https") or not urlsplit(v).netloc):
            raise ValueError("must be an http:// or https:// address")
        return v


log = logging.getLogger(__name__)

TRANSIENT = {429, 500, 502, 503, 504}
_no_usage: set[tuple[str, str]] = set()  # (url, model) whose server refused stream_options, until the next start
_listeners: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # client -> who counts its background calls


class LLMError(Exception):
    """`code` is a stable id the page translates. Never carries the key or the server's reply body
    (OpenAI-style servers echo part of the key in 401 bodies)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def _request_args(role: Role) -> dict:
    headers = {"Authorization": f"Bearer {role.key}"} if role.key else {}
    return {"headers": headers, "timeout": httpx.Timeout(role.timeout, connect=min(10.0, role.timeout))}


def _delay(attempt: int, e: httpx.HTTPError) -> float:
    after = e.response.headers.get("Retry-After", "") if isinstance(e, httpx.HTTPStatusError) else ""
    if after.strip().isdigit():
        return float(after)
    with contextlib.suppress(ValueError, TypeError, IndexError):  # an HTTP date; anything else: ignored
        return max(0.0, (parsedate_to_datetime(after) - datetime.now(timezone.utc)).total_seconds())
    return min(0.5 * 2 ** (attempt - 1), 10.0) * random.uniform(0.8, 1.2)


async def _pause(role: Role, attempt: int, e: httpx.HTTPError, deadline: float) -> bool:
    """Waits before attempt + 1. False: not a passing failure, no attempt left, or no time left for it."""
    status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
    passing = status in TRANSIENT if status else isinstance(
        e, (httpx.ConnectTimeout, httpx.NetworkError, httpx.RemoteProtocolError))
    if not passing or attempt > role.retries:
        return False
    delay = _delay(attempt, e)
    if asyncio.get_running_loop().time() + delay >= deadline:
        return False
    log.warning("model role %s: %s, attempt %d of %d in %.1fs",
                role._name or "?", status or type(e).__name__, attempt + 1, role.retries + 1, delay)
    await asyncio.sleep(delay)  # cancelled with the turn: a new message or a cut-in stops the wait too
    return True


async def _send(http: httpx.AsyncClient, role: Role, deadline: float, method: str, url: str, **kw) -> httpx.Response:
    for attempt in itertools.count(1):
        try:
            r = await http.request(method, url, **kw, **_request_args(role))
            r.raise_for_status()
            return r
        except httpx.HTTPError as e:
            if not await _pause(role, attempt, e, deadline):
                raise


@contextlib.asynccontextmanager
async def _errors(role: Role):
    """Yields the loop time by which the whole call, its new attempts included, must end."""
    try:
        # httpx bounds each read; this bounds the whole exchange (a server trickling tokens forever).
        async with asyncio.timeout(role.timeout) as limit:
            yield limit.when()
    except (TimeoutError, httpx.TimeoutException):
        raise LLMError("timeout") from None
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        raise LLMError("auth" if status in (401, 403) else "http", f"HTTP {status}") from None
    except httpx.RequestError:
        raise LLMError("unreachable") from None
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise LLMError("bad_reply") from None


async def list_models(http: httpx.AsyncClient, role: Role) -> list[str]:
    if not role.url:
        raise LLMError("not_configured")
    async with _errors(role) as deadline:
        r = await _send(http, role, deadline, "GET", f"{role.url}/models")
        return sorted(m["id"] for m in r.json()["data"])


async def embed(http: httpx.AsyncClient, role: Role, texts: list[str]) -> list[list[float]]:
    """One vector per text, from an OpenAI-compatible /embeddings endpoint."""
    if not role.url or not role.model:
        raise LLMError("not_configured")
    async with _errors(role) as deadline:
        r = await _send(http, role, deadline, "POST", f"{role.url}/embeddings", json={"model": role.model, "input": texts})
        vectors = [[float(x) for x in d["embedding"]] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        if len(vectors) != len(texts):
            raise ValueError("wrong number of vectors")
        return vectors


def on_usage(http: httpx.AsyncClient, listener: Callable[[Role, float, dict], None]) -> None:
    """`listener` (a method) is told of each call through `http` whose caller does not count its tokens itself:
    the role, how long it took, the tokens. So no background call is missed, and none has to know about it."""
    _listeners[http] = weakref.WeakMethod(listener)


def _tokens(chunk: dict) -> dict:
    """{"tokens_in", "tokens_out"} if this chunk gives them, else {}."""
    given = chunk.get("usage")
    if not isinstance(given, dict):
        return {}
    tokens = {"tokens_in": given.get("prompt_tokens"), "tokens_out": given.get("completion_tokens")}
    return tokens if all(type(n) is int and n >= 0 for n in tokens.values()) else {}


async def stream_chat(http: httpx.AsyncClient, role: Role, messages: list[dict], usage: dict | None = None,
                      max_tokens: int | None = None) -> AsyncIterator[str]:
    """Yields text deltas of one streamed chat completion. Tried again only before its first delta:
    after that the person has seen part of the reply. `usage` receives the tokens, if the server gives them."""
    start, used = asyncio.get_running_loop().time(), {} if usage is None else usage
    try:
        async for text in _stream(http, role, messages, used, max_tokens):
            yield text
    finally:
        listener = _listeners[http]() if usage is None and used and http in _listeners else None
        if listener:
            listener(role, asyncio.get_running_loop().time() - start, used)


async def _stream(http: httpx.AsyncClient, role: Role, messages: list[dict], used: dict,
                  max_tokens: int | None) -> AsyncIterator[str]:
    if not role.url or not role.model:
        raise LLMError("not_configured")
    body = {"model": role.model, "messages": messages, "stream": True}
    if max_tokens:
        body["max_tokens"] = max_tokens
    server = role.url, role.model
    if server not in _no_usage:
        body["stream_options"] = {"include_usage": True}  # the tokens come in a last chunk
    async with _errors(role) as deadline:
        attempt, refused = 1, False
        while True:
            sent = False
            try:
                async with http.stream("POST", f"{role.url}/chat/completions", json=body, **_request_args(role)) as r:
                    r.raise_for_status()
                    if refused:
                        _no_usage.add(server)
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            return
                        chunk = json.loads(data)
                        if "error" in chunk:
                            raise LLMError("server_error")
                        used.update(_tokens(chunk))
                        choices = chunk.get("choices") or [{}]
                        text = (choices[0].get("delta") or {}).get("content")
                        if text:
                            sent = True
                            yield text
                return
            except httpx.HTTPError as e:
                status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else 0
                # Maybe refused for stream_options: once more without it, at once. A 500 may also be a passing
                # failure, so it is not held against the server.
                if "stream_options" in body and (
                        status == 500 or (status >= 400 and status not in TRANSIENT | {401, 403})):
                    del body["stream_options"]
                    refused = status != 500
                    continue
                if sent or not await _pause(role, attempt, e, deadline):
                    raise
                attempt += 1
