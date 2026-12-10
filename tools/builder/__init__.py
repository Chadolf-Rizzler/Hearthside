"""Hearthside's MCP server builder: what she writes for herself under servers/<name>/.

A server created from the Setup page is a draft on disk — not registered, not running — until the user reads the
code and approves it. A server asked for in the user's own words in chat is built end to end: written, checked,
repaired from its own error and checked again when the first version fails, then approved, registered and switched
on. Approval stays pinned to the sha256 of every file either way, and only an
explicit user action can create, change or delete a server. See docs/MCP_BUILDER.md for the user guide and the
threat model.
"""
