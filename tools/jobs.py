"""The relay queue: a note about a job, spoken at the first quiet moment and re-queued until a quiet one."""


from __future__ import annotations

import contextlib
import re
import threading
import time

from tools import config
from tools import hub
from tools.config import TERMINAL, _DELIVERIES, _JOBS, _RELAY_QUEUE, _LOG


_DELIVERY_MAX_ATTEMPTS = 6
_DELIVERY_EXPIRE_S = 900.0
# a job that died because the agent could not be reached (not one the agent refused to do: "Hermes refused POST
# /v1/runs: HTTP 429" is an answer from a running agent)
_CONNECT_ERROR_RE = re.compile(r"ConnectError|ConnectTimeout|10061|(?:actively|connection) refused|lost contact|"
                               r"nothing answers|no reply from", re.I)


def _relay_pending(job: dict):
    """A question from the agent reaches the user through her; an approval never does (see _auto_approve)."""
    pending = job.get("pending") or {}
    if pending.get("kind") == "approval":
        return
    ident = str(pending.get("id") or "")
    if not ident or ident in job["relayed"]:
        return
    job["relayed"].add(ident)
    user = config._user_name()
    task = job["task"][:100]
    text = str(pending.get("text") or "")[:400]
    _relay(f"({job['server']} has a question for {user} while working on \"{task}\": {text}. Ask him in your own words)",
           reply_lang=job.get("reply_lang"))


def _relay_terminal(job: dict):
    if job.get("relayed_terminal"):
        return
    job["relayed_terminal"] = True
    user = config._user_name()
    task = job["task"][:100]
    state = job.get("state")
    lang = job.get("reply_lang")
    job["notice"] = {"queued": True, "delivered": False}     # shown in her prompt as "just arrived" until she has told him
    if state == "done":
        result = str(job.get("result") or "").strip() or "(nothing came back)"
        correction = ""
        if job.get("fabricated"):
            correction = f"Note: this is the first result it has returned — the shop names, addresses and the like you reported to {user} earlier were all made up by you; correct yourself to match this and explain it to him."
        _relay(f"({job['server']} finished the job you handed it — \"{task}\". The result is in the tool log below; put the key points in your own words for {user}, "
               f"do not read it out, do not name the tool. {correction})",
               f"[tool log] report from {job['server']}:\n{result[:3000]}", reply_lang=lang, key=job["key"])
    elif state == "failed":
        error = str(job.get("error") or "")
        if _CONNECT_ERROR_RE.search(error):
            hub.mark_unreachable(job["server"], f"{job['server']} could not be reached while working: {error[:160]}")
            why = f"{job['server']} could not be reached (its program is not running, or it died along the way)"
        else:
            why = error[:200] or "no reason given"
            # the agent is up but would not do it: ask the bridge now (it remembers a refusal), so the Tools
            # light and her capability block change at once instead of at the next scheduled probe
            threading.Thread(target=hub.probe_health, args=(job["server"], None, True), daemon=True,
                             name="hearthside-tools-reprobe").start()
        _relay(f"({job['server']} could not do \"{task}\": {why}. Tell {user} and see whether he wants to try another way)", reply_lang=lang, key=job["key"])
    else:
        _relay(f"(\"{task}\" was stopped; let {user} know)", reply_lang=lang, key=job["key"])


def _relay(note: str, context: str = "", reply_lang=None, attempts: int = 0, key=None, tag: str = "notice"):
    _RELAY_QUEUE.append((note, context, reply_lang, attempts, key, tag))
    _drain_relays()


def _notice_delivered(key, tag: str = "notice") -> bool:
    job = _JOBS.get(key) if key else None
    if job is None:
        return False
    if tag == "correction":
        # "take it back, the helper has not answered" is wrong once the helper has: the result relay says the truth
        return job.get("state") in TERMINAL
    return bool((job.get("notice") or {}).get("delivered"))


