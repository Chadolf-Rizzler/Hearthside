"""The job journal: one durable file per archived event, recording every stage it reached (no API on archive)."""


from __future__ import annotations

import contextlib
import copy
import os
import re
from datetime import datetime

from memory.method import EvidenceMemory
from memory.store import DIMENSIONS, DISPATCH_STATES, RESTART_ERROR, transient_failure
from memory.store import (
    _compact_rejections,
    _digest,
    _epoch,
    _iso,
    _now,
    _read,
    _vectors,
    _write,
    event_document,
    record_document,
)


class JobOpsMixin:
    """The runtime's job journal (see the module docstring)."""

    _TOTAL_KEYS = ("complete", "quarantined_facts", "attempts", "recovered")

    @staticmethod
    def _count_job(totals, job):
        record = job.get("auto_retry") or {}
        totals["complete"] += 1
        totals["quarantined_facts"] += len(job.get("quarantined") or [])
        totals["attempts"] += len(record.get("attempts") or [])
        totals["recovered"] += bool(record.get("recovered_at"))

    def _load_totals(self):
        """The counts status reports for archived jobs; rebuilt once from the archive when missing."""
        try:
            stored = _read(self.totals_path)
            return {key: int(stored.get(key, 0)) for key in self._TOTAL_KEYS}
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        totals = dict.fromkeys(self._TOTAL_KEYS, 0)
        if self.done_dir.is_dir():
            for path in self.done_dir.glob("*.json"):
                if path.name == self.totals_path.name:
                    continue
                with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                    self._count_job(totals, _read(path))
            if totals["complete"]:
                _write(self.totals_path, totals)
        return totals

    def _archive_job(self, path, job, write_totals=True):
        """A finished job file moves under jobs/completed, so the worker and status read only pending
        work; totals.json keeps the counts status reports (a batch writes it once at the end)."""
        self.done_dir.mkdir(exist_ok=True)
        destination = self.done_dir / path.name
        if destination.exists():
            path.unlink()
        else:
            os.replace(path, destination)
        self._count_job(self._totals, job)
        if write_totals:
            _write(self.totals_path, self._totals)

    def _scan_query_cache(self):
        """Discard query-cache entries that did not complete: the next identical query simply embeds again."""
        stale = 0
        for path in self.queries_dir.glob("*.json"):
            try:
                state = _read(path).get("state")
            except (OSError, ValueError, AttributeError):
                state = None
            if state != "complete":
                try:
                    path.unlink()
                    stale += 1
                except OSError:
                    pass
        if stale:
            self.startup_notes.append(f"{stale} unfinished query embedding(s) from an earlier run discarded; "
                                      "they embed again on demand")
        return set()

    def _mark_dirty(self):
        if self._dirty_since is None:
            self._dirty_since = self.clock()

    def _persist_allowed(self):
        if self.persist_gate is None:
            return True
        try:
            if self.persist_gate():
                return True
        except Exception:
            return True
        return (self.clock() - self._dirty_since) >= self.persist_delay_s

    def _persist_due_in(self):
        """Seconds until a deferred snapshot write is forced; None when nothing waits."""
        with self._lock:
            if self._dirty_since is None:
                return None
            return max(0.0, round(self.persist_delay_s - (self.clock() - self._dirty_since), 1))

    def settle(self, force=False):
        """Write the snapshot once for the ingested batch and complete those jobs; False while a turn runs."""
        with self._lock:
            if self._dirty_since is None:
                return True
            if not force and not self._persist_allowed():
                return False
            self.model.persist(self.state_path)
            batch, self._ingested, self._dirty_since = self._ingested, [], None
            for path, job in batch:
                job.update(state="complete", completed_at=_now())
                if (job.get("auto_retry") or {}).get("active"):
                    job["auto_retry"] = dict(job["auto_retry"], active=False, recovered_at=job["completed_at"])
                    if self._retry_note == (path.name, self._last_error):
                        # The failure this job's retry announced is resolved and no later error replaced it.
                        self._last_error = self._retry_note = None
                _write(path, job)
                self._archive_job(path, job, write_totals=False)
            if batch:
                _write(self.totals_path, self._totals)
            return True

    def _recover_jobs(self):
        changed, archived = False, 0
        for path in sorted(self.jobs_dir.glob("*.json")):
            job = _read(path)
            if job["state"] in DISPATCH_STATES:
                # A dispatch cut by a restart: retried automatically when enabled, else blocked.
                if self._schedule_retry(path, job, RESTART_ERROR) is None:
                    job.update(state="blocked", error=RESTART_ERROR, blocked_at=_now())
                _write(path, job)
            elif job["state"] == "retry_wait":
                if self.auto_retry["enabled"]:
                    self._retry_due[path.name] = _epoch((job.get("auto_retry") or {}).get("next_due_at"))
                else:
                    # Automatic retry was switched off: the job blocks for the operator, as before.
                    job["auto_retry"] = dict(job.get("auto_retry") or {}, active=False)
                    job.update(state="blocked", blocked_at=_now())
                    _write(path, job)
            event = job["event"]
            existing = self.model.event_by_id.get(event["id"])
            if existing is None:
                self.model.ingest([event], {"facts": []})
                changed = True
            elif existing != event:
                raise ValueError("Journal evidence conflicts with snapshot: " + event["id"])
            if job["state"] == "complete":
                # settle writes "complete" before moving the file into jobs/completed: a stop
                # between the two leaves it here, and the move is finished on this start.
                self._archive_job(path, job, write_totals=False)
                archived += 1
        if changed:
            self.model.persist(self.state_path)
        if archived:
            _write(self.totals_path, self._totals)
            self.startup_notes.append(f"{archived} finished memory job file(s) moved to jobs/completed")

    def recover_orphans(self):
        """Recover jobs a dead worker left mid-dispatch; same work as _recover_jobs, 0 while a write runs."""
        if not self._worker_lock.acquire(blocking=False):
            return 0
        try:
            recovered = 0
            with self._lock:
                if self._closed:
                    return 0
                for path in sorted(self.jobs_dir.glob("*.json")):
                    job = _read(path)
                    if job["state"] not in DISPATCH_STATES:
                        continue
                    if self._schedule_retry(path, job, RESTART_ERROR) is None:
                        job.update(state="blocked", error=RESTART_ERROR, blocked_at=_now())
                    _write(path, job)
                    recovered += 1
            return recovered
        finally:
            self._worker_lock.release()

    @staticmethod
    def _public_event(event):
        # Explicit whitelist prevents raw model thoughts or transport metadata
        # from accidentally entering extraction or document embeddings.
        if not isinstance(event, dict):
            raise TypeError("event must be an object")
        if event.get("interrupted") or event.get("cancelled"):
            raise ValueError("Interrupted or cancelled events are not eligible for durable fact extraction")
        if event.get("source_kind", "conversation") != "conversation":
            raise ValueError("Only public conversation events may be archived")
        for name in ("id", "time"):
            if not isinstance(event.get(name), str) or not event[name].strip():
                raise ValueError("event needs nonempty " + name)
        datetime.fromisoformat(event["time"].replace("Z", "+00:00"))
        for name in ("user", "assistant"):
            if not isinstance(event.get(name, ""), str):
                raise TypeError(name + " must be text")
        result = {"id": event["id"], "time": event["time"],
                  "user": event.get("user", ""), "assistant": event.get("assistant", ""),
                  "source_kind": "conversation"}
        # A proactive (open) turn has no user speech; its reflection cue is kept as
        # operator context (event_document labels it "not user speech").
        cue = event.get("cue", "")
        if not isinstance(cue, str):
            raise TypeError("cue must be text")
        if cue.strip():
            result["cue"] = cue
        if not (result["user"].strip() or result["assistant"].strip()):
            raise ValueError("Empty conversation event")
        return result

    def archive(self, event):
        """Archive original evidence now, enqueue enrichment, and make no API calls."""
        public = self._public_event(event)
        ident = _digest(public["id"])
        path = self.jobs_dir / (ident + ".json")
        with self._lock:
            self._require_ready()
            existing = self.model.event_by_id.get(public["id"])
            if existing is not None:
                if existing != public:
                    raise ValueError("Conflicting event id: " + public["id"])
                return {"id": public["id"], "queued": False, "duplicate": True}
            if path.exists():
                job = _read(path)
                if job["event"] != public:
                    raise ValueError("Conflicting journal event: " + public["id"])
            else:
                job = {"version": 1, "id": ident, "event": public,
                       "chunk_id": "chunk-live-" + ident[:24], "state": "queued",
                       "created_at": _now(), "embedding_model": self.embedding_model,
                       "dimensions": DIMENSIONS}
                # Journal first: startup can restore the raw event if the process
                # stops before EvidenceMemory's atomic snapshot replacement.
                _write(path, job)
            self.model.ingest([public], {"facts": []})
            self._mark_dirty()
        # the snapshot is written once the turn in flight (if any) is over; the journal written above
        # already keeps the event safe (startup restores it).
        self.settle()
        return {"id": public["id"], "queued": True, "duplicate": False}

    def _block(self, path, job, error):
        with self._lock:
            message = f"{type(error).__name__}: {error}"[:500]
            due = self._schedule_retry(path, job, message)
            if due is None:
                job.update(state="blocked", error=message, blocked_at=_now())
            _write(path, job)
            self._last_error = message if due is None else (
                f"{message} (automatic retry {job['auto_retry']['used']}/{self.auto_retry['max_attempts']} "
                f"due {_iso(due)[11:19]} UTC)")
            if due is not None:
                self._retry_note = (path.name, self._last_error)
        if due is not None and self.on_auto_retry is not None:
            with contextlib.suppress(Exception):
                self.on_auto_retry()

    def _schedule_retry(self, path, job, message):
        """Move a transiently failed job to "retry_wait"; returns its due epoch seconds, or None to block it."""
        record = dict(job.get("auto_retry") or {})
        if not (self.auto_retry["enabled"] and transient_failure(message, job.get("state"))):
            if record.get("active"):
                job["auto_retry"] = dict(record, active=False)
            return None
        used = int(record.get("used") or 0)
        if used >= self.auto_retry["max_attempts"]:
            job["auto_retry"] = dict(record, active=False, exhausted_at=_now())
            return None
        backoff = self.auto_retry["backoff_s"]
        due = self.clock() + backoff[min(used, len(backoff) - 1)]
        attempts = list(record.get("attempts") or [])
        attempts.append({"attempt": used + 1, "error": message, "failed_state": job.get("state"),
                         "failed_at": _now(), "due_at": _iso(due)})
        record.update(attempts=attempts, used=used + 1, active=True, next_due_at=_iso(due))
        record.pop("exhausted_at", None)
        job.update(state="retry_wait", error=message, auto_retry=record)
        job.pop("blocked_at", None)
        self._retry_due[path.name] = due
        return due

    @staticmethod
    def _resume_state(job):
        """The last durable stage a job resumes at; stored results are never rewritten."""
        if job.get("vectors"):
            return "vectors_ready"
        if job.get("embedding_result") is not None:
            return "embedding_received"
        if job.get("facts") is not None:
            return "facts_ready"
        if job.get("extraction_result") is not None:
            return "extraction_received"
        return "queued"

    def _job_scope(self, job):
        hook = self.job_context
        if hook is None:
            return contextlib.nullcontext()
        try:
            return hook((job.get("event") or {}).get("id", ""))
        except Exception:
            return contextlib.nullcontext()

    def _process_job(self, path):
        """One job, resumed at its last durable stage."""
        with self._lock:
            if not path.exists():
                return False
            job = _read(path)
            state = job["state"]
            if self._closed or state not in {"queued", "extraction_received", "facts_ready",
                                              "embedding_received", "vectors_ready"} \
                    or any(waiting == path for waiting, _ in self._ingested):
                return False
        try:
            if state == "queued":
                state = self._extract_stage(path, job)
            if state == "extraction_received":
                state = self._facts_stage(path, job)
            if state == "facts_ready":
                state = self._embedding_stage(path, job)
            if state == "embedding_received":
                state = self._vectors_stage(path, job)
            if state is None:
                return False
            return self._ingest_stage(path, job)
        except Exception as error:
            self._block(path, job, error)
            return False

    def _extract_stage(self, path, job):
        """Extraction: the job's first billable call; its answer is stored before anything validates it."""
        if self.extract_fn is None:
            return None
        with self._lock:
            job.update(state="extracting", extraction_started_at=_now())
            _write(path, job)
        with self._job_scope(job):
            result = self.extract_fn([copy.deepcopy(job["event"])], job["chunk_id"])
        if isinstance(result, dict):
            result = {"facts": result.get("facts"),
                      "rejected": _compact_rejections(result.get("rejected", []))}
        # Persist the callback result before any validation or subsequent
        # billable operation. Root's callback also journals raw HTTP data.
        with self._lock:
            job.update(extraction_result=result, state="extraction_received")
            _write(path, job)
        return "extraction_received"

    def _facts_stage(self, path, job):
        """Validation: what the model offered is checked against the store before it costs an embedding."""
        result = job["extraction_result"]
        facts = result.get("facts") if isinstance(result, dict) else result
        if not isinstance(facts, list):
            raise ValueError("extract_fn must return a facts list")
        if any(not isinstance(fact, dict) or not fact.get("id") for fact in facts):
            raise ValueError("Every fact needs a globally unique id")
        probe = EvidenceMemory([job["event"]], {"facts": facts})
        accepted_ids = {fact["id"] for fact in probe.facts}
        accepted = [fact for fact in facts if fact["id"] in accepted_ids]
        rejected = _compact_rejections(result.get("rejected", [])) if isinstance(result, dict) else []
        with self._lock:
            job.update(facts=accepted, quarantined=rejected + probe.excluded_records, state="facts_ready")
            _write(path, job)
        return "facts_ready"

    def _embedding_stage(self, path, job):
        """Embedding: the event and its accepted facts, in one call."""
        if self.embed_fn is None:
            return None
        items = [(job["event"]["id"], event_document(job["event"]))]
        items.extend((fact["id"], record_document(fact)) for fact in job["facts"])
        with self._lock:
            if self._closed:
                return None
            job.update(state="embedding", embedding_started_at=_now(),
                       embedding_ids=[ident for ident, _ in items])
            _write(path, job)
        with self._job_scope(job):
            raw = self.embed_fn([text for _, text in items], "document")
        with self._lock:
            job.update(embedding_result=raw, state="embedding_received")
            _write(path, job)
        return "embedding_received"

    def _vectors_stage(self, path, job):
        """Normalisation: the embedder's answer must be one finite unit vector per id."""
        vectors = _vectors(job["embedding_result"], len(job["embedding_ids"]))
        with self._lock:
            job.update(vectors=dict(zip(job["embedding_ids"], vectors)), state="vectors_ready")
            _write(path, job)
        return "vectors_ready"

    def _ingest_stage(self, path, job):
        """Ingestion: the job's evidence enters the snapshot, and settle makes that durable."""
        with self._lock:
            self.model.ingest([job["event"]], {"facts": job["facts"]},
                              {"documents": job["vectors"], "queries": {}})
            # settle marks the job complete after the snapshot write that holds it.
            self._ingested.append((path, job))
            self._mark_dirty()
        return True

    # requests' raise_for_status text for a request the provider rejected outright,
    # e.g. a 404 from a server that no longer lists the model.
    REJECTED_REQUEST = re.compile(r"^HTTPError: 4\d\d ")

    def requeue_blocked(self, *, force=False, max_jobs=None):
        """Re-dispatch blocked jobs a 4xx rejected before any paid work; uncertain blocks need ``force``."""
        limit = None if max_jobs is None else max(0, int(max_jobs))
        requeued, skipped = [], []
        with self._lock:
            self._require_ready()
            jobs = sorted(((path, _read(path)) for path in self.jobs_dir.glob("*.json")),
                          key=lambda pair: (pair[1]["created_at"], pair[1]["id"]))
            for path, job in jobs:
                if job["state"] != "blocked":
                    continue
                error = str(job.get("error") or "")
                if not force and not self.REJECTED_REQUEST.match(error):
                    skipped.append({"event_id": job["event"]["id"], "error": error})
                    continue
                if limit is not None and len(requeued) >= limit:
                    break
                state = self._resume_state(job)
                history = list(job.get("requeue_history") or [])
                history.append({"error": error, "blocked_at": job.get("blocked_at"), "requeued_at": _now(),
                                "resumed_state": state, "forced": bool(force)})
                job.update(state=state, error=None, requeue_history=history)
                job.pop("blocked_at", None)
                if job.get("auto_retry"):
                    record = {k: v for k, v in job["auto_retry"].items() if k != "exhausted_at"}
                    job["auto_retry"] = dict(record, used=0, active=False)
                _write(path, job)
                requeued.append({"event_id": job["event"]["id"], "resumed_state": state})
        return {"count": len(requeued), "requeued": requeued, "skipped": skipped}

    def flush_pending(self, max_jobs=None):
        """Run a bounded batch; blocked jobs are never retried here. A due "retry_wait" job resumes at its
        last durable stage when retry_gate allows it, at most `limit` of them per call."""
        limit = self.max_jobs_per_flush if max_jobs is None else max(0, int(max_jobs))
        if not self._worker_lock.acquire(blocking=False):
            return {"busy": True, "attempted": 0, "completed": 0}
        attempted = completed = 0
        try:
            # Asked before the state lock is taken: the gate reads the caller's turn bookkeeping.
            try:
                retry_allowed = self.auto_retry["enabled"] and (self.retry_gate is None or bool(self.retry_gate()))
            except Exception:
                retry_allowed = False
            with self._lock:
                if self._closed:
                    return {"closed": True, "attempted": 0, "completed": 0}
                self._require_ready()
                jobs = sorted(((path, _read(path)) for path in self.jobs_dir.glob("*.json")),
                              key=lambda pair: (pair[1]["created_at"], pair[1]["id"]))
                retried = self._start_due_retries(jobs, limit, retry_allowed)
                ingested = {waiting.name for waiting, _ in self._ingested}
            for path, job in jobs:
                if attempted >= limit:
                    break
                if path.name in ingested or job["state"] not in {"queued", "extraction_received", "facts_ready",
                                                                 "embedding_received", "vectors_ready"}:
                    continue
                attempted += 1
                completed += bool(self._process_job(path))
            settled = self.settle()
            return {"busy": False, "attempted": attempted, "completed": completed, "retried": retried,
                    "settled": settled}
        finally:
            self._worker_lock.release()

    def _start_due_retries(self, jobs, limit, allowed):
        """Under the state lock: resume up to `limit` due "retry_wait" jobs; re-index the others."""
        now = self.clock()
        self._retry_due = {}
        started = 0
        for path, job in jobs:
            if job["state"] != "retry_wait":
                continue
            record = dict(job.get("auto_retry") or {})
            due = _epoch(record.get("next_due_at"))
            if not allowed or due > now or started >= limit:
                self._retry_due[path.name] = due
                continue
            state = self._resume_state(job)
            attempts = list(record.get("attempts") or [{}])
            attempts[-1] = dict(attempts[-1], started_at=_now(), resumed_state=state)
            record.update(attempts=attempts, active=True)
            record.pop("next_due_at", None)
            job.update(state=state, error=None, auto_retry=record)
            _write(path, job)
            started += 1
            self._auto_retry_dispatched += 1
        return started

    def next_auto_retry_at(self):
        """Epoch seconds of the earliest automatic retry, or None (none waiting / retry off). No disk I/O."""
        with self._lock:
            if not self.auto_retry["enabled"] or self._closed or not self._retry_due:
                return None
            return min(self._retry_due.values())
