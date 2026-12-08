"""What the server said about a failed request, for the person (her chat log, a Telegram reply). It rides on the
exception as ``provider_detail``: the type and message stay, memory jobs tell transient from rejected by them."""


from __future__ import annotations

import contextlib
import copy
import json
import re
import socket
import threading
from urllib.parse import urlsplit, urlunsplit


class LLMError(RuntimeError):
    """A single attempted request failed; its receipt has already been settled."""


NO_KEY_HINT = "this server asks for an API key: enter it in config/settings.json → llm"


def first_line(text, limit=240):
    """The first non-empty line of a server's message, cut to `limit` characters."""
    for line in str(text or "").splitlines():
        line = " ".join(line.split())
        if line:
            return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"
    return ""


def describe_error(exc):
    """The server's own words about a failed turn (``provider_detail`` on the exception or on what caused it), or
    None when the failure did not come from a server's answer."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        detail = getattr(exc, "provider_detail", None)
        if detail:
            return str(detail)
        exc = exc.__cause__ or exc.__context__
    return None


def errors_detail(response, key=""):
    """The server's own explanation, closed and bounded, with the key removed should a server echo it."""
    detail = ""
    try:
        payload = response.json()
        if isinstance(payload, list) and payload and isinstance(payload[0], dict):
            payload = payload[0]                 # Google's OpenAI-compatible endpoint wraps its error in a list
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            error = error.get("message")
        detail = str(error or (payload.get("detail") if isinstance(payload, dict) else "") or "")
    except (ValueError, AttributeError, TypeError):   # not JSON, or not the shape above
        pass
    try:
        response.close()
    except OSError:              # already closed, or never opened
        pass
    return (detail.replace(key, "…") if key else detail)[:240]


# ── Reaching a model server: its address, the name's addresses, and one request at a time.
DEFAULT_URL = "http://127.0.0.1:1234/v1"       # LM Studio's default; llama.cpp and vLLM differ only in the port
ADDRESS_NEEDED = "The server address must look like http://127.0.0.1:1234/v1 or https://host/v1, with no credentials"
KEY_REFUSED = ("That API key has a space or a character a key cannot contain here: $ # \" ' ` \\ or anything that "
               "is not plain ASCII.")
ANSWER_TOKENS = {"surface": 1024, "deep": 4096, "reflection": 4096, "memory_write": 4096}
ROLES = {"surface", "deep", "reflection", "memory_write"}
MAX_BODY_BYTES = 120000
MAX_OUTPUT_TOKENS = 8192
_URL_RE = re.compile(r"^https?://[A-Za-z0-9._\-\[\]:]+(?:/[A-Za-z0-9._~\-]+)*$")
_ANSWERED = {}                                 # (name, port) of a plain-http server -> its address that answered last
_NO_PROXY = {"http": None, "https": None, "all": None}      # requests: this one request asks no proxy


def base_url(url):
    """http(s)://host[:port][/path], no query or credentials. No path means /v1; a pasted endpoint is trimmed."""
    url = str(url or "").strip().rstrip("/")
    if not url:
        return DEFAULT_URL
    url = re.sub(r"/(?:chat/completions|models)$", "", url)
    if not _URL_RE.match(url):
        raise ValueError(ADDRESS_NEEDED)
    parts = urlsplit(url)
    try:
        host = parts.hostname
    except ValueError:
        raise ValueError(ADDRESS_NEEDED) from None
    if not host or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(ADDRESS_NEEDED)
    return url if parts.path else url + "/v1"


def is_local(url):
    """True for a plain-http address: the kind that is usually a server on the person's own machine or network."""
    return urlsplit(url).scheme == "http"


def addresses_for(url):
    """The addresses a plain-http name stands for right now ([] for https, or a name with one address). A name can
    come to stand for another address later, so this is asked before every call."""
    parts = urlsplit(url)
    if parts.scheme == "https":
        return []
    try:
        found = socket.getaddrinfo(parts.hostname or "", parts.port or 80, type=socket.SOCK_STREAM)
    except OSError:
        return []
    # An address of one network link (fe80::…) is whole only with its zone, which the system gives apart from it.
    return list(dict.fromkeys(
        info[4][0] + (f"%{info[4][3]}" if len(info[4]) > 3 and info[4][3] and "%" not in info[4][0] else "")
        for info in found))


def _goes_direct(http, url):
    """True when a request for `url` goes straight to its server: neither the environment nor the system's
    settings put a proxy in its way. requests itself is asked."""
    proxies_for = getattr(getattr(http, "utils", None), "get_environ_proxies", None)
    if proxies_for is None:
        return True
    try:
        return not proxies_for(url)
    except Exception:
        return True          # not known: the request goes out as written


def _never_connected(error):
    """True when a request failed before there was a connection (refused, or no answer to the attempt): nothing
    was sent, so the server did nothing. requests keeps urllib3's reason in its error's first argument."""
    reason = getattr(error.args[0] if error.args else None, "reason", None)
    kinds = {cls.__name__ for found in (error, reason) for cls in type(found).__mro__}
    return bool(kinds & {"ConnectTimeout", "ConnectTimeoutError", "NewConnectionError"})


