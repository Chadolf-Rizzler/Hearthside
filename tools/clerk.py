"""The post-speech clerk: one small clerk_role call turns what she committed to into tool calls; never raises."""


from __future__ import annotations

import json
import re
import threading
import time
from collections import deque

from tools import builtin
from tools import config
from tools import hub
from tools import jobs
from tools.config import AGENT_SYSTEM_TOOLS, TERMINAL, _JOBS, _LOG, _HEALTH, _STATE_NAMES
from contract.emotions import LANG_NAMES


_ASK_START_WAIT = 25.0            # the clerk waits this long for a just-launched agent before giving up on an ask
_RECENT_USER = deque(maxlen=4)    # (turn_id, text, ts) of his last messages: a follow-up may finish the previous request
_CLERK_ROLES = ("surface", "deep", "reflection", "memory_write")
_AGENT_DOWN = ("starting", "unreachable", "timeout")


def _log_event(turn_id, server, tool, arguments, ok, result, ms, outcome, **extra):
    """One request receipt for her pages (what was sent, what came back, or why nothing went out)."""
    entry = {"ts": time.time(), "turn_id": turn_id, "server": server, "tool": tool, "arguments": arguments,
             "ok": ok, "result": result, "ms": ms, "outcome": outcome}
    entry.update(extra)
    _LOG.append(entry)


def _clerk_content(turn_id, user_text, spoken, thought, reply_lang, source_turn_id):
    """His words this turn (or, on an open turn, his last ones), hers, the recent tool results and her
    thinking: the user message the clerk's quote check will be made against. Returns (content, prev_text)."""
    user = config._user_name()
    now = time.time()
    prev_text = ""
    if not source_turn_id:
        earlier = [t for t in _RECENT_USER if t[0] != turn_id and now - t[2] < 300 and t[1].strip() != user_text.strip()]
        prev_text = earlier[-1][1] if earlier else ""
        if not any(t[0] == turn_id for t in _RECENT_USER):
            _RECENT_USER.append((turn_id, user_text, now))
    recent_results = [e for e in list(_LOG)[-12:] if now - float(e.get("ts") or 0) < 300
                      and e.get("outcome") == "sent" and e.get("server") != "clerk"]
    if source_turn_id:
        content = [f"[What {user} said last turn] (she is opening on her own this time, not replying to this; check whether she is agreeing to do it)\n{user_text.strip()[:2000]}",
                   f"[The language {user} is speaking] {_lang_label(reply_lang, user_text)}",
                   f"[What she said out loud, opening on her own this time]\n{(spoken or '').strip()[:2000] or '(she said nothing)'}"]
    else:
        content = [f"[What {user} said this turn]\n{user_text.strip()[:2000]}",
                   f"[The language {user} is speaking] {_lang_label(reply_lang, user_text)}",
                   f"[What she said out loud this turn]\n{(spoken or '').strip()[:2000] or '(she said nothing this turn)'}"]
        if prev_text:
            content.insert(0, f"[What {user} said last turn]\n{prev_text.strip()[:1000]}")
    if recent_results:
        content.append("[Recent tool results]\n" + "\n".join(
            f"- {e.get('server')}__{e.get('tool')} {json.dumps(e.get('arguments') or {}, ensure_ascii=False)[:120]} → "
            f"{str(e.get('result') or '')[:160]}" for e in recent_results[-5:]))
    if thought and thought.strip():
        content.append(f"[Her inner thoughts (reference only)]\n{thought.strip()[:800]}")
    return "\n\n".join(content), prev_text



def _provider_notes() -> list:
    """What a built-in provider wants the clerk to see beside its tools (the scheduler's active reminders)."""
    notes = []
    for provider in builtin.providers():
        note = getattr(provider, "clerk_context", None)
        if not callable(note):
            continue
        try:
            text = note()
        except Exception:
            continue          # a provider's prompt note must never cost a turn
        if text:
            notes.append(str(text))
    return notes


