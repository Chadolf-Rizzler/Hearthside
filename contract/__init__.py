"""Shared output contract for Hearthside: the emotion, marker, parsing and template modules both
parsers (the brain and the speech gateway) import, so one model output parses the same on both sides."""


from __future__ import annotations


CONTRACT_VERSION = "po-3"

__all__ = ["CONTRACT_VERSION"]