def _send(http, method, url, addresses, **kwargs):
    """One request to a model server, tried at `addresses` in turn: only a connect failure moves on, so no call is
    made twice (last-answered first, then IPv4). With nothing to choose, the request goes out as written."""
    send = getattr(http, method)
    parts = urlsplit(url)
    known = list(dict.fromkeys(addresses))
    usable = [address for address in known if "%" not in address]     # one with a zone (fe80::1%12) fits no URL
    if len(known) < 2 or not usable or not _goes_direct(http, url):
        return send(url, **kwargs)
    name = (parts.hostname, parts.port)
    usable.sort(key=lambda address: (address != _ANSWERED.get(name), ":" in address))
    pinned = dict(kwargs, headers=dict(kwargs.get("headers") or {}, Host=parts.netloc), proxies=dict(_NO_PROXY))
    for address in usable:
        host = f"[{address}]" if ":" in address else address
        at = urlunsplit(parts._replace(netloc=host if parts.port is None else f"{host}:{parts.port}"))
        try:
            response = send(at, **pinned)
        except Exception as error:
            if _never_connected(error) and (address != usable[-1] or len(usable) < len(known)):
                continue
            raise
        _ANSWERED[name] = address
        return response
    return send(url, **kwargs)      # only an address that fits no URL is left: the system reaches it by name


# ── The request's shape and the metering of its answer: role parameters, the body, the server's own counts.
LLM = "llm"
ROLE_ORDER = ("surface", "deep", "reflection", "memory_write")


def provider_for(config, role):
    """The provider that serves one role: its own (llm "providers" → role), else the section's default."""
    providers = config.get("providers") if isinstance(config.get("providers"), dict) else {}
    own = providers.get(role) if isinstance(providers.get(role), dict) else None
    models = own.get("models") if own and isinstance(own.get("models"), list) else None
    return {"base_url": (own.get("base_url") if own else None) or config.get("base_url") or DEFAULT_URL,
            "api_key": ((own.get("api_key") or "") if own else (config.get("api_key") or "")),
            "models": models if models is not None else (config.get("models") or [])}


def role_config(config, model_name, role, *, max_tokens=None, thinking_tokens=None, provider=None):
    """Per-role parameters for an offered model (the shape the role manager and the client read)."""
    role = "memory_write" if role == "memory_extraction" else role
    if role not in ROLES or not isinstance(model_name, str) or not model_name:
        raise ValueError("Unknown role, or this server does not list that model (detect models first)")
    provider = provider or provider_for(config, role)
    entry = next((m for m in (provider.get("models") or []) if m["name"] == model_name), None)
    if entry is None:
        raise ValueError("Unknown role, or this server does not list that model (detect models first)")
    answer = ANSWER_TOKENS[role] if max_tokens is None else max_tokens
    # a model that thinks first spends this before the answer budget starts
    thinking = entry.get("thinking_tokens", thinking_tokens)
    if isinstance(answer, int) and isinstance(thinking, int) and not isinstance(thinking, bool) and thinking > 0:
        answer = min(answer + thinking, MAX_OUTPUT_TOKENS)
    if isinstance(answer, bool) or not isinstance(answer, int) or not 1 <= answer <= MAX_OUTPUT_TOKENS:
        raise ValueError("max_tokens must be an integer between 1 and 8192")
    options = {"chat_template_kwargs": copy.deepcopy(entry["chat_template_kwargs"])} if "chat_template_kwargs" in entry else {}
    return {**options, "transport": LLM, "model_id": model_name, "api_model": model_name,
            "canonical_slug": model_name, "provider_tag": LLM, "provider_name": "OpenAI-compatible server",
            "role": role, "max_tokens": answer, "reasoning": None, "reasoning_enabled": False,
            "mandatory_reasoning": False, "base_url": provider["base_url"] or DEFAULT_URL,
            "api_key": provider.get("api_key") or "",
            "supported_parameters": [], "structured_outputs_advertised": False}


def make_chat_body(config, messages, *, stream=True, json_schema=None):
    if config.get("transport") != LLM or config.get("role") not in ROLES or not config.get("api_model"):
        raise ValueError("Use a validated role config")
    if not isinstance(messages, list) or not messages:
        raise ValueError("A nonempty message list is required")
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in {"system", "user", "assistant"}:
            raise ValueError("Only system, user, and assistant text messages are supported")
        if not isinstance(message.get("content"), str):
            raise ValueError("This transport accepts text-only messages")
    body = {"model": config["api_model"], "messages": copy.deepcopy(messages), "stream": bool(stream),
            "max_tokens": int(config["max_tokens"])}
    if stream:
        body["stream_options"] = {"include_usage": True}
    if config.get("chat_template_kwargs"):
        body["chat_template_kwargs"] = copy.deepcopy(config["chat_template_kwargs"])
    if json_schema is not None:
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "memory_facts", "strict": True, "schema": copy.deepcopy(json_schema)}}
    _body_size(body)
    return body


