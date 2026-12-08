"""On-demand runtime for the evidence memory: injected callbacks dispatch and meter; it never retries itself."""


from __future__ import annotations

import contextlib
import copy
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from memory.jobs import JobOpsMixin
from memory.method import EvidenceMemory
from memory.store import (
    DIMENSIONS,
    EMBEDDING_MODEL,
    auto_retry_policy,
)
from memory.extraction import QueryOpsMixin
from memory.store import (
    _now,
    _read,
    _write,
)
from contract import parsing


class MemoryRuntime(JobOpsMixin, QueryOpsMixin):
    """Single-process local store with injected callbacks; archive does no API work; never share a folder."""

    def __init__(self, folder, extract_fn=None, embed_fn=None,
                 budget_chars=8000, max_jobs_per_flush=4, fact_packets=6, event_candidates=8,
                 embedding_model=None, auto_retry=None, clock=None, persist_delay_s=120.0):
        self._init_paths(folder, extract_fn, embed_fn, embedding_model, budget_chars,
                         fact_packets, event_candidates)
        self._init_policy(max_jobs_per_flush, auto_retry, clock, persist_delay_s)
        self._init_locks()
        self._load_state()

    def _init_paths(self, folder, extract_fn, embed_fn, embedding_model, budget_chars,
                    fact_packets, event_candidates):
        """Where this profile lives, and the callbacks that reach the models."""
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.jobs_dir = self.folder / "jobs"
        self.done_dir = self.jobs_dir / "completed"          # finished job files, out of the worker's way
        self.totals_path = self.done_dir / "totals.json"
        self.queries_dir = self.folder / "query_cache"
        self.state_path = self.folder / "state.json"
        self.extract_fn, self.embed_fn = extract_fn, embed_fn
        # The embedding model behind this profile's vectors; embedding.json records it.
        self.embedding_model = embedding_model or EMBEDDING_MODEL
        self.marker_path = self.folder / "embedding.json"
        self.budget_chars = max(0, int(budget_chars))
        # how many fact groups / original-event candidates a retrieval considers.
        self.fact_packets = max(0, int(fact_packets))
        self.event_candidates = max(0, int(event_candidates))
        # Optional job_context(event_id) -> context manager around one job's model calls (the
        # bridge attributes the metered memory_write / memory_embedding calls to the turn).
        self.job_context = None

    def _init_policy(self, max_jobs_per_flush, auto_retry, clock, persist_delay_s):
        """How many jobs a flush runs, when a retry is due, and when the snapshot may be written."""
        self.max_jobs_per_flush = max(1, int(max_jobs_per_flush))
        # retry_gate -> bool (set by the bridge): False while a turn is active, blocking automatic retry.
        # _retry_due maps job file name -> due time of every "retry_wait" job, rebuilt by each flush scan.
        self.auto_retry = auto_retry_policy(auto_retry)
        self.clock = clock or time.time
        self.retry_gate = None
        self.on_auto_retry = None
        self._retry_due = {}
        self._auto_retry_dispatched = 0
        self._retry_note = None   # (job file name, _last_error text) of the last scheduled retry
        # persist_gate -> bool (set by the bridge) holds the snapshot write while a turn is in flight.
        # _ingested: (path, job) awaiting that write, completed after it; _dirty_since: first change.
        self.persist_gate = None
        self.persist_delay_s = max(0.0, float(persist_delay_s))
        self._dirty_since = None
        self._ingested = []
        self._totals = dict.fromkeys(self._TOTAL_KEYS, 0)
        self._query_blocked = set()
        self.startup_notes = []    # one-time housekeeping done at startup, for the operator's log

    def _init_locks(self):
        """The state, worker and query locks, and what they protect."""
        self._lock = threading.RLock()
        self._worker_lock = threading.Lock()
        self._query_lock = threading.Lock()
        self._last_error = None
        self._last_retrieval_degraded = False
        self._closed = False
        self._active_retrievals = 0

    def _load_state(self):
        """Load this profile's snapshot, or start an empty one."""
        self.jobs_dir.mkdir(exist_ok=True)
        self.queries_dir.mkdir(exist_ok=True)
        if self.state_path.exists():
            self.model = EvidenceMemory.reload(self.state_path)
        else:
            self.model = self._empty_model()
            self.model.persist(self.state_path)
        self._check_embedding_marker()
        self._totals = self._load_totals()
        self._query_blocked = self._scan_query_cache()
        self._recover_jobs()

    @staticmethod
    def _empty_model():
        return EvidenceMemory([], {"facts": []}, {"documents": {}, "queries": {}})

    def _check_embedding_marker(self):
        """A profile's vectors belong to one embedding model (embedding.json names it); a mismatch
        refuses to start."""
        marker = _read(self.marker_path) if self.marker_path.exists() else None
        if marker is None:
            # The local bge-m3 is the only embedder: a profile written before the marker existed is adopted as it is.
            _write(self.marker_path, {"model": self.embedding_model, "dimensions": DIMENSIONS, "created_at": _now(),
                                      "source": "MemoryRuntime (empty profile)"})
            return
        if marker.get("model") != self.embedding_model or int(marker.get("dimensions", DIMENSIONS)) != DIMENSIONS:
            raise RuntimeError(f"Memory profile {self.folder} holds vectors of {marker.get('model')} ({marker.get('dimensions')} dims); "
                               f"configured embedding model is {self.embedding_model} ({DIMENSIONS}).")

    def _require_ready(self):
        if self._closed:
            raise RuntimeError("Memory runtime is closed")

    def close(self):
        """Prevent new work; this deliberately never flushes or calls an API. A snapshot write
        still waiting is local and is done now."""
        with self._lock:
            with contextlib.suppress(Exception):
                self.settle(force=True)
            self._closed = True