def _clerk_prompt(tools, user: str, proactive: bool = False) -> str:
    lines = [f'You are the "clerk" of a dialogue system (not the character who speaks). She has just finished a turn with {user}.',
             f"Task: compare [what {user} said this turn] with [what she said out loud this turn], decide whether she agreed to do something for {user} that needs a tool, "
             "or answered something that was pending, and turn her decision into tool calls. You decide nothing; you record.",
             "Available tools:"]
    for server, _scfg, tool in tools:
        if tool["name"] in AGENT_SYSTEM_TOOLS and hub.is_hermes_server(server):
            continue            # status / health are the brain's plumbing, not something she "uses"
        schema = json.dumps(tool.get("schema") or {}, ensure_ascii=False, separators=(",", ":"))
        if len(schema) > 500:
            schema = schema[:500] + "…"
        lines.append(f"- {server}__{tool['name']}: {tool.get('description') or '(no description)'}")
        lines.append(f"  arguments JSON Schema: {schema}")
    running = [j for j in _JOBS.values() if j.get("state") not in TERMINAL]
    recent_done = [j for j in _JOBS.values()
                   if j.get("state") == "done" and time.time() - float(j.get("updated") or 0) < 900]
    if running or recent_done:
        lines.append("job list (answer with a job id in answers):")
        for job in running[-6:]:
            pending = job.get("pending") or {}
            extra = ""
            if pending:
                extra = (", waiting for the user's approval: " if pending.get("kind") == "approval" else ", waiting for the user's answer: ") + str(pending.get("text") or "")[:300]
            lines.append(f"- job {job['job']} ({job['server']}): {job['task'][:120]}, state {_STATE_NAMES.get(job['state'], job['state'])}{extra}")
        for job in recent_done[-3:]:
            lines.append(f"- job {job['job']} ({job['server']}): {job['task'][:120]}, finished (result: {str(job.get('result') or '')[:160]})"
                         " — if the user follows up or adds a requirement, keep the same conversation with answers.text")
    notes = _provider_notes()
    if notes:
        lines.append("")
        lines.extend(notes)
    lines += [
        "",
        "Strict rules:",
        f"1. Output calls only when {user} [explicitly] asked for something this turn and she [said out loud] that she agreed (or that she is doing it). "
        "If she refused, humoured him, stalled, changed the subject, did not agree, or was just chatting → calls is empty.",
        f"2. Every call must carry \"quote\": copy word for word, from [what {user} said this turn], the fragment proving he made that request. If you cannot copy it, do not output that call.",
        f"3. Pending items (a job waiting for his answer): output answers only if {user} clearly answered this turn, also with a quote; put his answer in text.",
        "4. Her inner thoughts (when given) are reference only: what she said out loud wins.",
        "5. The reply must be one JSON object, with no other text:",
        '{"calls":[{"tool":"server__tool","arguments":{...},"quote":"…"}],'
        '"answers":[{"job":"…","text":"…","quote":"…"}],'
        '"fabricated":{"agent":"server name","quote":"the line she said out loud"} or null,"told":["job id"],"note":"one sentence on the decision"}',
        'When nothing should be done: {"calls":[],"answers":[],"fabricated":null,"told":[],"note":"…"}',
        f"6. ask's task and answers' text are always written in [the language {user} is speaking] (if he speaks English, write English — do not translate it), "
        f"in natural language the helper understands, keeping the specific requirements he gave (place, names, quantities…) and adding none he did not give.",
    ]
    lines.append(
        "7. Honesty check: if, in what she said out loud, she reported a [concrete result] for a helper (shop name, address, rating, price, time, link…), and no job from that helper in the job list "
        "is finished with a result, or what she reported does not match the finished result, then she made it up — copy that line verbatim into fabricated.quote "
        '(it must be copied from [what she said out loud this turn]). Saying "still checking / it is coming" is not making it up.')
    lines.append(
        f"8. told: for a finished job in the job list, if what she said out loud this turn already gave {user} its key result (shop name / conclusion matches), "
        "list its job id in told; if she did not mention it, do not list it.")
    lines.append(
        f"9. [What {user} said last turn] (when given): this turn {user} may just be adding to or clarifying last turn's request (telling her what the device is called, "
        '"that one"). When she agrees this turn to do the thing from last turn, still output calls; the quote may be copied word for word from last turn. '
        "Anything in [recent tool results] already done (DONE / NO CHANGE) must not be done again; anything not done (NOT DONE) may be retried with the new information.")
    if proactive:
        lines.append(
            f"10. This time she opened on her own (she is not answering him): output calls only when she clearly said out loud this time that she would do the thing {user} asked for last turn "
            f"(or that she is doing it), and the quote must still be copied from [what {user} said last turn]; answers is always empty.")
    return "\n".join(lines)