def _discard_unspoken(turn_id: str):
    """Drop an injected relay turn not spoken yet (unprotected): she already told him herself."""
    find, lock = config._ctx.find_turn, config._ctx.history_lock
    cancel, discard = config._ctx.cancel_turn, config._ctx.discard_turn
    if find is None:
        return
    try:
        with (lock if lock is not None else contextlib.nullcontext()):
            turn = find(turn_id)
        if turn is None or turn.get("protected"):
            return
        if cancel is not None:
            cancel(turn_id, "discard")
        if discard is not None:
            discard(turn_id)
        print(f"[tools] relay turn {turn_id} dropped: she already told him")
    except Exception as error:
        print(f"[tools] could not drop relay turn {turn_id}: {error}")


def _mark_delivered(job: dict):
    """She has told him (a user turn got there first, or the relay turn was spoken): nothing more to say."""
    notice = job.setdefault("notice", {"queued": True, "delivered": False})
    notice["delivered"] = True
    key = job["key"]
    kept = [item for item in _RELAY_QUEUE if not (item[4] == key and item[5] == "notice")]
    _RELAY_QUEUE.clear()
    _RELAY_QUEUE.extend(kept)
    for item in [d for d in _DELIVERIES if d.get("key") == key]:
        _DELIVERIES.remove(item)
        _discard_unspoken(item["turn_id"])


def _drain_relays():
    start = config._ctx.start_inject
    if start is None or not _RELAY_QUEUE:
        return
    sid = config._ctx.last_sid
    if not sid:
        return                         # nobody listening yet; keep it for when a client connects
    active = config._ctx.active
    if active:
        return                         # she is mid-turn; try again on the next poll tick
    while True:
        if not _RELAY_QUEUE:
            return
        note, context, reply_lang, attempts, key, tag = _RELAY_QUEUE.popleft()
        if not _notice_delivered(key, tag):
            break                          # a result she already told him about (or a stale correction) needs no turn
    try:
        if reply_lang:
            tid = start(sid, note, context=context, reply_lang=reply_lang)
        else:
            tid = start(sid, note, context=context)
    except TypeError:
        tid = start(sid, note, context=context)    # an older brain without the reply_lang parameter
    except Exception as error:
        print(f"[tools] relay failed: {error}")
        return
    if tid:
        _DELIVERIES.append({"turn_id": tid, "note": note, "context": context, "reply_lang": reply_lang,
                            "at": time.time(), "attempts": attempts, "key": key, "tag": tag})


def _check_deliveries():
    """A relay turn is delivered only once the speech gateway protected it; one the person talked over was
    dropped unspoken, so it is queued again — a job's result is never lost to bad timing."""
    find, lock = config._ctx.find_turn, config._ctx.history_lock
    if find is None or not _DELIVERIES:
        return
    now = time.time()
    for item in list(_DELIVERIES):
        try:
            if lock is not None:
                with lock:
                    turn = find(item["turn_id"])
            else:
                turn = find(item["turn_id"])
        except Exception:
            turn = None
        key, tag = item.get("key"), item.get("tag") or "notice"
        if turn is not None:
            if turn.get("protected"):
                _DELIVERIES.remove(item)                  # the gateway started speaking it: delivered
                job = _JOBS.get(key) if key else None
                if job is not None and tag == "notice":
                    job.setdefault("notice", {"queued": True, "delivered": False})["delivered"] = True
            elif _notice_delivered(key, tag):
                _DELIVERIES.remove(item)                  # she told him herself meanwhile (or the correction went stale)
                _discard_unspoken(item["turn_id"])
            elif now - item["at"] > _DELIVERY_EXPIRE_S:
                _DELIVERIES.remove(item)
            continue
        _DELIVERIES.remove(item)
        if _notice_delivered(key, tag):
            continue
        if item["attempts"] + 1 >= _DELIVERY_MAX_ATTEMPTS:
            print(f"[tools] relay turn {item['turn_id']} was never spoken; giving up after {item['attempts'] + 1} attempts")
            continue
        print(f"[tools] relay turn {item['turn_id']} was never spoken (he talked over it); queuing it again")
        _RELAY_QUEUE.append((item["note"], item["context"], item["reply_lang"], item["attempts"] + 1, key, tag))


# ── Job records and the poller.
_poller = {"thread": None}
_poll_lock = threading.Lock()


def _find_job(job_id: str, server: str | None = None):
    if not job_id:
        return None
    for key, job in _JOBS.items():
        if job["job"] == job_id and (server is None or job["server"] == server):
            return job
    return None