# ── Her memory writer: archiving, the bounded flush worker, the retry timer and the status snapshot.
def mark_complete(ctx, tid, archive):
    with ctx.history_lock:
        t = ctx.find_turn(tid)
        if t:
            t['f_generation_complete'] = True
            ctx.save_history()
    archive(tid)


class _MemoryWorker:
    """The flush loop, the retry timer and the status the page reads, on the brain's context."""

    def __init__(self, ctx, app_name, surface_budget):
        self.ctx = ctx
        self.app_name = app_name
        self.surface_budget = surface_budget
        self.memory = ctx.memory
        self.meter = ctx.meter
        self.worker_lock = threading.Lock()
        self.work_requested = threading.Event()
        self.retry_wake = threading.Event()
        self.retry_timer = {'thread': None}
        self.retry_timer_lock = threading.Lock()
        self.status_cache_lock = threading.Lock()
        self.status_cache = {'memory': None, 'at': None}

    def install(self):
        self.wire_archive()
        self.wire_retry()
        self.wire_speech()
        self.wire_status()
        self.wire_resume()
        return self.worker_lock, self.work_requested

    def flush(self):
        memory, worker_lock, work_requested = self.memory, self.worker_lock, self.work_requested
        work_requested.set()
        if not worker_lock.acquire(blocking=False):
            return
        try:
            last_pending = None
            while True:
                work_requested.clear()
                result = memory.flush_pending() or {}
                pending = memory.status()['pending']
                if pending:
                    if result.get('busy'):
                        work_requested.wait(0.2)          # a model switch holds the memory locks for a moment
                        continue
                    if last_pending is None or pending < last_pending or result.get('completed'):
                        last_pending = pending
                        continue
                    # Pending jobs no flush can advance: a dispatch state whose worker ended without an
                    # outcome. Recover them like a restart does; whatever still cannot move waits.
                    if memory.recover_orphans():
                        continue
                # The batch's one snapshot write waits for the turn in flight to end (memory forces it
                # after memory_persist_delay_s); new archives are picked up meanwhile.
                if not memory.settle():
                    work_requested.wait(2.0)
                    continue
                if not work_requested.is_set():
                    break
        finally:
            worker_lock.release()
            # Close the small race where an archive arrived at worker shutdown.
            if work_requested.is_set():
                threading.Thread(target=self.flush, daemon=True).start()

    def archive_turn(self, tid):
        ctx, memory = self.ctx, self.memory
        with ctx.history_lock:
            t = ctx.find_turn(tid)
            if not t or not t.get('protected') or not t.get('f_generation_complete') or not t.get('f_speech_done') or t.get('interrupted') or t.get('inject_cue'):
                return
            # A reflection-initiated (open) turn has no user speech; it is archived
            # with user="" and its cue. Every other turn needs the user's words.
            open_cue = t.get('open_cue') or ''
            if (not open_cue and not t.get('f_user_text')) or t.get('f_archived'):
                return
            # the surface line is spoken in every mode; the deep's repeat of it is not spoken twice.
            surface = t.get('surface_reply', '')
            deep = ctx.parsed_deep(t.get('deep_raw', ''))[0]
            if surface and deep:
                deep = parsing.dedupe_blurt(deep, surface)
            speech = '\n'.join(x for x in [surface, deep] if x)
            if not speech.strip():
                return
            event = {'id': 'live-' + tid, 'time': t['ts'], 'user': '' if open_cue else t['f_user_text'], 'assistant': speech, 'source_kind': 'conversation', 'cue': open_cue}
        # the snapshot is persisted outside the history lock, so a multi-megabyte
        # write never stalls the conversation. archive is idempotent per event id.
        memory.archive(event)
        with ctx.history_lock:
            t = ctx.find_turn(tid)
            if t is not None:
                t['f_archived'] = True
        ctx.save_history()
        threading.Thread(target=self.flush, daemon=True, name='memory-write').start()

    def wire_archive(self):
        ctx = self.ctx
        ctx.archive_turn = self.archive_turn
        # Operator re-dispatch (model_controls requeue) reuses the same bounded worker.
        ctx.memory_flush = lambda: threading.Thread(target=self.flush, daemon=True, name='memory-requeue').start()
        ctx.mark_complete = lambda tid: mark_complete(ctx, tid, self.archive_turn)

    def wire_retry(self):
        memory = self.memory
        # A job whose provider call failed transiently waits in "retry_wait" until its back-off passes.
        # One timer thread (started by the boot-time resume, never at import) flushes the earliest due one.
        memory.retry_gate = lambda: not self.turn_active()
        # the memory worker's snapshot write (memory.settle) waits for the same quiet moment.
        memory.persist_gate = memory.retry_gate
        memory.on_auto_retry = self.retry_wake.set

    def turn_active(self):
        # Plain reads of the brain's turn bookkeeping (atomic under the GIL); taking no lock leaves the
        # existing lock order (_ws_active_lock before the memory locks) unchanged.
        return bool(self.ctx.active) or bool(getattr(self.ctx, 'thinking_inflight', 0))

    def retry_tick(self):
        """One timer step; returns the seconds to sleep (None = until a retry is scheduled)."""
        memory = self.memory
        due = memory.next_auto_retry_at()
        if due is None:
            return None
        wait = due - memory.clock()
        if wait > 0:
            return min(wait, 60.0)
        if self.turn_active():
            return 5.0
        self.flush()
        return 5.0

    def retry_loop(self):
        memory = self.memory
        while not memory._closed:
            self.retry_wake.clear()
            try:
                wait = self.retry_tick()
            except Exception as exc:
                print(f'[{self.app_name}] memory auto-retry: {type(exc).__name__}; next check in 60 s', flush=True)
                wait = 60.0
            self.retry_wake.wait(wait)

    def start_retry_timer(self):
        with self.retry_timer_lock:
            if not self.memory.auto_retry['enabled'] or self.retry_timer['thread'] is not None:
                return False
            self.retry_timer['thread'] = threading.Thread(target=self.retry_loop, daemon=True, name='memory-retry')
        self.retry_timer['thread'].start()
        return True

    def retry_timer_running(self):
        thread = self.retry_timer['thread']
        return bool(thread is not None and thread.is_alive())

    def speech_done(self, data=None):
        ctx = self.ctx
        tid = (data or {}).get('turn_id')
        # Her voice has stopped: the silence clock of the "you're quiet" remark starts now, not when
        # her text ended (brain/session.py's _voice_stopped).
        voice_stopped = ctx.voice_stopped
        if callable(voice_stopped):
            with contextlib.suppress(Exception):
                voice_stopped(tid)
        with ctx.history_lock:
            t = ctx.find_turn(tid)
            if t:
                t['f_speech_done'] = True
                ctx.save_history()
        self.archive_turn(tid)
        return {'ok': True}

    def wire_speech(self):
        ctx = self.ctx
        ctx.socketio.on_event('speech_done', self.speech_done)
        protect = ctx.protect_latest

        def protected():
            result = protect()
            with ctx.history_lock:
                tid = ctx.history[-1]['turn_id'] if ctx.history else None
            if tid:
                self.archive_turn(tid)
            return result
        ctx.protect_latest = protected

    def wire_status(self):
        ctx = self.ctx

        @ctx.app.route('/api/status')
        def status():
            # template_check: the boot-time self-check, {file: [problems]}.
            check = ctx.template_check
            if check is None and callable(ctx.run_template_check):
                check = ctx.run_template_check()
            # memory carries the effective §4 limits (budget_chars, fact_packets, event_candidates)
            # plus the surface budget; usage: the calls still in flight.
            return ctx.jsonify({'app': self.app_name, 'usage': self.meter.summary(),
                                'memory': {**self.memory_status_snapshot(), 'surface_budget_chars': self.surface_budget,
                                           'auto_retry_timer': self.retry_timer_running()},
                                'template_check': check})

    def memory_status_snapshot(self):
        # A status scan must not open query-cache files during an atomic replace (Windows), nor wait
        # behind a provider request: while busy it returns the labelled previous snapshot.
        memory = self.memory
        acquired = []
        busy = False
        try:
            for lock in (memory._query_lock, memory._worker_lock, memory._lock):
                if not lock.acquire(blocking=False):
                    busy = True
                    break
                acquired.append(lock)
            if not busy and memory._active_retrievals:
                busy = True
            if not busy:
                snapshot = memory.status()
                at = datetime.now(timezone.utc).isoformat()
                with self.status_cache_lock:
                    self.status_cache.update(memory=copy.deepcopy(snapshot), at=at)
                return {**snapshot, 'status_busy': False, 'status_stale': False, 'status_snapshot_at': at}
        finally:
            for lock in reversed(acquired):
                lock.release()
        with self.status_cache_lock:
            snapshot = copy.deepcopy(self.status_cache['memory'])
            at = self.status_cache['at']
        return {**(snapshot or {}), 'status_busy': True,
                'status_stale': snapshot is not None, 'status_snapshot_at': at}

    def wire_resume(self):
        ctx = self.ctx
        # Pending evidence from a prior graceful shutdown may finish once; blocked jobs are not
        # retried, transiently failed ones wait for the automatic-retry timer.
        ctx.resume_pending = lambda: threading.Thread(target=self.flush, daemon=True, name='memory-resume').start()
        # the brain's boot sequence calls f_resume_pending once; the retry timer starts there too, never on import.
        resume_memory = ctx.resume_pending

        def resume_pending():
            resume_memory()
            self.start_retry_timer()
        ctx.resume_pending = resume_pending


def register_memory_worker(ctx, *, app_name, surface_budget):
    """Attach the memory writer to ctx; returns the worker lock and its wake event."""
    return _MemoryWorker(ctx, app_name, surface_budget).install()
