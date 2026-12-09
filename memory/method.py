"""The evidence memory: quoted facts and original speech; extraction and embedding belong to the caller."""


from __future__ import annotations

import contextlib
import copy
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from memory.base import MemoryMethod, _HISTORICAL, _kind, _stamp, _text, tokenize
from memory.store import VECTOR_SUFFIX, VectorBlob, _read_sidecar, _replace_file, _same_vector, sidecar_files
from contract.templates import speaker_name, when_phrase
from hearthside.config import DEFAULT_PERSONA_NAME

# Assistant label of embedded documents (set by runtime.install from "persona_name").
PERSONA_NAME = DEFAULT_PERSONA_NAME


class EvidenceMemory(MemoryMethod):
    """Facts backed by quoted speech, plus hybrid original-event retrieval."""
    _SELF_SUBJECTS = {"user", "assistant"}
    _UNUSABLE = {"invalid", "deleted", "rejected"}

    def __init__(self, events, records, vectors=None, *, _trusted=False):
        # _trusted: the caller hands over fresh objects it never touches again (reload, ingest), so the
        # defensive deep copies are skipped: at 12,000 vectors they cost seconds per ingest (2026-10).
        if vectors is not None and not isinstance(vectors, Mapping):
            raise TypeError("the evidence memory requires precomputed vector mappings, not callbacks")
        if isinstance(records, list):
            facts = list(records)
        elif isinstance(records, Mapping):
            facts = records.get("facts", [])
        else:
            raise TypeError("records must contain a facts list")
        keep = (lambda value: value) if _trusted else copy.deepcopy
        source_records = {"facts": keep(list(facts))}
        if isinstance(records, Mapping) and "metadata" in records:
            source_records["metadata"] = keep(records["metadata"])
        super().__init__(keep(events), source_records, keep(vectors) if vectors is not None else None)
        self._vector_blob = None       # persist's sidecar buffer, carried across ingest
        self._positions = {event["id"]: i for i, event in enumerate(self.events)}
        self._fact_by_id = {item["id"]: item for item in self.fact_items}
        self._older = defaultdict(set)
        self._newer = defaultdict(set)
        self._ambiguous_replacements = defaultdict(set)
        self._build_corrections()
        # A retracted fact also withdraws the claims it supersedes: they are never asserted again.
        self._forgotten = set()
        for fact in self.fact_items:
            if self._retracted(fact):
                self._forgotten.add(fact["id"])
                self._forgotten.update(self._older[fact["id"]])

    def _normalise_records(self, records):
        facts = super()._normalise_records(records)
        accepted = []
        for fact in facts:
            reason = self._provenance_error(fact)
            if reason:
                self.excluded_records.append({"id": fact["id"], "reason": reason})
            else:
                accepted.append(fact)
        return accepted

    def _provenance_error(self, fact):
        quotes = fact.get("quotes")
        if not isinstance(quotes, list) or not quotes:
            return "the evidence memory requires literal speaker-attributed quotation evidence"
        speakers = set()
        for quote in quotes:
            if not isinstance(quote, dict):
                return "invalid quote object"
            source_id, speaker, text = (quote.get(k) for k in ("source_id", "speaker", "quote"))
            if source_id not in fact["source_ids"] or speaker not in {"user", "assistant"}:
                return "unknown or non-dialogue quote provenance"
            source = self.event_by_id[source_id]
            if not isinstance(text, str) or not text.strip() or text not in _text(source.get(speaker)):
                return "quote is not literal text from the attributed source speaker"
            speakers.add(speaker)
        kind = _kind(fact.get("fact_type", "user_fact"))
        if kind == "user_fact" and ("user" not in speakers or fact.get("source_kind") not in {"user", "mixed"}):
            return "an assistant assertion cannot establish a user fact"
        if kind == "assistant_commitment" and "assistant" not in speakers:
            return "assistant commitment lacks assistant speech evidence"
        if _kind(fact.get("status")) in self._UNUSABLE:
            return "invalid or deleted fact"
        for key in ("subject", "predicate", "value"):
            if not isinstance(fact.get(key), str) or not fact[key].strip():
                return "missing structured fact " + key
        return None

    def _order(self, fact):
        return (max((_stamp(self.event_by_id[i].get("time")) for i in fact["source_ids"]), default=0),
                max((self._positions[i] for i in fact["source_ids"]), default=-1),
                _stamp(fact.get("date")))

    @staticmethod
    def _relation(fact):
        # Never equate aliases, first names, shared friends, or matching values.
        return (_text(fact.get("subject")).casefold(), _kind(fact.get("predicate")))

    def _link(self, older, newer):
        if older["id"] == newer["id"] or self._relation(older) != self._relation(newer):
            return
        if self._order(older) > self._order(newer):
            return
        self._older[newer["id"]].add(older["id"])
        self._newer[older["id"]].add(newer["id"])

    def _build_corrections(self):
        ordered = sorted(self.fact_items, key=lambda item: (self._order(item), item["id"]))
        prior = defaultdict(list)
        for fact in ordered:
            links = fact.get("supersedes", [])
            if isinstance(links, str):
                links = [links]
            for fact_id in links:
                old = self._fact_by_id.get(fact_id)
                if old:
                    self._link(old, fact)
            subject, predicate = self._relation(fact)
            # "replaces_prior" is extraction evidence of correction, not an excuse to collapse every
            # property to its newest observed value: a repeated display name proves no identity.
            if fact.get("replaces_prior") is True and subject in self._SELF_SUBJECTS:
                for old in prior[(subject, predicate)]:
                    if self._order(old) < self._order(fact):
                        self._link(old, fact)
            elif fact.get("replaces_prior") is True and not self._older[fact["id"]]:
                # The schema has no reliable person/entity type: retain competing evidence and surface
                # uncertainty instead of treating both as settled or guessing identity.
                for old in prior[(subject, predicate)]:
                    if self._order(old) < self._order(fact):
                        self._ambiguous_replacements[fact["id"]].add(old["id"])
                        self._ambiguous_replacements[old["id"]].add(fact["id"])
            prior[(subject, predicate)].append(fact)

    def _evidence_ids(self, fact_id):
        seen, pending = set(), [fact_id]
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            pending.extend(self._older[current] | self._newer[current]
                           | self._ambiguous_replacements[current])
        return seen

    # ---- Prompt rendering: plain speech, not ids or state labels ----
    # Perceived times, the configured user name, the literal quotes and correction notes reach the prompt.
    # The memory block has one rendering language (English) for every caller.
    _STATUS_NOTES = {"retracted": " (later taken back; it does not count)", "uncertain": " (uncertain even then)",
                     "superseded": " (later corrected)", "other": " (no longer counts)"}

    @staticmethod
    def _when(value, now, lang):
        text = str(value or "").strip()
        # A bare date carries no clock time: never attach a time of day to it.
        return when_phrase(text, now, lang, date_only=len(text) <= 10)

    @staticmethod
    def _quoted(text):
        return '"' + _text(text) + '"'

    @staticmethod
    def _retracted(fact) -> bool:
        """He asked her to forget this: it may never be retrieved or asserted as a fact again."""
        return _kind(fact.get("status", "active")) == "retracted"

    def _is_forgotten(self, fact) -> bool:
        """Retracted itself, or withdrawn by a retraction that superseded it."""
        return fact["id"] in self._forgotten or self._retracted(fact)

    @staticmethod
    def _forget_note(fact) -> str:
        """The only trace a retracted claim may leave: the forget request itself, never the forgotten value."""
        topic = next((_text(entity) for entity in fact.get("entities") or [] if _text(entity)), "")
        topic = topic or _text(fact.get("subject")) or "this"
        return (f"(He asked me to forget what he once said about {topic}; it is not something I know now, "
                "and I never bring it up as a fact.)")

    def _state_note(self, fact, lang):
        if self._newer[fact["id"]]:
            return " (later corrected; the current version follows)"
        if self._ambiguous_replacements[fact["id"]]:
            return " (one of these may be a correction; not confirmed)"
        status = _kind(fact.get("status", "active"))
        if status != "active":
            return self._STATUS_NOTES.get(status, self._STATUS_NOTES["other"])
        if fact.get("valid_to"):
            return " (how it was then; it may have changed)"
        return ""

    def _fact_lines(self, fact, now, user_name, lang):
        quotes = [q for q in fact.get("quotes") or [] if isinstance(q, dict)]
        first = self.event_by_id.get(quotes[0].get("source_id")) if quotes else None
        when = self._when(first.get("time") if first else fact.get("date"), now, lang)
        sep = ", "
        heard = [self._quoted(q.get("quote")) for q in quotes if q.get("speaker") == "user"]
        mine = [self._quoted(q.get("quote")) for q in quotes if q.get("speaker") == "assistant"]
        name = speaker_name("user", user_name, lang)
        gist = _text(fact.get("text")) or " | ".join(_text(fact.get(k)) for k in ("subject", "predicate", "value"))
        if heard:
            head = f"{when}, {name} said: " + sep.join(heard)
            if mine:
                head += "; I said: " + sep.join(mine)
        elif mine:
            head = (f"{when}, I said myself: " + sep.join(mine)
                    + " (my own words, not a fact about him)")
        else:
            head = None
        if head is None:
            lines = [f"{when}, noted: " + gist]
        else:
            lines = [head, f"  (gist: {gist})"]
        lines[-1] += self._state_note(fact, lang)
        return lines

    def _fact_packet(self, seed, historical, now=None, user_name="User", lang="en"):
        ids = self._evidence_ids(seed["id"])
        facts = [self._fact_by_id[i] for i in ids]
        # A retracted claim is not evidence: it never appears as a fact, only as the forget request.
        forgotten = [fact for fact in facts if self._is_forgotten(fact)]
        facts = [fact for fact in facts if not self._is_forgotten(fact)]
        # Chronological, so a corrected claim is always followed by its correction.
        facts.sort(key=lambda item: (self._order(item), item["id"]))
        sources = list(dict.fromkeys(i for fact in facts for i in fact["source_ids"]))
        lines = [line for fact in facts for line in self._fact_lines(fact, now, user_name, lang)]
        lines.extend(dict.fromkeys(self._forget_note(fact) for fact in forgotten))
        return {"id": seed["id"], "member_ids": [f["id"] for f in facts],
                "kind": "quoted_fact_evidence", "date": seed.get("date", ""),
                "source_ids": sources, "text": "\n".join(lines)}

    @staticmethod
    def _excerpt(text, query, limit=1000, marker="[excerpt]"):
        """Return an exact contiguous speaker excerpt, with explicit cut markers."""
        text = _text(text)
        if len(text) <= limit:
            return text
        terms = set(tokenize(query))
        # Sentence/paragraph starts avoid chopping an opening negation whenever
        # possible. Never synthesize or paraphrase a source utterance.
        boundaries = [0] + [m.end() for m in re.finditer(r"[\n。！？.!?]\s*", text)]
        candidates = []
        for start in boundaries:
            fragment = text[start:start + limit]
            score = len(terms.intersection(tokenize(fragment)))
            candidates.append((score, -start, start))
        start = max(candidates)[2]
        end = min(len(text), start + limit)
        return (marker if start else "") + text[start:end] + (marker if end < len(text) else "")

    def _event_packet(self, event_item, query, now=None, user_name="User", lang="en"):
        event = self.event_by_id[event_item["id"]]
        marker = "[excerpt]"
        when = self._when(event.get("time"), now, lang)
        name = speaker_name("user", user_name, lang)
        # The internal interrupt marker never belongs in speech shown to the model.
        heard = _text(event.get("user")).lstrip("&")
        said = _text(event.get("assistant"))
        lines = []
        if heard:
            lines.append(f"{when}, {name} said: "
                         + self._quoted(self._excerpt(heard, query, marker=marker)))
            if said:
                lines.append("I replied: "
                             + self._quoted(self._excerpt(said, query, marker=marker)))
        elif said:
            lines.append(f"{when}, I said: "
                         + self._quoted(self._excerpt(said, query, marker=marker)))
        # When an original turn contains an explicitly superseded fact, retrieve
        # its corrective evidence with it even if the query names only old data.
        correction_ids = set()
        for fact in self.fact_items:
            if self._is_forgotten(fact):
                continue      # a forgotten claim never comes back with its event
            if event["id"] in fact["source_ids"] and (self._newer[fact["id"]]
                                                      or self._ambiguous_replacements[fact["id"]]):
                correction_ids.update(self._evidence_ids(fact["id"]))
        sources = [event["id"]]
        for ident in sorted(correction_ids, key=lambda i: (self._order(self._fact_by_id[i]), i)):
            fact = self._fact_by_id[ident]
            if self._is_forgotten(fact):
                continue
            lines.extend(self._fact_lines(fact, now, user_name, lang))
            sources.extend(fact["source_ids"])
        notes = [self._forget_note(fact) for fact in self.fact_items
                 if event["id"] in fact["source_ids"] and self._is_forgotten(fact)]
        lines.extend(dict.fromkeys(notes))
        return dict(event_item, text="\n".join(lines), source_ids=list(dict.fromkeys(sources)),
                    member_ids=[event["id"], *sorted(correction_ids)])

    @staticmethod
    def _pack_complete(packets, budget):
        chunks, sources, selected, skipped = [], [], [], []
        remaining = budget
        for packet in packets:
            block = ("\n\n" if chunks else "") + packet["text"]
            # A claim must never squeeze out its evidence or its correction.
            # Skip an oversized packet; later compact packets may still fit.
            if len(block) > remaining:
                skipped.append(packet["id"])
                continue
            chunks.append(block)
            remaining -= len(block)
            sources.extend(packet["source_ids"])
            selected.extend(packet.get("member_ids", [packet["id"]]))
        return "".join(chunks), list(dict.fromkeys(sources)), list(dict.fromkeys(selected)), skipped

    @classmethod
    def render(cls, packets, budget_chars):
        """Pack rendered packets into budget_chars, half of it reserved for speech; same rule as retrieve()."""
        budget = max(0, int(budget_chars))
        packets = packets or {}
        event_packets = list(packets.get("events", []))
        text, sources, selected, skipped = cls._pack_complete(event_packets, budget // 2)
        fact_packets = [p for p in packets.get("facts", []) if not set(p["member_ids"]).issubset(selected)]
        fact_group_count = len(fact_packets)

        def append_packets(candidates):
            nonlocal text, sources, selected, skipped
            available = max(0, budget - len(text) - (2 if text else 0))
            extra, new_sources, new_selected, new_skipped = cls._pack_complete(candidates, available)
            if extra:
                text += ("\n\n" if text else "") + extra
            sources = list(dict.fromkeys(sources + new_sources))
            selected = list(dict.fromkeys(selected + new_selected))
            skipped.extend(new_skipped)
        append_packets(fact_packets)
        append_packets([p for p in event_packets if p["id"] not in selected])
        skipped = list(dict.fromkeys(ident for ident in skipped if ident not in selected))
        return {"text": text, "source_ids": sources, "selected_record_ids": selected,
                "skipped_oversize_packet_ids": skipped, "fact_group_count": fact_group_count,
                "budget_chars": budget, "returned_chars": len(text)}

    def retrieve(self, query, budget_chars=8000, now=None, user_name="User", lang="en", exclude_ids=None,
                 fact_packets=6, event_candidates=8):
        """Hybrid retrieval as natural language: {text, source_ids, packets, diagnostics}; see _retrieval_result."""
        if not isinstance(query, str):
            raise TypeError("query must be text")
        budget = max(0, int(budget_chars))
        fact_limit = max(0, int(fact_packets))
        event_limit = max(0, int(event_candidates))
        lang = str(lang or "en").strip().lower()   # echoed in the diagnostics; the block is English
        excluded_ids = set(exclude_ids or ())
        self._query_vector = self._get_query_vector(query)
        historical = bool(_HISTORICAL.search(query))
        fact_packets, seen = [], set()
        for fact, _ in self._rank(self.fact_items, query, hybrid=True) if fact_limit else ():
            if fact["id"] in seen or self._is_forgotten(fact):
                continue
            packet = self._fact_packet(fact, historical, now, user_name, lang)
            seen.update(packet["member_ids"])
            fact_packets.append(packet)
            if len(fact_packets) >= fact_limit:
                break
        ranked_events = [item for item, _ in self._rank(self.event_items, query, hybrid=True)[:event_limit]]
        excluded = [item["id"] for item in ranked_events if item["id"] in excluded_ids]
        event_packets = [self._event_packet(item, query, now, user_name, lang)
                         for item in ranked_events if item["id"] not in excluded_ids]
        packets = {"events": event_packets, "facts": fact_packets}
        # Reserve half the prompt capacity for original speech before any derived claim; unused
        # capacity can be borrowed, so a tiny corpus does not waste it.
        rendered = self.render(packets, budget)
        return self._retrieval_result(rendered, packets, fact_packets, event_packets, budget, fact_limit,
                                       event_limit, historical, excluded, lang, user_name)

    def _retrieval_result(self, rendered, packets, fact_packets, event_packets, budget, fact_limit,
                           event_limit, historical, excluded, lang, user_name):
        """The (text, source_ids, packets, diagnostics) result of one retrieval."""
        return {"text": rendered["text"], "source_ids": rendered["source_ids"], "packets": packets, "diagnostics": {
            "budget_chars": budget, "returned_chars": len(rendered["text"]),
            "selected_record_ids": rendered["selected_record_ids"], "truncated_record_ids": [],
            "skipped_oversize_packet_ids": rendered["skipped_oversize_packet_ids"],
            "event_count": len(self.safe_events), "excluded_event_count": len(self.events) - len(self.safe_events),
            "facts_available": len(self.facts),
            "excluded_records": self.excluded_records,
            "semantic_query_available": self._query_vector is not None,
            "retrieval_mode": "BM25+vector_RRF" if self._query_vector is not None else "BM25",
            "semantic_backend": self._last_semantic_backend if self._query_vector is not None else None,
            "historical_query": historical, "fact_group_count": rendered["fact_group_count"],
            "original_event_candidates": len(event_packets),
            "fact_packets_limit": fact_limit, "event_candidates_limit": event_limit,
            "excluded_in_window_event_ids": excluded,
            "original_evidence_reserved_chars": budget // 2,
            "correction_links": sum(map(len, self._newer.values())),
            "unresolved_replacement_pairs": sum(map(len, self._ambiguous_replacements.values())) // 2,
            "person_alias_merges": 0,
            "render": {"style": "natural", "language": lang, "user_name": user_name},
        }}

    def ingest(self, events, records, vectors=None):
        """Merge caller-extracted facts/vectors in memory (no APIs): identical IDs are idempotent, conflicts need a new ID."""
        if not isinstance(records, Mapping):
            raise TypeError("incremental records must be a facts mapping")
        def merge(old, new, label):
            output = {item["id"]: item for item in old}      # this model's own items: read, never changed
            added = 0
            for item in new:
                ident = item.get("id")
                if not ident:
                    raise ValueError(label + " needs a nonempty id")
                if ident in output and output[ident] != item:
                    raise ValueError("Conflicting " + label + " id: " + ident)
                if ident not in output:
                    output[ident] = copy.deepcopy(item)
                    added += 1
            return list(output.values()), added
        merged_events, event_count = merge(self.events, events, "event")
        merged_facts, fact_count = merge(self.records["facts"], records.get("facts", []), "fact")
        current = self._vector_payload(self.vectors)
        incoming = self._vector_payload(vectors)
        for kind in ("documents", "queries"):
            for ident, value in incoming[kind].items():
                if ident in current[kind]:
                    if not _same_vector(current[kind][ident], value):
                        raise ValueError("Conflicting vector for " + ident)
                    continue
                current[kind][ident] = [float(v) for v in value]
        replacement = type(self)(merged_events, {"facts": merged_facts}, current, _trusted=True)
        replacement._vector_blob = self._vector_blob
        # the recall indexes (vector matrix, lexical counters) extend themselves with the new items
        replacement._vector_index, replacement._lexical_cache = self._vector_index, self._lexical_cache
        self.__dict__.clear()
        self.__dict__.update(replacement.__dict__)
        return {"events_added": event_count, "facts_added": fact_count}

    @staticmethod
    def _vector_payload(vectors):
        """{"documents": {id: vector}, "queries": {query: vector}} as new dicts over the same vectors
        (nothing mutates a stored vector; a deep copy here cost seconds per call at scale)."""
        if vectors is None:
            return {"documents": {}, "queries": {}}
        if not isinstance(vectors, Mapping):
            raise TypeError("the evidence memory requires precomputed vector mappings")
        documents = vectors.get("documents", vectors.get("vectors"))
        if documents is None:
            documents = {k: v for k, v in vectors.items() if k not in {"queries", "__queries__"}}
        queries = vectors.get("__queries__", vectors.get("queries", {}))
        return {"documents": dict(documents), "queries": dict(queries)}

    def persist(self, path):
        """Write the snapshot: events and facts as JSON, the document vectors in the binary sidecar beside it
        (see VectorBlob)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        vectors = self._vector_payload(self.vectors)
        documents = vectors["documents"]
        stale = {file.name: file for file in sidecar_files(target)}
        if not documents:
            stored = vectors
            self._vector_blob = None
        else:
            dims = len(next(iter(documents.values())))
            blob = self._vector_blob
            if blob is None or blob.dims != dims or not blob.covers(documents):
                blob = VectorBlob(dims)
            blob.extend(documents)                   # only the rows not stored yet
            self._vector_blob = blob
            digest = blob.digest()
            sidecar = target.with_name(f"{target.stem}.vectors-{digest[:16]}{VECTOR_SUFFIX}")
            if sidecar.name not in stale:            # unchanged vectors: the file on disk is already this one
                _replace_file(sidecar, bytes(blob.buf))
            stale.pop(sidecar.name, None)
            stored = {"queries": vectors["queries"],
                      "sidecar": {"file": sidecar.name, "sha256": digest, "dimensions": blob.dims,
                                  "count": len(blob), "ids": list(blob.ids)}}
        payload = {"format_version": self.format_version, "events": self.events,
                   "records": self.records, "vectors": stored}
        # serialise once, then write the whole text (json.dump streams many small writes).
        _replace_file(target, json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False))
        for file in stale.values():                  # sidecars no snapshot names any more
            with contextlib.suppress(OSError):
                file.unlink()

    @classmethod
    def reload(cls, path, vectors=None):
        path = Path(path)
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if payload.get("format_version") != cls.format_version:
            raise ValueError("Unsupported evidence memory artifact")
        stored, blob = payload.get("vectors"), None
        if vectors is None and isinstance(stored, Mapping) and isinstance(stored.get("sidecar"), Mapping):
            blob, stored = _read_sidecar(path, stored)
        model = cls(payload["events"], payload["records"], vectors if vectors is not None else stored,
                    _trusted=vectors is None)
        model._vector_blob = blob
        return model

    save = persist
    load = reload