_LANG_NAMES = {"en": "English", "fr": "French", "ja": "Japanese", "ko": "Korean"}


def _lang_label(reply_lang, user_text: str) -> str:
    code = str(reply_lang or "").lower()[:2]
    if code not in _LANG_NAMES:
        # kana, or Han characters without kana: the one Han-using language Hearthside speaks is Japanese
        if re.search(r"[぀-ヿ一-鿿]", user_text or ""):
            code = "ja"
        elif re.search(r"[A-Za-z]{3,}", user_text or ""):
            code = "en"
    return f"{_LANG_NAMES.get(code, code or 'unknown')} ({code or '?'})"


def _already_dispatched(source_turn_id: str) -> bool:
    """Did the user turn `source_turn_id` already produce a job (or a request that could not be sent)?"""
    hit = lambda rec: rec.get("source_turn") == source_turn_id or rec.get("turn_id") == source_turn_id
    return any(hit(j) for j in _JOBS.values()) or any(hit(e) for e in _LOG if e.get("outcome") == "unreachable")
def run_clerk(turn_id: str, user_text: str, spoken: str, thought: str = "", reply_lang=None, source_turn_id=None):
    """The post-speech clerk. Blocking; call after_turn() for the threaded version. Never raises."""
    try:
        cfg = config._config()
        if not (cfg.get("enabled") or builtin.available()) or not (user_text or "").strip():
            return None
        role_complete = config._ctx.role_complete if config._ctx is not None else None
        if role_complete is None:
            return None
        proactive = bool(source_turn_id)
        if proactive and _already_dispatched(source_turn_id):
            return None          # his request already went out; "I'm on it" said again must not start it twice
        # the MCP servers' tools plus what the brain itself offers (tools/builtin.py, e.g. reminders)
        tools = builtin.extend(hub._active_tools(cfg))
        if not tools:
            return None
        user = config._user_name()
        limits = config._limits()
        by_name = {f"{server}__{tool['name']}": (server, scfg, tool) for server, scfg, tool in tools}
        content, prev_text = _clerk_content(turn_id, user_text, spoken, thought, reply_lang, source_turn_id)
        messages = [{"role": "system", "content": _clerk_prompt(tools, user, proactive)},
                    {"role": "user", "content": content}]
        role = cfg.get("clerk_role") if cfg.get("clerk_role") in _CLERK_ROLES else "surface"
        try:
            result = role_complete(role, messages, phase="tools", turn_id=turn_id)
        except Exception as error:
            print(f"[tools] clerk call failed: {error}")
            return None
        doc = config._parse_llm_json((result or {}).get("text"))
        if not isinstance(doc, dict):
            _log_event(turn_id, "clerk", "parse", {}, False, "unparsable clerk reply", 0, "clerk")
            return None
        outcome = {"calls": 0, "answers": 0, "refused": 0, "unreachable": 0, "fabricated": 0, "told": 0,
                   "note": str(doc.get("note") or "")[:200]}
        calls = doc.get("calls") if isinstance(doc.get("calls"), list) else []
        for call in calls[:limits["max_calls"]]:
            _run_call(call, turn_id, user_text, prev_text, by_name, limits, outcome, reply_lang, source_turn_id)
        # an open turn carries none of his words from after the agent asked: approvals/answers only on user turns
        answers = [] if proactive else (doc.get("answers") if isinstance(doc.get("answers"), list) else [])
        for item in answers[:limits["max_calls"]]:
            _run_answer(item, turn_id, user_text, outcome, reply_lang)
        _flag_fabrication(doc.get("fabricated"), turn_id, spoken, reply_lang, outcome)
        _mark_told(doc.get("told"), outcome)
        if any(outcome[k] for k in ("calls", "answers", "refused", "unreachable", "fabricated", "told")):
            print(f"[tools] clerk: {outcome}")
        return outcome
    except Exception as error:
        print(f"[tools] clerk error (ignored): {error}")
        return None


