"""Hearthside's MCP server builder: what she writes for herself under servers/<name>/.

A generated server is a draft on disk — not registered, not running — until the user reads the code and approves it
on the Setup page. Approval is pinned to the sha256 of every file, and only an explicit user action can create,
change or approve a server. See docs/MCP_BUILDER.md for the user guide and the threat model.
"""
