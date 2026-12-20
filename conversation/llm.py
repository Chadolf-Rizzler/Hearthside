"""OpenAI-compatible model server client: model listing and streamed chat, with bounded waits."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import httpx
from pydantic import Field, field_validator

from content.schemas import Strict


class Role(Strict):
    """One model role (fast reply, considered reply, muse, memory writer): its own server, key and model."""
    url: str = ""  # base address including /v1, e.g. http://127.0.0.1:11434/v1
    key: str = ""
    model: str = ""
    timeout: float = Field(120.0, gt=0, le=600)  # whole request, first token to last
    same_as_fast: bool = False  # optional roles: url and key copied from the fast role (settings.Roles)

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and (urlsplit(v).scheme not in ("http", "https") or not urlsplit(v).netloc):
            raise ValueError("must be an http:// or https:// address")
        return v


class LLMError(Exception):
    """`code` is a stable id the page translates. Never carries the key or the server's reply body
    (OpenAI-style servers echo part of the key in 401 bodies)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def _request_args(role: Role) -> dict:
    headers = {"Authorization": f"Bearer {role.key}"} if role.key else {}
    return {"headers": headers, "timeout": httpx.Timeout(role.timeout, connect=min(10.0, role.timeout))}


@contextlib.asynccontextmanager
async def _errors(role: Role):
    try:
        # httpx bounds each read; this bounds the whole exchange (a server trickling tokens forever).
        async with asyncio.timeout(role.timeout):
            yield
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
    async with _errors(role):
        r = await http.get(f"{role.url}/models", **_request_args(role))
        r.raise_for_status()
        return sorted(m["id"] for m in r.json()["data"])


async def embed(http: httpx.AsyncClient, role: Role, texts: list[str]) -> list[list[float]]:
    """One vector per text, from an OpenAI-compatible /embeddings endpoint."""
    if not role.url or not role.model:
        raise LLMError("not_configured")
    async with _errors(role):
        r = await http.post(f"{role.url}/embeddings", json={"model": role.model, "input": texts}, **_request_args(role))
        r.raise_for_status()
        vectors = [[float(x) for x in d["embedding"]] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        if len(vectors) != len(texts):
            raise ValueError("wrong number of vectors")
        return vectors


async def stream_chat(http: httpx.AsyncClient, role: Role, messages: list[dict]) -> AsyncIterator[str]:
    """Yields text deltas of one streamed chat completion."""
    if not role.url or not role.model:
        raise LLMError("not_configured")
    body = {"model": role.model, "messages": messages, "stream": True}
    async with _errors(role):
        async with http.stream("POST", f"{role.url}/chat/completions", json=body, **_request_args(role)) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                chunk = json.loads(data)
                if "error" in chunk:
                    raise LLMError("server_error")
                choices = chunk.get("choices") or [{}]
                text = (choices[0].get("delta") or {}).get("content")
                if text:
                    yield text
