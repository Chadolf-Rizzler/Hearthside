"""Deterministic evidence memory: shared artifacts and recall, with no model calls or network I/O."""


from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping

from memory.store import VectorIndex, _cosine, _np


_REJECTED_SOURCES = {
    "operator", "operator_cue", "cue", "injection", "inject", "context_inject",
    "context_injection", "reflection", "thinking", "speculation", "system",
    "system_prompt", "recalled_memory", "memory", "persona", "canon",
}
_REJECTED_FACT_TYPES = _REJECTED_SOURCES | {
    "hypothesis", "assistant_speculation", "fiction", "character_canon",
}
_HISTORICAL = re.compile(
    r"\b(before|previous(?:ly)?|earlier|original(?:ly)?|used to|back then|"
    r"history|historical|changed|change|old|past|when did|timeline|first)\b"
    r"|以前|之前|当时|當時|原来|原來|最初|曾经|曾經|過去|昔|変更|変わ",
    re.IGNORECASE,
)
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
_WORDS = re.compile(r"[a-z0-9]+(?:'[a-z]+)?", re.IGNORECASE)
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "did", "do",
    "does", "for", "from", "had", "has", "have", "how", "i", "in", "is",
    "it", "me", "my", "of", "on", "or", "s", "that", "the", "their", "this",
    "to", "was", "were", "what", "when", "where", "which", "who", "with", "you",
    "your", "remember", "recall", "tell", "about", "we", "our", "said",
}


def tokenize(text: str) -> list[str]:
    """English words plus overlapping CJK unigrams/bigrams; no external tokenizer."""
    value = str(text).casefold()
    tokens = [word for word in _WORDS.findall(value) if word not in _STOP]
    for run in _CJK.findall(value):
        tokens.extend(run)
        tokens.extend(run[index:index + 2] for index in range(len(run) - 1))
    return tokens