def _run_call(call, turn_id, user_text, prev_text, by_name, limits, outcome, reply_lang, source_turn_id):
    """One call the clerk transcribed: verify its quote, keep the agent's own plumbing out of it, send it."""
    if not isinstance(call, dict):
        return
    full = str(call.get("tool") or "")
    arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
    entry = by_name.get(full)
    if entry is None:
        _log_event(turn_id, "clerk", full or "?", arguments, False, "unknown tool", 0, "clerk")
        return
    server, scfg, tool = entry
    if not (config.quote_ok(call.get("quote"), user_text) or (prev_text and config.quote_ok(call.get("quote"), prev_text))):
        outcome["refused"] += 1
        _log_event(turn_id, server, tool["name"], arguments, False,
                   f"refused: quote not in the user's words ({str(call.get('quote'))[:60]!r})", 0, "refused")
        return
    agent = hub.is_hermes_server(server)
    if agent and (tool["name"] in ("answer", "stop") or tool["name"] in AGENT_SYSTEM_TOOLS):
        return   # job control goes through `answers`; status/health are the brain's own plumbing
    if tool["name"] == "ask" and agent and not _await_agent(server, scfg, tool, arguments, turn_id, outcome,
                                                            reply_lang, source_turn_id, call):
        return
    _dispatch(server, scfg, tool, arguments, agent, turn_id, limits, reply_lang, source_turn_id, call, outcome,
              user_text, prev_text)


def _await_agent(server, scfg, tool, arguments, turn_id, outcome, reply_lang, source_turn_id, call):
    """The last look before handing anything over: a dead agent is told to him now, not after a failed run.
    True when the ask may go out."""
    user = config._user_name()
    record = hub.probe_health(server, scfg, force=True)
    if (record and record.get("ok") is False and record.get("reason") in _AGENT_DOWN
            and hub.autostart_config(scfg) is not None):
        # the probe just launched it (or it is still coming up): give it a moment before giving up
        deadline = time.time() + _ASK_START_WAIT
        while (time.time() < deadline and record.get("ok") is False and record.get("reason") in _AGENT_DOWN):
            time.sleep(3)
            record = hub.probe_health(server, scfg, force=True)
    if not (record and record.get("ok") is False):
        return True
    outcome["unreachable"] += 1
    task = str(arguments.get("task") or "")
    why = record.get("detail") or "agent unreachable"
    _log_event(turn_id, server, tool["name"], arguments, False, f"not sent: {why}", 0, "unreachable",
               source_turn=source_turn_id or turn_id, quote=call.get("quote"))
    config._say(server, "system", "not_sent", f"{task[:200]} — {why}")
    if record.get("reason") == "starting":
        advice = f"it was only just launched and is not ready yet. This did not go out; tell {user} and ask him to let you run it again in half a minute"
    else:
        advice = f"this did not go out; tell {user} and ask him to check whether {server} is running"
    jobs._relay(f"(You just agreed to hand \"{task[:80]}\" to {server}, but it cannot be reached right now — {hub._health_note(record)}. {advice})",
                 reply_lang=reply_lang)
    return False