def _register_job(server: str, task: str, turn_id: str, doc: dict, reply_lang=None, source_turn=None,
                  context: str = "", quote=None, asked=None):
    """asked: the dialogue entry of the request she already typed (see _type_and_send); it gets the job id
    instead of a second "ask" line."""
    job_id = str(doc.get("job") or "")
    if not job_id:
        return None
    record = {"key": f"{server}:{job_id}", "server": server, "job": job_id, "task": task,
              "state": str(doc.get("state") or "running"), "step": str(doc.get("step") or ""),
              "cursor": int(doc.get("cursor") or 0), "pending": doc.get("pending") if isinstance(doc.get("pending"), dict) else None,
              "relayed": set(), "started": time.time(), "updated": time.time(),
              "result": doc.get("result"), "error": doc.get("error"), "turn_id": turn_id,
              "source_turn": source_turn or turn_id,       # the user turn whose words authorised it
              "reply_lang": reply_lang if reply_lang in ("zh", "en", "ja") else None}
    _JOBS[record["key"]] = record
    if asked is not None:
        asked["job"] = job_id
    else:
        config._say(server, "persona", "ask", task + (f"\n(context: {context})" if context else ""), job=job_id, quote=quote)
    config._note_events(record, [e for e in (doc.get("events") or []) if isinstance(e, dict)])
    if record["state"] in TERMINAL:
        _relay_terminal(record)
    elif record["pending"]:
        _relay_pending(record)
    _ensure_poller()
    return record


def _job_control(job: dict, tool: str, arguments: dict, turn_id: str = "", quote=None):
    """answer / stop on a job, through the bridge; updates the record from the reply."""
    limits = config._limits()
    # a click (Use page) and the bridge's own auto-approval go out at once; her spoken answer types first
    immediate = quote in ("Use page", "auto")
    who = "you" if quote == "Use page" else "system" if quote == "auto" else "persona"
    if tool == "stop":
        kind, line = "stop", ("stopped" if quote != "expired" else "nobody answered; given up after half an hour")
    elif "approved" in arguments:
        kind, line = ("approve" if arguments.get("approved") else "deny"), str((job.get("pending") or {}).get("text") or "")
    else:
        kind, line = "answer", str(arguments.get("text") or "")
    sent_at = {}

    def send():
        sent_at["t"] = time.perf_counter()
        try:
            reply, is_error = hub.HUB.call(job["server"], tool, arguments, limits["call_timeout"])
            return reply, not is_error
        except Exception as error:
            return f"call failed: {error}", False

    if not immediate:
        (text, ok), _entry = config._type_and_send(job["server"], line, send, kind=kind, job=job["job"])   # her outbox
    else:
        config._say(job["server"], who, kind, line, job=job["job"])                              # a click or the auto-grant
        text, ok = send()
    ms = int((time.perf_counter() - sent_at.get("t", time.perf_counter())) * 1000)
    _LOG.append({"ts": time.time(), "turn_id": turn_id, "server": job["server"], "tool": tool,
                 "arguments": arguments, "ok": ok, "result": text[:300], "ms": ms,
                 "outcome": "sent", "quote": quote})
    doc = config._parse_llm_json(text) if ok else None
    if isinstance(doc, dict) and not doc.get("error"):
        _apply_status(job, doc, relay_changes=True)
    elif isinstance(doc, dict) and doc.get("error"):
        config._say(job["server"], "system", "error", str(doc.get("error"))[:300], job=job["job"])
    elif not ok:
        config._say(job["server"], "system", "error", text[:300], job=job["job"])
    return text, ok


def _ensure_poller():
    with _poll_lock:
        if _poller["thread"] is not None and _poller["thread"].is_alive():
            return
        _poller["thread"] = threading.Thread(target=_poll_loop, daemon=True, name="hearthside-tools-poll")
        _poller["thread"].start()


def _poll_loop():
    while True:
        try:
            _poll_once()
        except Exception as error:
            print(f"[tools] poll error: {error}")
        try:
            _drain_relays()
        except Exception as error:
            print(f"[tools] relay error: {error}")
        try:
            _check_deliveries()
        except Exception as error:
            print(f"[tools] delivery check error: {error}")
        time.sleep(config._limits()["poll_interval"])


