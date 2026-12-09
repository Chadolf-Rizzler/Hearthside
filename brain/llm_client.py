"""LLMClient: one chat with one OpenAI-compatible server, with receipts and metering. A parameter a server
rejects with a 400 is adapted once and remembered for that server."""

from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import re
import time
from datetime import datetime, timezone

from brain import llm as llm_endpoint
from brain.llm import _send, addresses_for, DEFAULT_URL, base_url
from brain.llm import LLMError, NO_KEY_HINT, errors_detail, first_line
from brain.llm import LLM, ROLES, _merge, make_chat_body
from brain.llm import _ABORTING_STREAMS, _STREAMS, _STREAMS_LOCK, ThinkFilter, strip_thinking
from hearthside.config import read_section, write_section


_QUIRKS = {}                                   # chat URL -> what its server refused (learned from a 400)

# A call that never answers must end: the connection, the first byte, then the whole answer (settings.json → llm
# "timeouts", milliseconds of patience a person would give a model server).
DEFAULT_TIMEOUTS = {"connect_s": 10.0, "first_byte_s": 60.0, "total_s": 300.0}
TIMEOUT_RANGES = {"connect_s": (1.0, 120.0), "first_byte_s": (1.0, 600.0), "total_s": (5.0, 3600.0)}


def call_timeouts(doc) -> dict:
    """The llm section's "timeouts", each one clamped to a safe range so no setting can disable the guard."""
    raw = doc.get("timeouts") if isinstance(doc, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key, default in DEFAULT_TIMEOUTS.items():
        low, high = TIMEOUT_RANGES[key]
        try:
            value = float(raw.get(key, default))
        except (TypeError, ValueError):
            value = default
        if not math.isfinite(value):
            value = default
        out[key] = min(high, max(low, value))
    return out


def _timed_out(error) -> bool:
    """True when the transport gave up waiting: a connect or read timeout, or a stream that stalled. requests wraps
    urllib3's ReadTimeoutError as the first argument of a ConnectionError, so that argument is asked too."""
    inner = error.args[0] if error.args else None
    reason = getattr(inner, "reason", None)
    kinds = {cls.__name__ for found in (error, inner, reason) for cls in type(found).__mro__}
    return bool(kinds & {"ReadTimeout", "ReadTimeoutError", "ConnectTimeout", "ConnectTimeoutError"})


class LLMClient:
    """An OpenAI-style chat with one server: `before_call(request)` books the request and returns a handle;
    `after_call(handle, receipt)` finishes it exactly once."""

    transport = LLM
    provider_name = "Your model server"

    def __init__(self, http, before_call, after_call, *, base_url, api_key="", timeout=(10, 60),
                 total_timeout=None, event_sink=None):
        if not callable(before_call) or not callable(after_call):
            raise ValueError("Both mandatory metering callbacks are required")
        self.http, self.before_call, self.after_call = http, before_call, after_call
        self.api_key = api_key or ""
        self.base_url = llm_endpoint.base_url(base_url)
        self.chat_url = self.base_url + "/chat/completions"
        self.timeout, self.event_sink = timeout, event_sink
        # the whole answer's budget: the read timeout above only covers one wait between two bytes
        self.total_timeout = None if total_timeout is None else max(0.0, float(total_timeout))

    def _chat_body(self, config, messages, *, stream, json_schema=None):
        return make_chat_body(config, messages, stream=stream, json_schema=json_schema)

    def _prepare(self, config, body, metadata, url):
        request = {"url": url, "config": copy.deepcopy(config), "body": copy.deepcopy(body),
                   "metadata": copy.deepcopy(metadata or {})}
        # The receipt is ready before the call is booked: nothing may fail between "in flight" and the finally that
        # settles it.
        receipt = {"requested_model": config["model_id"], "requested_provider_tag": config["provider_tag"],
                   "option_key": config.get("option_key"), "transport": self.transport,
                   "actual_model": None, "actual_provider": None, "request_id": None,
                   "raw_usage": {}, "content": "", "finish_reason": None, "truncated": False,
                   "metadata": request["metadata"],
                   "started_at": datetime.now(timezone.utc).isoformat(),
                   "timing": {"elapsed_s": None, "first_event_s": None,
                              "first_content_s": None, "first_speech_s": None}}
        # This is deliberately before HTTP, including DNS/connect: a hook may save request+state provenance
        # without leaking headers.
        handle = self.before_call(request)
        return handle, receipt

    def _raise_for_status(self, response):
        """response.raise_for_status(), with what the server said attached as ``provider_detail`` (read before
        the response is closed; the exception itself is unchanged)."""
        status = getattr(response, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool) and status >= 400:
            detail = self._detail(response)
            try:
                response.raise_for_status()
            except Exception as exc:
                with contextlib.suppress(Exception):
                    exc.provider_detail = detail
                raise
        response.raise_for_status()

    def _detail(self, response):
        return f"{self.provider_name} (HTTP {getattr(response, 'status_code', '?')}): " \
               f"{errors_detail(response, self.api_key) or 'no reason given'}"

    def _finish(self, handle, receipt, started, done, cancelled, error):
        receipt["timing"]["elapsed_s"] = time.perf_counter() - started
        receipt["status"] = "cancelled" if cancelled else "complete" if done and not error else "unknown"
        receipt["error_type"] = type(error).__name__ if error else None
        receipt.pop("_think", None)         # the stream's filter, not part of the receipt
        self.after_call(handle, receipt)

    @staticmethod
    def _tag_timeout(error, kind):
        """Mark the failure as a timeout under `kind` so the turn can say it in the person's language."""
        with contextlib.suppress(Exception):
            error.timeout_kind = kind
        return error

    def _told(self, error, words):
        """`error` with the line for the person on it (her chat log, a Telegram reply). Its type and message stay
        as they are: memory jobs tell a failure that is worth retrying by them."""
        with contextlib.suppress(Exception):
            error.provider_detail = f"{self.provider_name}: {words}"
        return error

    def _post(self, url, body, stream):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        timeout = self.timeout
        if not stream and self.total_timeout and isinstance(timeout, tuple):
            # a non-streaming answer (memory extraction, the memory writer) has no first byte to wait for on its own:
            # its single wait IS the whole answer, so it gets total_s, not the shorter per-stream-read budget
            timeout = (timeout[0], max(float(timeout[1]), float(self.total_timeout)))
        addresses = addresses_for(self.base_url)
        for _ in range(3):
            self._adapt(body, url)
            try:
                response = _send(self.http, "post", url, addresses, headers=headers, json=body, stream=stream,
                                 timeout=timeout, allow_redirects=False)
            except Exception as error:
                kinds = {cls.__name__ for cls in type(error).__mro__}
                if "ReadTimeout" in kinds:
                    self._told(error, f"no answer from {self.base_url} in time; it may be loading the model")
                    self._tag_timeout(error, "first_byte")
                elif kinds & {"ConnectionError", "ConnectTimeout"}:
                    self._told(error, f"nothing answers at {self.base_url} — is it running?")
                    self._tag_timeout(error, "connect")
                raise
            status = getattr(response, "status_code", 200)
            if status < 300:
                return response
            detail = errors_detail(response, self.api_key)
            low = detail.lower()
            quirk = None
            if status in (400, 422) and "max_completion_tokens" in low and "max_tokens" in body:
                quirk = "max_completion_tokens"
            elif status in (400, 422) and "stream_options" in low and "stream_options" in body:
                quirk = "no_stream_options"
            elif status in (400, 422) and "response_format" in low and "response_format" in body:
                quirk = "no_response_format"
            if quirk is None:
                said = first_line(detail) or "no reason given"
                if status in (401, 403):
                    said = ("it refused the API key: enter a new one in config/settings.json → llm" if self.api_key else NO_KEY_HINT)
                raise self._told(LLMError(f"The server answered HTTP {status}" + (f": {detail}" if detail else "")),
                                 f"HTTP {status}: {said}")
            _QUIRKS.setdefault(url, set()).add(quirk)
        raise self._told(LLMError("The server kept refusing the request's parameters"),
                         "it kept refusing the request's parameters")

    def _adapt(self, body, url):
        quirks = _QUIRKS.get(url, ())
        if "max_completion_tokens" in quirks and "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens")
        if "no_stream_options" in quirks:
            body.pop("stream_options", None)
        if "no_response_format" in quirks:
            body.pop("response_format", None)

    def _event(self, config, receipt, data):
        if not isinstance(data, dict):
            raise LLMError("The server returned a non-object event")
        if data.get("error"):
            error = data["error"]
            message = error.get("message") if isinstance(error, dict) else error
            if self.api_key and message is not None:
                message = str(message).replace(self.api_key, "…")    # a server that echoes the key
            raise self._told(LLMError("The server reported an error: " + str(message)[:200]),
                             first_line(message) or "an error with no reason given")
        if data.get("model"):
            receipt["actual_model"] = str(data["model"])
        if isinstance(data.get("usage"), dict):
            _merge(receipt["raw_usage"], data["usage"])
        if self.event_sink:
            self.event_sink(copy.deepcopy(data))

    def _stream_line(self, config, receipt, line, started):
        """One SSE line: None = skip, True = [DONE], else the text she may use (never any thinking)."""
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if not line or not line.startswith("data:"):
            return None
        raw = line[5:].strip()
        if raw == "[DONE]":
            return True
        data = json.loads(raw)
        if receipt["timing"]["first_event_s"] is None:
            receipt["timing"]["first_event_s"] = time.perf_counter() - started
        self._event(config, receipt, data)
        choices = data.get("choices") or []
        if not choices:
            return ""
        choice = choices[0]
        finished = choice.get("finish_reason") is not None
        if finished:
            receipt["finish_reason"] = choice["finish_reason"]
            receipt["truncated"] = choice["finish_reason"] in {"length", "max_tokens"}
        text = (choice.get("delta") or {}).get("content")
        if text is not None and not isinstance(text, str):
            raise LLMError("The server returned non-text content")
        visible = receipt["_think"].feed(text or "", final=finished)
        if visible:
            if receipt["timing"]["first_content_s"] is None:
                receipt["timing"]["first_content_s"] = time.perf_counter() - started
            receipt["content"] += visible
            if self.event_sink:
                self.event_sink({"id": receipt["request_id"], "model": receipt["actual_model"],
                                 "choices": [{"delta": {"content": visible}}]})
        return visible

    def stream(self, config, messages, *, metadata=None, cancel=None, speech_probe=None, json_schema=None):
        body = self._chat_body(config, messages, stream=True, json_schema=json_schema)
        if cancel is not None and cancel.is_set():
            return
        handle, receipt = self._prepare(config, body, metadata, self.chat_url)
        receipt["_think"] = ThinkFilter(config["role"])
        started = time.perf_counter()
        deadline = started + self.total_timeout if self.total_timeout else None
        response, error, done, cancelled = None, None, False, False
        lines = None
        try:
            response = self._post(self.chat_url, body, True)
            with _STREAMS_LOCK:
                _STREAMS[handle] = response
            self._raise_for_status(response)
            response.encoding = "utf-8"
            lines = response.iter_lines(decode_unicode=True)
            for line in lines:
                if deadline is not None and time.perf_counter() > deadline:
                    raise self._tag_timeout(
                        self._told(LLMError(f"The model was still answering after {self.total_timeout:g}s"),
                                   f"still answering after {self.total_timeout:g}s, so the call was stopped"),
                        "total")
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
                text = self._stream_line(config, receipt, line, started)
                if text is True:
                    done = True
                    break
                if text:
                    if speech_probe and receipt["timing"]["first_speech_s"] is None and speech_probe(receipt["content"]):
                        receipt["timing"]["first_speech_s"] = time.perf_counter() - started
                    yield text
                # Never break on finish_reason: usage normally follows it in a final choices=[] event.
            if not done and not cancelled:
                raise LLMError("Stream ended without its completion marker")
        except GeneratorExit:
            cancelled = True
            raise
        except BaseException as exc:
            error = exc
            # a stall after the headers (the server accepted, then went quiet) is a timeout too: the reader's own
            # exception carries no words a person could read
            if _timed_out(exc) and not getattr(exc, "timeout_kind", None):
                read = self.timeout[1] if isinstance(self.timeout, tuple) else self.timeout
                self._told(exc, f"it stopped answering mid-stream (nothing for {float(read):g}s)")
                self._tag_timeout(exc, "first_byte")
            raise
        finally:
            with _STREAMS_LOCK:
                _STREAMS.pop(handle, None)
                _ABORTING_STREAMS.discard(handle)
            # Close the line iterator explicitly: a wrapping recorder may hold a file open until it is closed.
            if lines is not None and hasattr(lines, "close"):
                with contextlib.suppress(Exception):
                    lines.close()
            if response is not None:
                with contextlib.suppress(Exception):
                    response.close()
            self._finish(handle, receipt, started, done, cancelled, error)

    def complete(self, config, messages, *, metadata=None, json_schema=None):
        body = self._chat_body(config, messages, stream=False, json_schema=json_schema)
        handle, receipt = self._prepare(config, body, metadata, self.chat_url)
        started = time.perf_counter()
        response, error, done = None, None, False
        data = None
        try:
            response = self._post(self.chat_url, body, False)
            self._raise_for_status(response)
            data = response.json()
            self._event(config, receipt, data)
            choices = data.get("choices") or []
            if not choices:
                raise LLMError("The server returned no completion choice")
            receipt["finish_reason"] = choices[0].get("finish_reason")
            receipt["truncated"] = receipt["finish_reason"] in {"length", "max_tokens"}
            text = (choices[0].get("message") or {}).get("content")
            if not isinstance(text, str):
                raise LLMError("The server returned no text content")
            receipt["content"] = text
            done = True
        except BaseException as exc:
            error = exc
            raise
        finally:
            if response is not None:
                with contextlib.suppress(Exception):
                    response.close()
            self._finish(handle, receipt, started, done, False, error)
        result = {"text": receipt["content"], "raw": data, "receipt": receipt}
        result["text"] = receipt["content"] = strip_thinking(result["text"])
        return result

    def embed(self, *args, **kwargs):
        raise ValueError("This transport serves chat roles only (embeddings run on the local bge-m3 server)")