def _dispatch(server, scfg, tool, arguments, agent, turn_id, limits, reply_lang, source_turn_id, call, outcome,
              user_text=None, prev_text=None):
    """She types the command in her bubble, it goes out, and what comes back is logged and handed on."""
    outcome["calls"] += 1
    user = config._user_name()
    sent_at = {}

    def send():
        sent_at["t"] = time.perf_counter()
        try:
            if builtin.find(server) is not None:
                # the user's own words, already quote-checked above: the builder's gate checks them again
                return builtin.call(server, tool["name"], arguments,
                                    {"quote": call.get("quote"), "user_text": user_text or "",
                                     "prev_text": prev_text or "", "turn_id": turn_id})
            text, is_error = hub.HUB.call(server, tool["name"], arguments, limits["call_timeout"])
            return text, not is_error
        except Exception as error:
            return f"call failed: {error}", False

    # she types the command in her bubble first; it goes out the moment the typing is done (her outbox)
    (text, ok), asked = config._type_and_send(server, config._command_line(server, scfg, tool["name"], arguments, agent),
                                                send, quote=call.get("quote"))
    ms = int((time.perf_counter() - sent_at.get("t", time.perf_counter())) * 1000)
    snip = text if len(text) <= 800 else text[:800] + "…"
    _log_event(turn_id, server, tool["name"], arguments, ok, snip[:300], ms, "sent", quote=call.get("quote"))
    if tool["name"] == "ask" and agent:
        parsed = config._parse_llm_json(text) if ok else None
        if isinstance(parsed, dict) and parsed.get("job"):
            jobs._register_job(server, str(arguments.get("task") or ""), turn_id, parsed, reply_lang, source_turn_id,
                               context=str(arguments.get("context") or ""), quote=call.get("quote"), asked=asked)
        else:
            jobs._relay(f"(You just tried to hand \"{str(arguments.get('task') or '')[:80]}\" to {server}, but it did not go out: {snip[:200]}. Tell {user})",
                         reply_lang=reply_lang)
    else:
        jobs._relay(f"(You just used {server}'s {tool['name']} for {user}; the result is in the tool log below — put it in your own words for him, do not read it out, do not name the tool)",
                     f"[tool log] {server}__{tool['name']} {json.dumps(arguments, ensure_ascii=False)} → {'ok' if ok else 'failed'}: {snip}",
                     reply_lang=reply_lang)


def _run_answer(item, turn_id, user_text, outcome, reply_lang):
    """His answer to an agent's question: only his own words, and only for a job that is waiting."""
    if not isinstance(item, dict):
        return
    job = jobs._find_job(str(item.get("job") or ""))
    if job is None:
        return
    if job.get("state") not in TERMINAL and not job.get("pending"):
        return   # a job that is still working takes no instructions; wait for it (the bridge refuses anyway)
    if not config.quote_ok(item.get("quote"), user_text):
        outcome["refused"] += 1
        _log_event(turn_id, job["server"], "answer", {"job": job["job"]}, False,
                   "refused: quote not in the user's words", 0, "refused")
        return
    if (job.get("pending") or {}).get("kind") == "approval":
        return   # approvals are granted by the bridge itself, never from the conversation
    text_answer = item.get("text") if isinstance(item.get("text"), str) else ""
    if not text_answer.strip():
        return   # an answer needs the user's words
    if reply_lang in LANG_NAMES:
        job["reply_lang"] = reply_lang      # the follow-up's language wins for the next relay
    jobs._job_control(job, "answer", {"job": job["job"], "text": text_answer}, turn_id, quote=item.get("quote"))
    outcome["answers"] += 1


def _flag_fabrication(fab, turn_id, spoken, reply_lang, outcome):
    """She reported a result a helper never gave: tell her to take it back at once."""
    if not (isinstance(fab, dict) and config.quote_ok(fab.get("quote"), spoken)):
        return
    quote = str(fab.get("quote") or "").strip()
    agent_name = str(fab.get("agent") or "").strip()[:40]
    running = [j for j in _JOBS.values() if j.get("state") not in TERMINAL
               and (not agent_name or j["server"] == agent_name)]
    for job in running:
        job["fabricated"] = True          # the real result, when it comes, must tell her to correct herself
    state_note = "it is still working, the result has not come back" if running else "nothing was ever handed over"
    outcome["fabricated"] += 1
    _log_event(turn_id, agent_name or "?", "fabrication", {}, False,
               f"she reported a result that does not exist: {quote[:200]}", 0, "fabrication")
    config._say(agent_name or "?", "system", "fabricated", quote[:300])
    correction_key = running[0]["key"] if running else None
    _relay_fabrication(quote, agent_name, state_note, reply_lang, correction_key)