def _stamp(value: Any) -> float:
    if not value:
        return 0.0
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _kind(value: Any) -> str:
    return str(value or "conversation").casefold().replace("-", "_").replace(" ", "_")


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class MemoryMethod:
    """Shared artifacts and deterministic selection; ``vectors`` maps ids to vectors and no API client is made."""

    format_version = 1

    def __init__(self, events: list[dict], records: Any, vectors: Any = None):
        self.events = [dict(event) for event in events]
        self.records = records or {}
        self.vectors = vectors
        self.event_by_id: dict[str, dict] = {}
        for event in self.events:
            event_id = str(event.get("id", ""))
            if not event_id or event_id in self.event_by_id:
                raise ValueError("Every event needs a unique, nonempty id")
            event["id"] = event_id
            self.event_by_id[event_id] = event
        self.safe_events = [event for event in self.events if self._safe_event(event)]
        self.safe_event_ids = {event["id"] for event in self.safe_events}
        self.excluded_records: list[dict] = []
        self.facts = self._normalise_records(self.records)
        self.event_items = [self._event_item(event) for event in self.safe_events]
        self.fact_items = [self._fact_item(record) for record in self.facts]
        self._query_vector = None
        # (per-item token counts, document frequency, total length) per exact id tuple; a set that grew by
        # ingest extends its entry instead of re-tokenizing everything. Carried across ingest.
        self._lexical_cache: dict[tuple[str, ...], tuple[list[Counter], Counter, int]] = {}
        self._vector_index: VectorIndex | None = None       # built on first recall, carried across ingest
        self._last_semantic_backend: str | None = None       # "numpy" | "python" for the last hybrid ranking

    @staticmethod
    def _safe_event(event: dict) -> bool:
        return _kind(event.get("source_kind")) not in _REJECTED_SOURCES

    def _normalise_records(self, records: Any) -> list[dict]:
        if isinstance(records, list):
            facts = list(records)
        elif isinstance(records, dict):
            facts = records.get("facts", [])
        else:
            raise TypeError("records must be a dict with a facts list or a flat list")
        output: list[dict] = []
        seen = set(self.event_by_id)
        for index, source in enumerate(facts):
            record = dict(source)
            record_id = str(record.get("id") or f"fact_{index:06d}")
            if record_id in seen:
                raise ValueError(f"Duplicate event/record id: {record_id}")
            seen.add(record_id)
            ids = record.get("source_ids", [])
            if isinstance(ids, str):
                ids = [ids]
            ids = list(dict.fromkeys(str(value) for value in ids))
            reason = None
            if not ids or any(value not in self.safe_event_ids for value in ids):
                reason = "missing, unknown, or excluded source evidence"
            elif _kind(record.get("source_kind")) in _REJECTED_SOURCES:
                reason = "excluded source kind"
            elif _kind(record.get("fact_type", "user_fact")) in _REJECTED_FACT_TYPES:
                reason = "speculation, persona, or operator cue is not an observed fact"
            if reason:
                self.excluded_records.append({"id": record_id, "reason": reason})
                continue
            record["id"] = record_id
            record["source_ids"] = ids
            record.setdefault("status", "active")
            record.setdefault("date", record.get("timestamp") or record.get("event_time") or
                              max((self.event_by_id[value].get("time", "") for value in ids), key=_stamp))
            record.setdefault("source_kind", "conversation")
            record.setdefault("entities", [])
            output.append(record)
        return output

    def _event_item(self, event: dict) -> dict:
        user, assistant = _text(event.get("user")), _text(event.get("assistant"))
        body = f"User: {user}"
        if assistant:
            body += f"\nAssistant: {assistant}"
        return {
            "id": event["id"], "text": body, "source_ids": [event["id"]],
            "date": event.get("time", ""), "kind": "original_event", "entities": [],
            "source_kind": event.get("source_kind", "conversation"),
        }

    @staticmethod
    def _fact_item(record: dict) -> dict:
        item = dict(record)
        if not item.get("text"):
            item["text"] = " ".join(_text(item.get(key)) for key in ("subject", "predicate", "value")).strip()
        item["text"] = _text(item["text"])
        item["kind"] = "fact"
        entities = item.get("entities", [])
        if isinstance(entities, str):
            entities = [entities]
        item["entities"] = list(dict.fromkeys(_text(entity).casefold() for entity in entities if _text(entity)))
        for key in ("subject", "value"):
            value = _text(item.get(key)).casefold()
            if value and value not in item["entities"]:
                item["entities"].append(value)
        return item

    def _bm25(self, items: list[dict], query: str) -> dict[str, float]:
        if not items:
            return {}
        key = tuple(item["id"] for item in items)
        entry = self._lexical_cache.get(key)
        if entry is None:
            # A set that grew (ingest appends) extends its earlier entry: the counters already made are reused.
            base = next((k for k in self._lexical_cache if len(k) < len(key) and key[:len(k)] == k), None)
            if base is not None:
                counts, frequency, total = self._lexical_cache.pop(base)
                counts, frequency, start = list(counts), Counter(frequency), len(base)
            else:
                counts, frequency, total, start = [], Counter(), 0, 0
            for item in items[start:]:
                count = Counter(tokenize(item["text"] + " " + " ".join(item.get("entities", []))))
                counts.append(count)
                frequency.update(count.keys())
                total += sum(count.values())
            entry = self._lexical_cache[key] = (counts, frequency, total)
        counts, frequency, total = entry
        average = total / len(items) or 1.0
        result = {}
        terms = set(tokenize(query))
        for item, count in zip(items, counts, strict=False):
            size = sum(count.values())
            score = 0.0
            for term in terms:
                term_count = count.get(term, 0)
                if not term_count:
                    continue
                inverse = math.log(1 + (len(items) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                score += inverse * term_count * 2.2 / (term_count + 1.2 * (0.25 + 0.75 * size / average))
            if score > 0:
                result[item["id"]] = score
        return result

    def _get_document_vector(self, item_id: str):
        if self.vectors is None:
            return None
        if isinstance(self.vectors, Mapping):
            documents = self.vectors.get("documents", self.vectors.get("vectors", self.vectors))
            return documents.get(item_id)
        return self.vectors.get(item_id)

    def _get_query_vector(self, query: str):
        if self.vectors is None:
            return None
        if isinstance(self.vectors, Mapping):
            queries = self.vectors.get("__queries__", self.vectors.get("queries", {}))
            return queries.get(query)
        callback = getattr(self.vectors, "embed_query", None)
        return callback(query) if callback else None

    def _vector_scores(self):
        """(VectorIndex, cosine per row) for the query vector over every stored document vector, or None
        when the per-item Python path must be used: no numpy, or vectors not a mapping."""
        if _np is None or self._query_vector is None or not isinstance(self.vectors, Mapping):
            return None
        documents = self.vectors.get("documents", self.vectors.get("vectors", self.vectors))
        if not isinstance(documents, Mapping) or not documents:
            return None
        index = self._vector_index
        if index is None or not index.covers(documents):
            index = None
            seed = getattr(self, "_vector_blob", None)      # the persisted float32 rows, when a snapshot kept them
            if seed is not None and seed.ids and all(ident in documents for ident in seed.ids):
                index = VectorIndex(seed.dims, capacity=len(seed.ids) + 256)
                index.append_rows(list(seed.ids), _np.frombuffer(bytes(seed.buf), dtype="<f4").reshape(len(seed.ids), seed.dims))
            else:
                index = VectorIndex(len(next(iter(documents.values()))), capacity=len(documents) + 256)
        try:
            index.extend(documents)
        except (TypeError, ValueError):
            return None                                     # a malformed vector: the Python path skips it
        self._vector_index = index
        scores = index.scores(self._query_vector)
        return None if scores is None else (index, scores)

    def _rank(self, items: list[dict], query: str, hybrid: bool = False) -> list[tuple[dict, float]]:
        lexical = self._bm25(items, query)
        if not hybrid or self._query_vector is None:
            scored = [(item, lexical.get(item["id"], 0.0)) for item in items]
        else:
            semantic = {}
            fast = self._vector_scores()
            if fast is not None:
                index, scores = fast
                self._last_semantic_backend = "numpy"
                for item in items:
                    row = index.index.get(item["id"])
                    if row is not None and scores[row] > 0:
                        semantic[item["id"]] = scores[row]
            else:
                self._last_semantic_backend = "python"
                for item in items:
                    vector = self._get_document_vector(item["id"])
                    if vector is not None:
                        score = _cosine(vector, self._query_vector)
                        if score > 0:
                            semantic[item["id"]] = score
            fused: dict[str, float] = defaultdict(float)
            for scores in (lexical, semantic):
                for rank, (item_id, _) in enumerate(sorted(scores.items(), key=lambda pair: (-pair[1], pair[0])), 1):
                    fused[item_id] += 1.0 / (60 + rank)
            scored = [(item, fused.get(item["id"], 0.0)) for item in items]
        return sorted((pair for pair in scored if pair[1] > 0), key=lambda pair: (-pair[1], pair[0]["id"]))