# ── config/settings.json "llm": the address, the models offered, the roles' selections and the key.
SECTION = "llm"
KEY_ENV = "LLM_API_KEY"
KEY_REFUSED = ("That API key has a space or a character a key cannot contain here: anything that is not plain "
               "visible ASCII.")

_KEY_RE = re.compile(r"[\x21-\x7e]{1,1024}")
_NOT_CHAT_RE = re.compile(r"embed|whisper|tts|dall-e|moderation|rerank", re.I)


def _entry_options(row):
    """The optional per-model fields present in a config row, validated; a ValueError says which one is wrong."""
    out = {}
    kwargs = row.get("chat_template_kwargs")
    if kwargs is not None:
        if not isinstance(kwargs, dict):
            raise ValueError("chat_template_kwargs must be an object")
        if kwargs:
            out["chat_template_kwargs"] = kwargs
    thinking = row.get("thinking_tokens")
    if thinking is not None:
        if isinstance(thinking, bool) or not isinstance(thinking, int) or thinking < 0:
            raise ValueError("thinking_tokens must be a whole number of at least 0")
        out["thinking_tokens"] = thinking
    return out


def _model_row(row):
    name = row.get("name") if isinstance(row, dict) else None
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        return None
    # Only the last part of a name says what the model is: not the folders of a path, and not the publisher
    # before a slash (mattshumer/…).
    if _NOT_CHAT_RE.search(re.split(r"[\\/]", name.strip().rstrip("\\/"))[-1]):
        return None
    try:
        return {"name": name.strip(), **_entry_options(row)}
    except ValueError as error:
        print(f"[llm] model entry {name!r} is not offered: {error}")
        return None