def _body_size(body):
    size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if size > MAX_BODY_BYTES:
        raise ValueError("Request exceeds the 120 KB input ceiling")
    return size


def normalize_usage(raw, *, embedding=False):
    """No estimates: keep the server's own counts."""
    raw = raw if isinstance(raw, dict) else {}
    issues, warnings = [], []

    def count(mapping, key, required=False):
        value = mapping.get(key)
        if value is None and not required:
            return 0
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            issues.append("invalid_or_missing_" + key)
            return 0
        return value

    prompt = count(raw, "prompt_tokens", True)
    completion = count(raw, "completion_tokens", not embedding)
    pd = raw.get("prompt_tokens_details")
    pd = pd if isinstance(pd, dict) else {}
    cd = raw.get("completion_tokens_details")
    cd = cd if isinstance(cd, dict) else {}
    cached, written = count(pd, "cached_tokens"), count(pd, "cache_write_tokens")
    reasoning = count(cd, "reasoning_tokens")
    if cached + written > prompt:
        issues.append("cache_tokens_exceed_prompt")
    if reasoning > completion:
        # Some servers report reasoning tokens under a different convention; keep the count for analysis.
        warnings.append("reasoning_count_exceeds_completion_provider_convention")
    return {"complete": not issues, "issues": issues, "warnings": warnings,
            "tokens": {"total_input_tokens": prompt, "input_uncached_tokens": max(0, prompt - cached - written),
                       "cache_read_tokens": cached, "cache_write_tokens": written,
                       "output_tokens": completion, "reasoning_tokens": reasoning,
                       "total_tokens": prompt + completion}}


def _merge(target, incoming):
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


# ── A streamed reply without its thinking, and the abort of a stream that hangs.
_OPEN_TAGS = (" thinking", "<thinking>", "<reasoning>")
_CLOSE_RE = re.compile(r"</(?:think|thinking|reasoning)>", re.I)
# How a real answer begins, per spoken role: reasoning that lacks its opening tag does not look like this
# and is held back until its closing tag. "[" covers the emotion tag and the [[SAY]] / [[THINK]] markers.
_SPOKEN_STARTS = {"surface": ("status",), "deep": ("[",)}


def strip_thinking(text):
    """A whole reply without its thinking. JSON (the memory writer's) may quote anything, so it is left alone."""
    head = text.lstrip()
    if head.startswith(("{", "```")):
        return text
    match = _CLOSE_RE.search(text)
    if match:
        return text[match.end():].lstrip()
    return "" if head.lower().startswith(_OPEN_TAGS) else text


class ThinkFilter:
    """Streamed text in, spoken text out. Once the answer has begun, every chunk passes through untouched."""

    def __init__(self, role):
        self.starts = _SPOKEN_STARTS.get(role, ())
        self.state = "start"          # start → thinking | held → trim → body; or start → body
        self.buffer = ""

    def feed(self, text, final=False):
        if self.state == "body":
            return text
        if self.state == "trim":
            text = text.lstrip()
            if text:
                self.state = "body"
            return text
        self.buffer += text
        out = self._advance()
        if final and self.state in ("start", "held"):
            # No closing tag ever came, so that was the answer, however odd it looked.
            out, self.buffer, self.state = self.buffer.lstrip(), "", "body"
        return out

    def _advance(self):
        if self.state == "start":
            head = self.buffer.lstrip()
            low = head.lower()
            if not head:
                return ""
            tag = next((t for t in _OPEN_TAGS if low.startswith(t)), None)
            if tag:
                self.buffer, self.state = head[len(tag):], "thinking"
            elif any(low.startswith(s) for s in self.starts):
                self.buffer, self.state = "", "body"
                return head
            elif any(t.startswith(low) for t in _OPEN_TAGS + self.starts):
                return ""             # still too short to tell
            else:
                self.state = "held"
        match = _CLOSE_RE.search(self.buffer)
        if not match:
            return ""
        rest, self.buffer = self.buffer[match.end():].lstrip(), ""
        self.state = "body" if rest else "trim"
        return rest


# The model streams this process is reading right now (turns and reflections). Unlock requests closure
# without waiting for a hung model's read timeout on the control handler.
_STREAMS: dict = {}
_STREAMS_LOCK = threading.Lock()
_ABORTING_STREAMS: set = set()


def _abort_response(response):
    # requests.Response.close() can itself wait for a buffered reader's lock until the socket read ends.
    # Keep that wait off the control handler; the reader remains responsible for settling its receipt.
    with contextlib.suppress(Exception):
        response.close()


def abort_streams() -> int:
    """Request an abort of every active stream without waiting on transport I/O. Readers finish their own receipts.
    Returns the number of active streams, including any already being aborted."""
    with _STREAMS_LOCK:
        count = len(_STREAMS)
        responses = [response for handle, response in _STREAMS.items() if handle not in _ABORTING_STREAMS]
        # Repeated Unlock requests must not spawn more closers for the same hung reader.
        _ABORTING_STREAMS.update(_STREAMS)
    for response in responses:
        threading.Thread(target=_abort_response, args=(response,), daemon=True, name="model-stream-abort").start()
    return count