def _relay_fabrication(quote, agent_name, state_note, reply_lang, correction_key):
    user = config._user_name()
    jobs._relay(f"(What you just told {user} — \"{quote[:100]}\" — is not true: {agent_name or 'the helper'} never gave you any result ({state_note}). "
                 f"Tell him right away that you made it up and stop making things up; report again when the real result comes in)", reply_lang=reply_lang,
                 key=correction_key, tag="correction")


def _mark_told(told, outcome):
    """The results she has already told him: their relay turns are dropped, nothing more to say."""
    for job_id in (told if isinstance(told, list) else [])[:10]:
        job = jobs._find_job(str(job_id or ""))
        if job is not None and job.get("state") in TERMINAL and (job.get("notice") or {}).get("queued"):
            if not job["notice"].get("delivered"):
                jobs._mark_delivered(job)
                outcome["told"] += 1


def after_turn(turn_id: str, user_text: str, spoken: str, thought: str = "", reply_lang=None, source_turn_id=None):
    """Threaded entry point used by the brain after a turn's text is final (source_turn_id: see run_clerk)."""
    cfg = config._config()
    if not (cfg.get("enabled") or builtin.available()) or not (user_text or "").strip():
        return
    if not builtin.available() and not any(isinstance(s, dict) and s.get("enabled")
                                          for s in (cfg.get("mcpServers") or {}).values()):
        return
    threading.Thread(target=run_clerk, args=(turn_id, user_text, spoken, thought, reply_lang, source_turn_id),
                     daemon=True, name="hearthside-clerk").start()


# ── What she knows about her tools: the block for her prompts.
def _job_line(job: dict) -> str:
    step = job.get("step") or ""
    state = _STATE_NAMES.get(job.get("state"), job.get("state", ""))
    tail = f", {step[:80]}" if step and job.get("state") == "running" else ""
    if job.get("state") not in TERMINAL and job.get("started"):
        tail += f", running for {int(time.time() - float(job['started']))}s"
    return f"- {job['server']}: {job['task'][:120]} ({state}{tail})"


def capability_block(voice: str = "self") -> str | None:
    """The [Your tools] block for her prompts (voice="self") or [Her tools] for the thinking layer (voice="third")."""
    cfg = config._config()
    if not (cfg.get("enabled") or builtin.available()):
        return None
    tools = builtin.extend(hub._active_tools(cfg))
    if not tools:
        return None
    user = config._user_name()
    third = voice == "third"
    she = "she" if third else "you"
    by_server = {}
    for server, scfg, tool in tools:
        by_server.setdefault(server, (scfg, []))[1].append(tool)
    lines = ["[Her tools]" if third else "[Your tools]", f"What can run errands for {user}:"]
    lines.extend(_server_line(server, stools, user, she) for server, (scfg, stools) in by_server.items())
    lines.extend(_usage_rules(third, user, she))
    lines.extend(_job_lines(user, she))
    return "\n".join(lines)


def _server_line(server, stools, user, she) -> str:
    """One enabled server in her words: what it is for, and whether it can be reached right now."""
    custom = builtin.describe(server, third=(she == "she"))
    if custom:
        return custom                      # a tool the brain itself offers (reminders)
    if not hub.is_hermes_server(server):
        # names and the first sentence of each description: enough for her to say what her own tools are
        details = "; ".join(f"{t['name']}: {(t.get('description') or '').strip()[:90]}" for t in stools[:6])
        return f"- {server}: a set of small tools you can use directly ({details})"
    default = (f"Hermes, the one helper program that runs errands for {she}: he can search the web, look at {user}'s computer screen, read his mail and write drafts, "
               f"order food online — hand him the task and he reports back when he is done.")
    line = f"- {server}: {default}"
    record = _HEALTH.get(server)
    if record and record.get("ok") is False:
        line += (f" (note: it cannot be reached right now — {hub._health_note(record)}. {she} must not agree to use it; "
                 f"tell {user} it is unavailable and to go and take a look)")
    return line


