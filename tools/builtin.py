"""The built-in tools: things the brain itself can do, offered to the clerk beside the MCP servers.

A provider is any object with `name`, `tool_defs()` and `call(tool, arguments) -> (text, is_error)`; the optional
`describe(third)` adds its line to her capability block. The clerk's per-turn tool list is extended with whatever is
registered here, so a feature needs no MCP server, no extra process and no config entry.
"""


from __future__ import annotations

_PROVIDERS = []


def register(provider) -> None:
    """Add a provider (once; registering the same object twice is harmless)."""
    if provider is not None and all(existing is not provider for existing in _PROVIDERS):
        _PROVIDERS.append(provider)


def reset() -> None:
    """Forget every provider (the tests build and tear the brain down several times in one process)."""
    _PROVIDERS.clear()


def providers() -> list:
    return list(_PROVIDERS)


def available() -> bool:
    """True when the clerk has something to offer even with no MCP server enabled."""
    return bool(_PROVIDERS)


def extend(tools) -> list:
    """The MCP tools plus one entry per built-in tool, in the clerk's (server, server_cfg, tool) shape."""
    out = list(tools)
    for provider in _PROVIDERS:
        for tool in provider.tool_defs():
            out.append((provider.name, {"builtin": True}, tool))
    return out


def find(server):
    return next((provider for provider in _PROVIDERS if provider.name == server), None)


def call(server, tool, arguments, context=None):
    """Run one built-in tool. `context` is the caller's trusted turn information (the user's words and the
    verified quote), handed only to providers that declare `takes_context`."""
    provider = find(server)
    if provider is None:
        raise RuntimeError(f"no built-in tool server {server!r}")
    if context is not None and getattr(provider, "takes_context", False):
        return provider.call(tool, arguments, context)
    return provider.call(tool, arguments)


def describe(server, third=False):
    """The provider's line for her capability block (third: the reflection tier's voice), or None."""
    provider = find(server)
    if provider is None or not hasattr(provider, "describe"):
        return None
    return provider.describe(third)