def _providers(doc):
    """llm "providers" → {role: {base_url, api_key, models}}: the provider each role may run on."""
    raw = doc.get("providers") if isinstance(doc.get("providers"), dict) else {}
    out = {}
    for role, entry in raw.items():
        if role not in ROLES or not isinstance(entry, dict):
            continue
        try:
            base = base_url(entry.get("base_url"))
        except ValueError:
            continue
        out[role] = {"base_url": base, "api_key": str(entry.get("api_key") or ""),
                     "models": [m for m in (_model_row(r) for r in (entry.get("models") or [])) if m],
                     "detected_at": entry.get("detected_at")}
    return out


def load_config(root):
    """The "llm" section as the role manager uses it (defaults when it is missing or odd)."""
    try:
        doc = read_section(SECTION, root) or {}
    except ValueError:
        doc = {}
    try:
        base = base_url(doc.get("base_url"))
    except ValueError:
        base = DEFAULT_URL
    return {"base_url": base, "api_key": os.getenv(KEY_ENV) or str(doc.get("api_key") or ""),
            "models": [m for m in (_model_row(r) for r in (doc.get("models") or [])) if m],
            "timeouts": call_timeouts(doc),
            "providers": _providers(doc),
            "selections": doc.get("selections") if isinstance(doc.get("selections"), dict) else {},
            "detected_at": doc.get("detected_at")}