def _usage_rules(third, user, she) -> list:
    """When she may use a tool, in the voice of the block (third: the thinking layer reasons about her)."""
    if third:
        return [
            f"Rules: it is used only when {user} clearly asks her to do something and she is willing. Only once she says out loud that she agrees is the thing handed over by the system, "
            f"so she must not say \"I've already done it\". Whether to help is up to her: she may refuse, stall, find it a bother, bargain; she must never go ahead with anything he did not ask for.",
            "Tool results only reach her as [tool log]; no log means no result yet — when you guide her, never invent what was found, "
            "never let her say \"found it / sent it to you / already done\", and never answer on the tool's behalf a question it asked him.",
        ]
    return [
        f"How it works: it is used only when {user} clearly asks you to do something this turn and you are willing. Once you say out loud that you agree, the thing only then starts running "
        f"(the system hands it over), so do not say \"I've already done it\" — just accept first; someone reminds you when the result comes back and you can tell him then. "
        f"Whether to help is up to you: you may refuse, stall, find it a bother, bargain. You must not go ahead with anything he did not ask for.",
        "Tool results only reach you as [tool log]; no log means no result yet — never invent what was found, "
        "never say \"found it / sent it to you / already done\", and do not answer on the tool's behalf a question it asked him. Wait until he answers and the log arrives.",
    ]


def _job_lines(user, she) -> list:
    """Every job on her stage: running, waiting on him, just arrived, just finished — or nothing at all."""
    out = []
    now = time.time()
    running = [j for j in _JOBS.values() if j.get("state") not in TERMINAL]
    recent = [j for j in _JOBS.values() if j.get("state") in TERMINAL and now - float(j.get("updated") or 0) < 900]
    if running:
        out.append(f"Things being done for him right now (not one result has come back — if he asks, all you can say is that it is still running; shop name, address, rating, any number: "
                   f"not one may be reported, and reporting one means {she} made it up):")
        out.extend(_job_line(j) for j in running[-5:])
    waiting = [j for j in running if j.get("pending") and (j.get("pending") or {}).get("kind") != "approval"]
    if waiting:
        out.append(f"It is asking him (only once he answers can {she} answer for it):")
        for job in waiting[-5:]:
            out.append(f"- {job['server']}: asking him — {str((job['pending'] or {}).get('text') or '')[:200]}")
    fresh = [j for j in recent if (j.get("notice") or {}).get("queued") and not (j.get("notice") or {}).get("delivered")]
    recent = [j for j in recent if j not in fresh]
    if fresh:
        own_words = "your own words" if she == "you" else "her own words"
        out.append(f"News that just arrived and {user} has not heard yet (put the gist in {own_words} this turn — if he is talking about something else, answer him first and then slip it in; "
                   f"do not read it out, do not name the tool):")
        for job in fresh[-3:]:
            body = str(job.get("result") or job.get("error") or "").strip().replace("\n", " ")[:600]
            verdict = "finished" if job.get("state") == "done" else ("failed" if job.get("state") == "failed" else "stopped")
            out.append(f"- {job['server']}: \"{job['task'][:80]}\" → {verdict}: {body}")
    if recent:
        out.append("Things that just finished (their result has already been passed on):")
        out.extend(_job_line(j) for j in recent[-3:])
    if not running and not recent and not fresh:
        out.append(f"Nothing is being done for {user} right now and nothing has just finished — so there is no result to report; "
                   f"if {she} seemed to agree to something earlier and it is not here, that thing was never handed over.")
    return out