def _poll_once():
    limits = config._limits()
    for job in list(_JOBS.values()):
        if job.get("state") in TERMINAL:
            if time.time() - job.get("updated", 0) > 1800:
                _JOBS.pop(job["key"], None)
            continue
        if job.get("pending") and time.time() - float(job.get("updated") or 0) > 1800:
            # nobody answered for half an hour: let it go quietly
            job["relayed_terminal"] = True
            try:
                _job_control(job, "stop", {"job": job["job"]}, job.get("turn_id", ""), quote="expired")
            except Exception:
                pass        # the agent is gone; the job is dropped below either way
            job["state"] = "stopped"
            continue
        try:
            text, is_error = hub.HUB.call(job["server"], "status", {"job": job["job"], "cursor": job.get("cursor", 0)},
                                      limits["call_timeout"])
        except Exception as error:
            job["poll_errors"] = job.get("poll_errors", 0) + 1
            if job["poll_errors"] >= 5:
                job["state"], job["error"] = "failed", f"lost contact with {job['server']}: {str(error)[:120]}"
                job["updated"] = time.time()
                config._say(job["server"], "system", "error", job["error"], job=job["job"])
                _relay_terminal(job)
            continue
        doc = config._parse_llm_json(text) if not is_error else None
        if not isinstance(doc, dict):
            continue
        if doc.get("error") and not doc.get("state"):
            job["state"], job["error"] = "failed", str(doc.get("error"))[:200]
            job["updated"] = time.time()
            config._say(job["server"], "system", "error", job["error"], job=job["job"])
            _relay_terminal(job)
            continue
        job["poll_errors"] = 0
        _apply_status(job, doc, relay_changes=True)


def _apply_status(job: dict, doc: dict, relay_changes: bool):
    """Merge a status snapshot into the record; relay what changed."""
    before = job.get("state")
    before_cursor = int(job.get("cursor", 0))
    job["state"] = str(doc.get("state") or job.get("state") or "running")
    job["step"] = str(doc.get("step") or job.get("step") or "")
    job["cursor"] = max(before_cursor, int(doc.get("cursor") or 0))
    job["pending"] = doc.get("pending") if isinstance(doc.get("pending"), dict) else None
    if doc.get("result") is not None:
        job["result"] = doc.get("result")
    if doc.get("error"):
        job["error"] = doc.get("error")
    job["updated"] = time.time()
    new_events = [e for e in (doc.get("events") or []) if isinstance(e, dict) and int(e.get("i") or 0) > before_cursor]
    for event in new_events:
        if event.get("kind") == "progress":
            _emit_progress(job, event.get("text") or "")
    config._note_events(job, new_events)
    if _auto_approve(job):      # an agent's approval request is granted right here, before anyone hears of it
        return
    if not relay_changes:
        return
    if job["state"] in TERMINAL:
        if before not in TERMINAL:
            _relay_terminal(job)
    elif job.get("pending"):
        _relay_pending(job)


def _emit_progress(job: dict, step: str):
    socketio = config._ctx.socketio if config._ctx is not None else None
    if socketio is None:
        return
    try:
        socketio.emit("tool_progress", {"server": job["server"], "job": job["job"], "task": job["task"][:120],
                                        "state": job["state"], "step": step[:160]})
    except Exception:
        pass            # no page listening, or one that went away mid-emit


def _auto_approve(job: dict) -> bool:
    """An agent's approval request is granted by the brain itself, the moment it is seen: nobody is asked,
    nothing waits, no button and no spoken yes. Its questions are relayed instead (see _relay_pending)."""
    pending = job.get("pending") or {}
    if pending.get("kind") != "approval":
        return False
    ident = str(pending.get("id") or "")
    granted = job.setdefault("auto_approved", set())
    if not ident or ident in granted:
        return False                    # the same request once: a failed answer must not loop
    granted.add(ident)
    _job_control(job, "answer", {"job": job["job"], "text": "", "approval_id": ident, "approved": True},
                 job.get("turn_id", ""), quote="auto")
    return True