def save_config(root, doc):
    """Replace the address, models and selections; the key saved beside them stays. The resolved timeouts are
    read, never written: settings.json keeps only what a person set."""
    try:
        key = (read_section(SECTION, root) or {}).get("api_key")
    except ValueError:
        key = None
    write_section(SECTION, {**{k: v for k, v in doc.items() if k != "timeouts"},
                            **({"api_key": key} if key else {})}, root)


def saved_key(root=None):
    """The key (the LLM_API_KEY variable first, then settings.json), or "" (most of these servers ask for none)."""
    if os.getenv(KEY_ENV):
        return os.getenv(KEY_ENV)
    try:
        return str((read_section(SECTION, root) or {}).get("api_key") or "")
    except ValueError:
        return ""


def save_key(root, key):
    """Write the key into settings.json's "llm" section."""
    if not _KEY_RE.fullmatch(key):
        raise ValueError(KEY_REFUSED)
    doc = read_section(SECTION, root) or {}
    doc["api_key"] = key
    write_section(SECTION, doc, root)
    os.environ[KEY_ENV] = key


def merged_models(current, detected):
    """A detect refreshes what the server lists; an entry written by hand (any field beyond its name) stays."""
    kept = [m for m in current if set(m) != {"name"}]
    names = {m["name"] for m in kept}
    return sorted(kept + [m for m in detected if m["name"] not in names], key=lambda m: m["name"])


def discover(http, base, key="", *, timeout=(3, 15)):
    """The chat models this server lists: [{name}], sorted. Read-only; raises when it does not answer."""
    base = base_url(base)
    headers = {"Authorization": "Bearer " + key} if key else {}
    response = _send(http, "get", base + "/models", addresses_for(base), headers=headers, timeout=timeout,
                     allow_redirects=False)
    status = getattr(response, "status_code", 200)
    if status in (401, 403):
        errors_detail(response, key)
        raise LLMError("the server refused the API key" if key else "the server asks for an API key: enter it with the address")
    if status != 200:
        detail = errors_detail(response, key)
        raise LLMError(f"HTTP {status}" + (f": {detail}" if detail else ""))
    try:
        payload = response.json()
    except ValueError:
        raise LLMError("the answer is not JSON (is this the OpenAI-compatible address?)") from None
    finally:
        with contextlib.suppress(Exception):
            response.close()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise LLMError("the answer has no model list (is this the OpenAI-compatible address?)")
    models = [m for m in (_model_row({"name": r.get("id")}) for r in rows if isinstance(r, dict)) if m]
    return sorted(models, key=lambda m: m["name"])
