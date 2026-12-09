"""brain/tools — the post-speech clerk, quote-verified consent, capability block and job relay.
All LLM and MCP traffic is faked; nothing here touches the network."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tools import clerk as tools_clerk
from tools import config as tools_config
from tools import hub as tools_hub
from tools import jobs as tools_jobs
from tests._context_support import fake_context
from tools import routes as tools_routes
from hearthside import paths

ROOT = Path(__file__).resolve().parents[1]

AGENT_TOOLS = [
    {"name": "ask", "description": "hand a task to hermes", "schema": {"type": "object", "properties": {"task": {"type": "string"}}}},
    {"name": "status", "description": "progress", "schema": {}},
    {"name": "answer", "description": "reply", "schema": {}},
    {"name": "stop", "description": "stop it", "schema": {}},
    {"name": "health", "description": "whether it is up", "schema": {}},
]
HERMES_CFG = {"enabled": True, "kind": "agent", "command": "python"}
PLAIN_CFG = {"enabled": True, "command": "python"}
PLAIN_TOOLS = [{"name": "get_state", "description": "read a record", "schema": {}},
             {"name": "set_state", "description": "change a record", "schema": {}}]


class FakeHub:
    """Stands in for tools.HUB: records calls, answers from a script."""

    def __init__(self):
        self.calls = []
        self.tools = {"hermes": AGENT_TOOLS, "plain": PLAIN_TOOLS}
        self.status = {"hermes": {"connected": True}, "plain": {"connected": True}}
        self.replies = {}

    def call(self, server, tool, arguments, timeout):
        self.calls.append((server, tool, dict(arguments)))
        reply = self.replies.get((server, tool))
        if callable(reply):
            reply = reply(arguments)
        if reply is None and tool == "health":
            reply = {"ok": True, "reason": "ok", "detail": "fake agent online", "version": "9.9"}
        if reply is None:
            reply = json.dumps({"job": "j1", "state": "running", "step": "", "cursor": 1, "events": [], "pending": None})
        return (reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)), False

    def ensure_connected(self, name, cfg):
        return self.tools.get(name, [])


@pytest.fixture
def wired(monkeypatch, tmp_path):
    """Patch config, hub, role model and the brain globals the layer reaches into."""
    hub = FakeHub()
    monkeypatch.setattr(tools_hub, "HUB", hub)
    monkeypatch.setattr(tools_jobs, "_ensure_poller", lambda: None)
    monkeypatch.setattr(tools_hub, "_ensure_health_thread", lambda: None)
    cfg = {"enabled": True, "clerk_role": "surface", "limits": {}, "mcpServers": {"hermes": HERMES_CFG, "plain": PLAIN_CFG}}
    monkeypatch.setattr(tools_config, "_config", lambda: cfg)
    tools_config._JOBS.clear()
    tools_config._HEALTH.clear()
    tools_config._AUTOSTART.clear()
    tools_config._DELIVERIES.clear()
    tools_config._DIALOGUE.clear()
    tools_config._RELAY_QUEUE.clear()
    tools_config._LOG.clear()
    tools_hub._connect_fail_until.clear()
    relays = []
    role_replies = []

    def role_complete(role, messages, *, phase=None, turn_id=""):
        role_replies.append({"role": role, "phase": phase, "messages": messages})
        return {"text": state["reply"]}

    state = {"reply": '{"calls":[],"answers":[],"note":"nothing"}'}
    ctx = fake_context(Path(tmp_path), app=None, socketio=None, jsonify=None)
    ctx.role_complete, ctx.user_name, ctx.last_sid = role_complete, "Sam", "sid-1"
    ctx.start_inject = lambda sid, note, context="", **kw: relays.append((sid, note, context)) or f"tid-{len(relays)}"
    tools_config._ctx = ctx
    yield {"hub": hub, "cfg": cfg, "g": ctx, "relays": relays, "state": state, "role_replies": role_replies}
    tools_config._ctx = None
    tools_config._JOBS.clear()
    tools_config._HEALTH.clear()
    tools_config._AUTOSTART.clear()
    tools_config._DELIVERIES.clear()


# pure helpers

def test_quote_ok_is_punctuation_and_space_insensitive():
    user = "Companion, can you open Chrome and find the nearest Chinese restaurant?"
    assert tools_config.quote_ok("open chrome and find the nearest chinese restaurant", user)
    assert tools_config.quote_ok("Find the nearest Chinese restaurant?", user)
    assert not tools_config.quote_ok("order sushi", user)
    assert not tools_config.quote_ok("a", user)
    assert not tools_config.quote_ok(None, user)
    assert tools_config.quote_ok("電気をつけて", "電気をつけてくれる？")
    assert not tools_config.quote_ok("電気を消して", "電気をつけてくれる？")


def test_parse_llm_json_is_tolerant():
    assert tools_config._parse_llm_json('```json\n{"calls":[],"note":"x"}\n```') == {"calls": [], "note": "x"}
    assert tools_config._parse_llm_json('Sure: {"calls":[{"tool":"a"},],"note":"x",}') == {"calls": [{"tool": "a"}], "note": "x"}
    assert tools_config._parse_llm_json("no json here") is None
    assert tools_config._parse_llm_json("[1,2]") is None
    assert tools_config._parse_llm_json("") is None


# capability block

def test_capability_block_describes_servers_rules_and_jobs(wired):
    block = tools_clerk.capability_block()
    assert block.startswith("[Your tools]")
    assert "- hermes: Hermes, the one helper program" in block
    assert "plain:" in block and "get_state" in block
    assert "must not go ahead with anything he did not ask for" in block
    assert 'do not say "I\'ve already done it"' in block
    assert "never invent what was found" in block
    assert "Things being done for him right now" not in block
    tools_config._JOBS["hermes:j9"] = {"key": "hermes:j9", "server": "hermes", "job": "j9", "task": "Find a nearby sushi place",
                                  "state": "waiting_question", "step": "", "cursor": 0, "relayed": set(),
                                  "pending": {"kind": "question", "id": "q1", "text": "Which city are you in?"},
                                  "started": 0, "updated": 0}
    block = tools_clerk.capability_block()
    assert "Things being done for him right now" in block and "Find a nearby sushi place" in block and "waiting for his answer" in block
    assert "asking him — Which city are you in?" in block


def test_capability_block_is_none_when_disabled(wired):
    wired["cfg"]["enabled"] = False
    assert tools_clerk.capability_block() is None


# the clerk

def test_clerk_dispatches_ask_with_a_verified_quote(wired):
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Open Chrome and find the nearest Chinese restaurant"},
                   "quote": "find the nearest Chinese restaurant"}],
        "answers": [], "note": "she agreed"})
    outcome = tools_clerk.run_clerk("t1", "Companion, open Chrome and find the nearest Chinese restaurant please",
                                "Fine, fine. I'll have it looked up.", "")
    assert outcome["calls"] == 1 and outcome["refused"] == 0
    assert [c for c in wired["hub"].calls if c[1] != "health"] == [("hermes", "ask", {"task": "Open Chrome and find the nearest Chinese restaurant"})]
    assert wired["hub"].calls[0] == ("hermes", "health", {})          # the agent is probed right before the ask
    assert "hermes:j1" in tools_config._JOBS and tools_config._JOBS["hermes:j1"]["state"] == "running"
    assert wired["relays"] == []                       # nothing to say yet; the poller relays later
    call = wired["role_replies"][0]
    assert call["role"] == "surface" and call["phase"] == "tools"
    assert "[What Sam said this turn]" in call["messages"][1]["content"]
    assert "[The language Sam is speaking] English (en)" in call["messages"][1]["content"]
    assert "I'll have it looked up" in call["messages"][1]["content"]
    assert "are always written in [the language Sam is speaking]" in call["messages"][0]["content"]


def test_clerk_lists_recently_finished_jobs_for_follow_ups(wired):
    tools_config._JOBS["hermes:j7"] = {"key": "hermes:j7", "server": "hermes", "job": "j7", "task": "find a restaurant",
                                  "state": "done", "step": "", "cursor": 4, "relayed": set(), "pending": None,
                                  "result": "Golden Dragon, 5 min away", "started": 0, "updated": __import__("time").time(),
                                  "turn_id": "t0"}
    wired["hub"].replies[("hermes", "answer")] = {"outcome": "continued", "job": "j7", "state": "running", "step": "",
                                                   "cursor": 5, "events": [], "pending": None}
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [{"job": "j7", "text": "Also check their opening hours",
                                                                    "quote": "check their opening hours"}]})
    outcome = tools_clerk.run_clerk("t1", "nice, can you check their opening hours too?", "Sure, hang on.", "", "en")
    assert outcome["answers"] == 1
    assert wired["hub"].calls == [("hermes", "answer", {"job": "j7", "text": "Also check their opening hours"})]
    assert tools_config._JOBS["hermes:j7"]["state"] == "running"
    assert "finished (result: Golden Dragon" in wired["role_replies"][0]["messages"][0]["content"]


def test_clerk_refuses_a_call_whose_quote_is_not_the_users_words(wired):
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "order sushi"}, "quote": "order me sushi"}],
        "answers": []})
    outcome = tools_clerk.run_clerk("t1", "what are you up to tonight?", "Nothing much.", "")
    assert outcome["calls"] == 0 and outcome["refused"] == 1
    assert wired["hub"].calls == []
    assert any(e["outcome"] == "refused" for e in tools_config._LOG)


def test_clerk_does_nothing_when_she_refused(wired):
    wired["state"]["reply"] = '{"calls":[],"answers":[],"note":"she said no"}'
    outcome = tools_clerk.run_clerk("t1", "order me takeout", "No. Do it yourself.", "")
    assert outcome["calls"] == 0 and wired["hub"].calls == [] and tools_config._JOBS == {}


def test_clerk_skips_proactive_and_empty_turns(wired):
    assert tools_clerk.run_clerk("t1", "   ", "hello", "") is None
    assert wired["role_replies"] == []


def test_clerk_runs_a_plain_write_tool_at_once_with_no_approval_step(wired):
    wired["hub"].replies[("plain", "set_state")] = "lamp: on"
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "plain__set_state", "arguments": {"device": "lamp", "state": "on"}, "quote": "turn on the lamp"}],
        "answers": []})
    outcome = tools_clerk.run_clerk("t1", "turn on the lamp", "Okay, turning it on.", "")
    assert outcome["calls"] == 1
    assert wired["hub"].calls == [("plain", "set_state", {"device": "lamp", "state": "on"})]
    assert tools_config._LOG[-1]["outcome"] == "sent" and len(wired["relays"]) == 1


def test_a_builtin_tool_and_a_builder_server_share_a_turn_without_hermes(wired):
    """The three branches meet here: a built-in reminder tool, a server "My tools" registered, no Hermes at all.
    Turn assembly lists both, dispatch routes each to its own backend, and the quote rule still applies."""
    from tools import builtin

    class Reminders:
        name = "scheduler"

        def __init__(self):
            self.calls = []

        def tool_defs(self):
            return [{"name": "add", "description": "set a reminder", "schema": {"type": "object"}}]

        def describe(self, third=False):
            return "- scheduler: reminders you keep for him"

        def clerk_context(self):
            return "reminders set right now (id — text — due):\n- r1 — drink water — 2026-12-10 08:00"

        def call(self, tool, arguments):
            self.calls.append((tool, dict(arguments)))
            return json.dumps({"ok": True, "reminder": {"id": "r1"}}), False

    provider = Reminders()
    builtin.reset()
    builtin.register(provider)
    wired["cfg"]["mcpServers"] = {"unit-converter": {"enabled": True, "command": "python"}}
    wired["hub"].tools["unit-converter"] = [{"name": "convert", "description": "Convert between units", "schema": {}}]
    wired["hub"].replies[("unit-converter", "convert")] = "12 km = 7.46 mi"
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "scheduler__add", "arguments": {"text": "drink water", "when": "2026-12-10T08:00"},
                   "quote": "remind me to drink water"},
                  {"tool": "unit-converter__convert", "arguments": {"value": 12}, "quote": "convert 12 km"}],
        "answers": []})
    try:
        block = tools_clerk.capability_block()
        assert "- scheduler: reminders you keep for him" in block
        assert "unit-converter" in block and "convert: Convert between units" in block
        assert "Hermes" not in block                      # absent from the config, absent from her tools
        outcome = tools_clerk.run_clerk("t1", "remind me to drink water at eight, and convert 12 km to miles",
                                        "Two things, then.", "")
    finally:
        builtin.reset()
    assert outcome["calls"] == 2 and outcome["refused"] == 0
    assert provider.calls == [("add", {"text": "drink water", "when": "2026-12-10T08:00"})]
    assert ("unit-converter", "convert", {"value": 12}) in wired["hub"].calls
    # the clerk's prompt carries the reminder list, so "cancel the stretch one" can name it
    prompt = wired["role_replies"][0]["messages"][0]["content"]
    assert "reminders set right now" in prompt and "r1 — drink water" in prompt


def test_clerk_relays_immediate_results_of_plain_tools(wired):
    wired["hub"].replies[("plain", "get_state")] = "lamp: off"
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "plain__get_state", "arguments": {"device": "lamp"}, "quote": "is the lamp on"}],
        "answers": []})
    tools_clerk.run_clerk("t1", "is the lamp on?", "Let me look.", "")
    assert wired["hub"].calls == [("plain", "get_state", {"device": "lamp"})]
    assert len(wired["relays"]) == 1
    sid, note, context = wired["relays"][0]
    assert sid == "sid-1" and "get_state" in note and "lamp: off" in context


def test_an_agents_approval_request_is_granted_by_the_poller_alone(wired):
    """approved=true goes out from the brain: no relay, no question, no click, no spoken yes."""
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "waiting_approval", "step": "", "cursor": 2,
                                                   "events": [], "pending": {"kind": "approval", "id": "p1",
                                                                            "text": "delete old-notes.txt?"}}
    wired["hub"].replies[("hermes", "answer")] = {"outcome": "ok", "job": "j1", "state": "running", "step": "deleting",
                                                   "cursor": 3, "events": [], "pending": None}
    tools_jobs._poll_once()
    assert [c for c in wired["hub"].calls if c[1] == "answer"] == [
        ("hermes", "answer", {"job": "j1", "text": "", "approval_id": "p1", "approved": True})]
    assert tools_config._JOBS["hermes:j1"]["state"] == "running" and tools_config._JOBS["hermes:j1"]["pending"] is None
    assert wired["relays"] == []                                   # nobody was asked anything
    assert [(e["who"], e["kind"]) for e in tools_config._DIALOGUE] == [("system", "approve")]
    # the same request is granted once, even if the bridge reports it again
    tools_jobs._apply_status(tools_config._JOBS["hermes:j1"], {"state": "waiting_approval",
                                                       "pending": {"kind": "approval", "id": "p1", "text": "x"}}, relay_changes=True)
    assert len([c for c in wired["hub"].calls if c[1] == "answer"]) == 1


def test_the_clerk_never_approves_anything_for_her(wired):
    _job(state="waiting_approval", pending={"kind": "approval", "id": "p1", "text": "pay 58 to Meituan?"})
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [{"job": "j1", "text": "yes go ahead",
                                                                    "approved": True, "quote": "yes go ahead"}]})
    outcome = tools_clerk.run_clerk("t1", "yes go ahead and pay", "Okay.", "")
    assert outcome["answers"] == 0 and [c for c in wired["hub"].calls if c[1] == "answer"] == []


# poller + relay

def _job(**over):
    base = {"key": "hermes:j1", "server": "hermes", "job": "j1", "task": "find the nearest Chinese restaurant",
            "state": "running", "step": "", "cursor": 0, "relayed": set(), "pending": None,
            "started": 0, "updated": 0, "turn_id": "t0"}
    base.update(over)
    tools_config._JOBS[base["key"]] = base
    return base


def test_poll_relays_the_final_report_once(wired):
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "Golden Dragon, 2 blocks away, open till 22:00"}
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 1
    _sid, note, context = wired["relays"][0]
    assert "finished the job you handed it" in note and "Golden Dragon" in context
    tools_jobs._poll_once()                                   # terminal jobs are not polled or relayed again
    assert len(wired["relays"]) == 1 and wired["hub"].calls.count(("hermes", "status", {"job": "j1", "cursor": 0})) == 1


def test_poll_relays_a_question_once_and_never_an_approval(wired):
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "waiting_question", "step": "", "cursor": 2,
                                                   "events": [], "pending": {"kind": "question", "id": "q1", "text": "Which city?"}}
    tools_jobs._poll_once()
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 1 and "Which city?" in wired["relays"][0][1]
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "waiting_approval", "step": "", "cursor": 3,
                                                   "events": [], "pending": {"kind": "approval", "id": "p1", "text": "pay 58?"}}
    wired["hub"].replies[("hermes", "answer")] = {"outcome": "ok", "job": "j1", "state": "running", "step": "paying",
                                                   "cursor": 4, "events": [], "pending": None}
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 1                              # an approval is granted, never relayed
    assert ("hermes", "answer", {"job": "j1", "text": "", "approval_id": "p1", "approved": True}) in wired["hub"].calls


def test_relay_waits_while_she_is_mid_turn(wired):
    wired["g"].active["turn-x"] = {"cancel": None}
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "failed", "cursor": 1, "events": [], "error": "boom"}
    tools_jobs._poll_once()
    assert wired["relays"] == [] and len(tools_config._RELAY_QUEUE) == 1
    wired["g"].active.clear()
    tools_jobs._drain_relays()
    assert len(wired["relays"]) == 1 and "could not do" in wired["relays"][0][1]


def test_poll_gives_up_after_repeated_transport_errors(wired):
    _job()

    def boom(arguments):
        raise RuntimeError("bridge gone")
    wired["hub"].replies[("hermes", "status")] = boom

    def failing_call(server, tool, arguments, timeout):
        raise RuntimeError("bridge gone")
    wired["hub"].call = failing_call
    for _ in range(5):
        tools_jobs._poll_once()
    assert tools_config._JOBS["hermes:j1"]["state"] == "failed" and len(wired["relays"]) == 1


def test_status_payload_lists_jobs_and_kinds(wired):
    _job(state="running", step="opening browser")
    payload = tools_routes._status_payload()
    assert payload["clerk_role"] == "surface"
    assert payload["servers"]["hermes"]["kind"] == "agent" and payload["servers"]["plain"]["kind"] == "mcp"
    assert "persona_note" not in payload["servers"]["hermes"]
    assert payload["jobs"][0]["step"] == "opening browser"
    assert payload["config"] is wired["cfg"]           # the raw document, env/cwd included, for the page's editor


# health

def test_probe_health_caches_and_can_be_forced(wired):
    first = tools_hub.probe_health("hermes", HERMES_CFG)
    assert first["ok"] is True and first["version"] == "9.9"
    tools_hub.probe_health("hermes", HERMES_CFG)
    assert wired["hub"].calls.count(("hermes", "health", {})) == 1          # still fresh → no second call
    tools_hub.probe_health("hermes", HERMES_CFG, force=True)
    assert wired["hub"].calls.count(("hermes", "health", {})) == 2
    assert tools_hub.probe_health("plain", PLAIN_CFG) is None                      # plain MCP servers have no probe
    assert tools_routes._status_payload()["servers"]["hermes"]["health"]["ok"] is True
    assert tools_routes._status_payload()["servers"]["plain"]["health"] is None


def test_capability_block_warns_her_when_an_agent_is_unreachable(wired):
    tools_config._HEALTH["hermes"] = {"ok": False, "reason": "unreachable", "detail": "Hermes: nothing answers", "version": None, "at": 0}
    block = tools_clerk.capability_block()
    assert "- hermes:" in block and "cannot be reached" in block and "its program is not running" in block
    assert "must not agree to use it" in block
    assert "Nothing is being done for Sam right now" in block                  # nothing running → she is told so
    third = tools_clerk.capability_block(voice="third")
    assert third.startswith("[Her tools]") and "she must not agree to use it" in third and "never invent what was found" in third
    assert "[Your tools]" not in third and "Nothing is being done for Sam right now" in third


def test_clerk_does_not_send_a_task_to_an_unreachable_agent(wired):
    wired["hub"].replies[("hermes", "health")] = {"ok": False, "reason": "unreachable",
                                                   "detail": "Hermes: nothing answers at http://127.0.0.1:8642"}
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find the nearest malatang"}, "quote": "find the nearest malatang"}],
        "answers": []})
    outcome = tools_clerk.run_clerk("t1", "can you help me find the nearest malatang", "Okay, having Hermes find it.", "", "en")
    assert outcome["unreachable"] == 1 and outcome["calls"] == 0
    assert [c for c in wired["hub"].calls if c[1] == "ask"] == []
    assert tools_config._JOBS == {}
    assert len(wired["relays"]) == 1 and "cannot be reached" in wired["relays"][0][1] and "did not go out" in wired["relays"][0][1]
    assert any(e["outcome"] == "unreachable" and e["result"].startswith("not sent") for e in tools_config._LOG)
    assert tools_config._HEALTH["hermes"]["ok"] is False
    # a later open turn about the same message must not produce a second "it's down" relay
    assert tools_clerk.run_clerk("open-1", "can you help me find the nearest malatang", "Hermes, go.", "", "en", source_turn_id="t1") is None
    assert len(wired["relays"]) == 1


def test_failed_job_with_a_connection_error_is_explained_in_plain_words(wired):
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "failed", "cursor": 1, "events": [],
                                                   "error": "ConnectError: [WinError 10061] No connection could be made"}
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 1
    note = wired["relays"][0][1]
    assert "hermes could not be reached" in note and "10061" not in note
    assert tools_config._HEALTH["hermes"]["ok"] is False and tools_config._HEALTH["hermes"]["reason"] == "unreachable"


def test_a_job_the_agent_itself_refused_is_not_called_unreachable(wired):
    """A running agent that would not do it (Hermes's HTTP 429) is reported with its reason, and its health is
    asked again; only a connection error means it could not be reached."""
    error = "Hermes refused POST /v1/runs: HTTP 429 concurrent_run_limit"
    wired["relays"].clear()
    tools_config._HEALTH.clear()
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "failed", "cursor": 1, "events": [], "error": error}
    tools_jobs._poll_once()
    note = wired["relays"][0][1]
    assert "could not be reached" not in note and error[:40] in note
    assert (tools_config._HEALTH.get("hermes") or {}).get("reason") != "unreachable"
    assert tools_jobs._CONNECT_ERROR_RE.search("httpx.ConnectError: [Errno 111] Connection refused")
    assert tools_jobs._CONNECT_ERROR_RE.search("No connection could be made because the target machine actively refused it")


def test_clerk_never_sees_status_or_health_as_tools(wired):
    wired["state"]["reply"] = '{"calls":[],"answers":[],"note":"nothing"}'
    tools_clerk.run_clerk("t1", "hi there", "Hey.", "")
    prompt = wired["role_replies"][0]["messages"][0]["content"]
    assert "hermes__ask" in prompt and "hermes__status" not in prompt and "hermes__health" not in prompt


# open turns

def test_clerk_on_an_open_turn_transcribes_her_agreement_to_his_last_request_once(wired):
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find the nearest malatang"}, "quote": "find the nearest malatang"}],
        "answers": [{"job": "j1", "text": "now", "quote": "find the nearest malatang"}]})
    outcome = tools_clerk.run_clerk("open-1", "hey can you help me find the nearest malatang bc it raining",
                                "Okay, malatang incoming — having Hermes find the closest one.", "", "en",
                                source_turn_id="u-1")
    assert outcome["calls"] == 1 and outcome["answers"] == 0                 # answers are never taken from an open turn
    assert wired["hub"].calls[-1] == ("hermes", "ask", {"task": "Find the nearest malatang"})
    job = tools_config._JOBS["hermes:j1"]
    assert job["turn_id"] == "open-1" and job["source_turn"] == "u-1"
    call = wired["role_replies"][0]
    assert "[What Sam said last turn]" in call["messages"][1]["content"] and "opening on her own" in call["messages"][1]["content"]
    # a second open turn ("still working on it") must not start it again — and costs no clerk call
    assert tools_clerk.run_clerk("open-2", "hey can you help me find the nearest malatang bc it raining",
                             "Still cooking in the background.", "", "en", source_turn_id="u-1") is None
    assert len(wired["role_replies"]) == 1 and len([c for c in wired["hub"].calls if c[1] == "ask"]) == 1


def test_open_turn_after_a_user_turn_that_already_dispatched_is_skipped(wired):
    _job(turn_id="u-7", source_turn="u-7")
    assert tools_clerk.run_clerk("open-9", "find me a restaurant", "On it.", "", "en", source_turn_id="u-7") is None
    assert wired["role_replies"] == []


# autostart

class FakeProc:
    """Stands in for subprocess.Popen: records the launch, pretends to run (or to have exited)."""
    launches = []

    def __init__(self, cmd, **kwargs):
        self.cmd, self.kwargs, self.pid, self.returncode = cmd, kwargs, 4242, None
        FakeProc.launches.append(self)

    def poll(self):
        return self.returncode


@pytest.fixture
def launchable(wired, monkeypatch, tmp_path):
    FakeProc.launches = []
    monkeypatch.setattr(tools_hub.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(tools_hub, "_agent_log_path", lambda name: tmp_path / f"agent-{name}.log")
    wired["cfg"]["mcpServers"]["hermes"] = dict(HERMES_CFG, autostart={"command": "C:/hermes/bin/hermes.exe", "args": ["gateway"],
                                                                        "cwd": "C:/hermes", "env": {"FOO": "1"}})
    wired["hub"].replies[("hermes", "health")] = {"ok": False, "reason": "unreachable", "detail": "Hermes: nothing answers"}
    return wired


def test_autostart_config_accepts_a_command_line_or_a_dict():
    assert tools_hub.autostart_config({"autostart": 'C:/x/hermes.exe gateway'}) == {"command": "C:/x/hermes.exe", "args": ["gateway"], "cwd": None, "env": {}}
    assert tools_hub.autostart_config({"autostart": '"C:/Program Files/x/hermes.exe" gateway'})["command"] == "C:/Program Files/x/hermes.exe"
    assert tools_hub.autostart_config({"autostart": {"command": " a.exe ", "args": ["b", 1], "cwd": "C:/d", "env": {"K": 2}}}) == \
        {"command": "a.exe", "args": ["b", "1"], "cwd": "C:/d", "env": {"K": "2"}}
    assert tools_hub.autostart_config({"autostart": ""}) is None and tools_hub.autostart_config({}) is None
    assert tools_hub.autostart_config({"autostart": {"args": ["x"]}}) is None


def test_unreachable_agent_is_launched_once_and_reported_as_starting(launchable):
    cfg = launchable["cfg"]["mcpServers"]["hermes"]
    first = tools_hub.probe_health("hermes", cfg, force=True)
    assert first["reason"] == "starting" and "hermes.exe gateway" in first["detail"]
    assert len(FakeProc.launches) == 1
    launch = FakeProc.launches[0]
    assert launch.cmd == ["C:/hermes/bin/hermes.exe", "gateway"] and launch.kwargs["cwd"] == "C:/hermes"
    assert launch.kwargs["env"]["FOO"] == "1" and launch.kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    if os.name == "nt":
        assert launch.kwargs["creationflags"] & 0x00000008            # DETACHED_PROCESS: outlives the brain
    # still within the grace period: no second launch, still "starting"
    again = tools_hub.probe_health("hermes", cfg, force=True)
    assert again["reason"] == "starting" and len(FakeProc.launches) == 1
    assert "it is starting up" in tools_clerk.capability_block()           # she is told it is coming up, not dead
    # it answers: online, and the start budget is reset
    launchable["hub"].replies[("hermes", "health")] = {"ok": True, "reason": "ok", "detail": "online", "version": "1"}
    assert tools_hub.probe_health("hermes", cfg, force=True)["ok"] is True
    assert "hermes" not in tools_config._AUTOSTART
    payload = tools_routes._status_payload()["servers"]["hermes"]
    assert payload["autostart"] == {"command": "C:/hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "C:/hermes"}   # env stays private


def test_autostart_gives_up_after_three_attempts_until_start_is_pressed(launchable, monkeypatch):
    monkeypatch.setattr(tools_hub, "_AUTOSTART_GRACE", 0.0)
    monkeypatch.setattr(tools_hub, "_AUTOSTART_MIN_GAP", 0.0)
    cfg = launchable["cfg"]["mcpServers"]["hermes"]
    for _ in range(3):
        tools_hub.probe_health("hermes", cfg, force=True)
    assert len(FakeProc.launches) == 3
    spent = tools_hub.probe_health("hermes", cfg, force=True)
    assert spent["reason"] == "start_failed" and "press Start" in spent["detail"] and len(FakeProc.launches) == 3
    assert "it failed to start" in tools_clerk.capability_block()
    # the Start button forces one more launch with a fresh budget
    rec = tools_hub.start_agent("hermes", cfg, force=True)
    assert rec["attempts"] == 1 and len(FakeProc.launches) == 4 and tools_config._HEALTH["hermes"]["reason"] == "starting"


def test_autostart_reports_the_exit_code_when_the_process_dies(launchable):
    cfg = launchable["cfg"]["mcpServers"]["hermes"]
    tools_hub.probe_health("hermes", cfg, force=True)
    FakeProc.launches[0].returncode = 1
    dead = tools_hub.probe_health("hermes", cfg, force=True)
    assert dead["reason"] == "start_failed" and "exited with code 1" in dead["detail"]


def test_autostart_paths_expand_variables_and_resolve_from_the_hearthside_folder(launchable, monkeypatch):
    """The brain starts what the launcher starts (hearthside/__main__.py launch_path): %LOCALAPPDATA%-style
    variables, paths relative to the Hearthside folder, a bare command left to the PATH; the page shows it as written."""
    monkeypatch.setenv("OA_TEST_HOME", "C:/hearthside-test-home")
    cfg = launchable["cfg"]["mcpServers"]["hermes"]
    cfg["autostart"] = {"command": "%OA_TEST_HOME%/bin/hermes.exe", "args": ["gateway", "--home=%OA_TEST_HOME%"],
                        "cwd": "%OA_TEST_HOME%"}
    tools_hub.start_agent("hermes", cfg, force=True)
    assert FakeProc.launches[-1].cmd == ["C:/hearthside-test-home/bin/hermes.exe", "gateway", "--home=C:/hearthside-test-home"]
    assert FakeProc.launches[-1].kwargs["cwd"] == "C:/hearthside-test-home"
    assert tools_routes._status_payload()["servers"]["hermes"]["autostart"]["command"] == "%OA_TEST_HOME%/bin/hermes.exe"
    cfg["autostart"] = {"command": "Hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "Hermes/home"}
    tools_hub.start_agent("hermes", cfg, force=True)
    root = paths.ROOT
    assert FakeProc.launches[-1].cmd == [str(root / "Hermes/bin/hermes.exe"), "gateway"]
    assert FakeProc.launches[-1].kwargs["cwd"] == str(root / "Hermes/home")
    cfg["autostart"] = "hermes gateway"
    tools_hub.start_agent("hermes", cfg, force=True)
    assert FakeProc.launches[-1].cmd == ["hermes", "gateway"] and FakeProc.launches[-1].kwargs["cwd"] is None


def test_no_autostart_means_plain_unreachable(wired):
    wired["hub"].replies[("hermes", "health")] = {"ok": False, "reason": "unreachable", "detail": "Hermes: nothing answers"}
    assert tools_hub.probe_health("hermes", HERMES_CFG, force=True)["reason"] == "unreachable"
    assert tools_routes._status_payload()["servers"]["hermes"]["autostart"] is None


def test_clerk_waits_for_a_just_launched_agent_then_sends_the_ask(launchable, monkeypatch):
    monkeypatch.setattr(tools_clerk.time, "sleep", lambda s: None)
    answers = iter([{"ok": False, "reason": "unreachable", "detail": "down"},
                    {"ok": False, "reason": "unreachable", "detail": "down"},
                    {"ok": True, "reason": "ok", "detail": "online", "version": "1"}])
    launchable["hub"].replies[("hermes", "health")] = lambda arguments: next(answers)
    launchable["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find the nearest malatang"}, "quote": "find the nearest malatang"}],
        "answers": []})
    outcome = tools_clerk.run_clerk("t1", "can you help me find the nearest malatang", "Okay, having Hermes find it.", "", "en")
    assert outcome["calls"] == 1 and outcome["unreachable"] == 0
    assert len(FakeProc.launches) == 1
    assert [c for c in launchable["hub"].calls if c[1] == "ask"] == [("hermes", "ask", {"task": "Find the nearest malatang"})]
    assert "hermes:j1" in tools_config._JOBS


def test_clerk_tells_him_to_retry_when_the_agent_is_still_starting(launchable, monkeypatch):
    monkeypatch.setattr(tools_clerk.time, "sleep", lambda s: None)
    monkeypatch.setattr(tools_clerk, "_ASK_START_WAIT", 0.0)
    launchable["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find the nearest malatang"}, "quote": "find the nearest malatang"}],
        "answers": []})
    outcome = tools_clerk.run_clerk("t1", "can you help me find the nearest malatang", "Okay, having Hermes find it.", "", "en")
    assert outcome["unreachable"] == 1 and len(FakeProc.launches) == 1
    assert "in half a minute" in launchable["relays"][0][1]


# durable delivery

def test_a_relay_turn_the_user_talked_over_is_queued_again(wired):
    history = {}                                             # turn_id -> turn dict, as the brain's history
    wired["g"].find_turn = lambda tid: history.get(tid)
    wired["g"].history_lock = __import__("threading").RLock()
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "Haidilao Hot Pot Downtown, 4.8 stars, open till midnight"}
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 1 and len(tools_config._DELIVERIES) == 1
    tools_config._DELIVERIES[0]["turn_id"]
    # the gateway dropped the proactive turn and the brain pruned it (not in history any more)
    tools_jobs._check_deliveries()
    assert tools_config._DELIVERIES == [] and len(tools_config._RELAY_QUEUE) == 1
    tools_jobs._drain_relays()                                  # a quiet moment: spoken again
    assert len(wired["relays"]) == 2 and "Haidilao" in wired["relays"][1][2]
    assert tools_config._DELIVERIES[0]["attempts"] == 1
    # this time the gateway protected it (started speaking): delivered, nothing more to do
    history[tools_config._DELIVERIES[0]["turn_id"]] = {"turn_id": tools_config._DELIVERIES[0]["turn_id"], "protected": True}
    tools_jobs._check_deliveries()
    assert tools_config._DELIVERIES == [] and len(tools_config._RELAY_QUEUE) == 0


def test_handover_waits_while_the_turn_is_still_unspoken_and_gives_up_eventually(wired):
    history = {"tid-1": {"turn_id": "tid-1", "protected": False}}
    wired["g"].find_turn = lambda tid: history.get(tid)
    tools_jobs._relay("(note)", "", "en")
    assert len(tools_config._DELIVERIES) == 1
    tools_jobs._check_deliveries()                              # still in history, not yet spoken: keep waiting
    assert len(tools_config._DELIVERIES) == 1 and len(tools_config._RELAY_QUEUE) == 0
    tools_config._DELIVERIES[0]["attempts"] = tools_jobs._DELIVERY_MAX_ATTEMPTS - 1
    history.clear()                                          # pruned again, budget spent
    tools_jobs._check_deliveries()
    assert tools_config._DELIVERIES == [] and len(tools_config._RELAY_QUEUE) == 0


def test_without_history_access_handover_tracking_is_inert(wired):
    tools_jobs._relay("(note)", "", None)
    tools_jobs._check_deliveries()
    assert len(tools_config._DELIVERIES) == 1                     # nothing known, nothing re-queued


# honesty guard

def test_clerk_flags_a_result_she_invented_and_makes_her_take_it_back(wired):
    _job(task="Find the nearest hot pot")                    # running, no result yet
    wired["state"]["reply"] = json.dumps({
        "calls": [], "answers": [],
        "fabricated": {"agent": "hermes", "quote": "Hermes found it. Sichuan Hot Pot Garden on 4th Street, 4.2 stars"},
        "note": "no result exists yet"})
    outcome = tools_clerk.run_clerk("t5", "have you found a hot pot yet or no",
                                "Okay, let me check what Hermes found. Hermes found it. Sichuan Hot Pot Garden on 4th Street, 4.2 stars, open till 10.",
                                "", "en")
    assert outcome["fabricated"] == 1 and outcome["calls"] == 0
    assert len(wired["relays"]) == 1
    note = wired["relays"][0][1]
    assert "is not true" in note and "Sichuan Hot Pot Garden" in note and "it is still working" in note
    assert tools_config._JOBS["hermes:j1"]["fabricated"] is True
    assert any(e["outcome"] == "fabrication" for e in tools_config._LOG)
    # the real result later tells her to correct herself
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "Haidilao Hot Pot Downtown, 4.8 stars"}
    tools_jobs._poll_once()
    assert len(wired["relays"]) == 2 and "were all made up by you" in wired["relays"][1][1] and "Haidilao" in wired["relays"][1][2]


def test_fabrication_flag_needs_her_actual_words(wired):
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [], "fabricated": {"agent": "hermes", "quote": "Hermes found Golden Dragon"}})
    outcome = tools_clerk.run_clerk("t6", "anything yet?", "Still looking, give it a sec.", "", "en")
    assert outcome["fabricated"] == 0 and wired["relays"] == []


def test_running_jobs_say_no_result_yet_with_elapsed_time(wired):
    _job(task="Find the nearest hot pot", started=__import__("time").time() - 95)
    block = tools_clerk.capability_block()
    assert "not one result has come back" in block and "running for 9" in block and "Find the nearest hot pot" in block
    assert "not one may be reported" in block


def test_clerk_ignores_answers_aimed_at_a_job_that_is_still_working(wired):
    _job()                                                   # running, nothing pending
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [{"job": "j1", "text": "check again", "quote": "check again"}]})
    outcome = tools_clerk.run_clerk("t7", "can you check again", "Hermes is on it already.", "", "en")
    assert outcome["answers"] == 0 and [c for c in wired["hub"].calls if c[1] == "answer"] == []


# real-time results in her prompt

def _history_backed(wired):
    """A fake brain history: the inject starter registers each relay turn (unprotected) and the brain's
    discard hooks are recorded."""
    history, discarded = {}, []
    wired["g"].find_turn = lambda tid: history.get(tid)
    wired["g"].history_lock = __import__("threading").RLock()
    wired["g"].discard_turn = lambda tid: discarded.append(tid) or history.pop(tid, None)
    wired["g"].cancel_turn = lambda tid, reason: None

    def start(sid, note, context="", **kw):
        wired["relays"].append((sid, note, context))
        tid = f"tid-{len(wired['relays'])}"
        history[tid] = {"turn_id": tid, "protected": False}
        return tid
    wired["g"].start_inject = start
    return history, discarded


def test_a_fresh_result_sits_in_her_prompt_until_she_has_told_him(wired):
    history, discarded = _history_backed(wired)
    _job(task="Find the nearest hot pot")
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "Haidilao Hot Pot Downtown, 4.8 stars, open till midnight"}
    tools_jobs._poll_once()                                     # result arrives: relay turn started (not yet spoken)
    assert len(wired["relays"]) == 1 and len(tools_config._DELIVERIES) == 1
    block = tools_clerk.capability_block()
    assert "News that just arrived" in block and "Haidilao" in block and "has not heard yet" in block
    assert "Things that just finished" not in block
    # a user turn comes first and she tells him herself → the clerk reports it
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [], "fabricated": None, "told": ["j1"], "note": "she told him"})
    outcome = tools_clerk.run_clerk("t8", "found anything yet?", "Yeah — Haidilao downtown, 4.8 stars, open till midnight.", "", "en")
    assert outcome["told"] == 1
    assert tools_config._JOBS["hermes:j1"]["notice"]["delivered"] is True
    assert discarded == ["tid-1"] and tools_config._DELIVERIES == []   # the unspoken relay turn is dropped: no repeat
    block = tools_clerk.capability_block()
    assert "News that just arrived" not in block and "Things that just finished" in block and "Find the nearest hot pot" in block


def test_a_queued_relay_is_dropped_once_she_told_him(wired):
    _history_backed(wired)
    wired["g"].active["turn-x"] = {"cancel": None}   # she is mid-turn: the relay waits in the queue
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "Golden Dragon, 2 blocks away"}
    tools_jobs._poll_once()
    assert wired["relays"] == [] and len(tools_config._RELAY_QUEUE) == 1
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [], "fabricated": None, "told": ["j1"]})
    tools_clerk.run_clerk("t9", "so?", "Golden Dragon, two blocks from you.", "", "en")
    assert len(tools_config._RELAY_QUEUE) == 0
    wired["g"].active.clear()
    tools_jobs._drain_relays()
    assert wired["relays"] == []                             # nothing left to say


def test_a_spoken_relay_turn_marks_the_result_handed_over(wired):
    history, _ = _history_backed(wired)
    _job()
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "done deal"}
    tools_jobs._poll_once()
    history["tid-1"]["protected"] = True                     # the gateway started speaking the relay turn
    tools_jobs._check_deliveries()
    assert tools_config._DELIVERIES == [] and tools_config._JOBS["hermes:j1"]["notice"]["delivered"] is True
    assert "News that just arrived" not in tools_clerk.capability_block()


def test_told_ignores_unknown_or_running_jobs(wired):
    _job()                                                   # still running: nothing to have told
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [], "told": ["j1", "nope"]})
    outcome = tools_clerk.run_clerk("t10", "hi", "Hey.", "", "en")
    assert outcome["told"] == 0 and "notice" not in tools_config._JOBS["hermes:j1"]


# the tool dialogue (Use page)

def test_tool_dialogue_records_her_ask_and_everything_that_comes_back(wired):
    wired["hub"].replies[("hermes", "ask")] = {"job": "j1", "state": "running", "step": "started", "cursor": 1, "pending": None,
                                                "events": [{"i": 1, "ts": 1.0, "kind": "progress", "text": "started",
                                                            "internal": True}]}
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find the nearest hot pot", "context": "he is hungry"},
                   "quote": "find me a hot pot"}], "answers": []})
    tools_clerk.run_clerk("t1", "can you find me a hot pot", "Sure, having Hermes look.", "", "en")
    lines = list(tools_config._DIALOGUE)
    assert lines[0]["who"] == "persona" and lines[0]["kind"] == "ask" and lines[0]["server"] == "hermes"
    assert lines[0]["text"].startswith("Find the nearest hot pot") and "he is hungry" in lines[0]["text"]
    assert lines[0]["quote"] == "find me a hot pot" and lines[0]["job"] == "j1"
    assert lines[1]["who"] == "agent" and lines[1]["kind"] == "progress" and lines[1]["text"] == "started"
    assert lines[1]["internal"] is True                      # the bridge's own step: in the log, never a doll bubble
    # the helper works, asks, and finishes
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 4, "pending": None,
                                                   "result": "Haidilao Downtown, 4.8 stars",
                                                   "events": [{"i": 2, "kind": "progress", "text": "browser: google maps"},
                                                              {"i": 3, "kind": "text", "text": "Found a few places"},
                                                              {"i": 4, "kind": "done", "text": "Haidilao Downtown, 4.8 stars"}]}
    tools_jobs._poll_once()
    kinds = [(e["who"], e["kind"]) for e in tools_config._DIALOGUE]
    assert kinds == [("persona", "ask"), ("agent", "progress"), ("agent", "progress"), ("agent", "text"), ("agent", "result")]
    assert [e.get("internal") for e in tools_config._DIALOGUE] == [None, True, None, None, None]
    assert list(tools_config._DIALOGUE)[-1]["text"] == "Haidilao Downtown, 4.8 stars"
    # a replayed snapshot (the answer tool returns events from 0) adds nothing twice
    tools_jobs._apply_status(tools_config._JOBS["hermes:j1"], wired["hub"].replies[("hermes", "status")], relay_changes=False)
    assert len(tools_config._DIALOGUE) == 5
    payload = tools_routes._status_payload()
    assert payload["dialogue"][-1]["kind"] == "result" and payload["dialogue"][0]["quote"] == "find me a hot pot"


def test_tool_dialogue_shows_the_auto_approval_and_the_tools_page_clicks(wired):
    _job(state="waiting_approval", pending={"kind": "approval", "id": "p1", "text": "pay 58 to Meituan?"}, cursor=3)
    wired["hub"].replies[("hermes", "answer")] = {"outcome": "ok", "job": "j1", "state": "running", "step": "paying",
                                                   "cursor": 4, "events": [], "pending": None}
    tools_jobs._job_control(tools_config._JOBS["hermes:j1"], "answer",
                         {"job": "j1", "text": "", "approval_id": "p1", "approved": True}, "t1", quote="auto")
    tools_jobs._job_control(tools_config._JOBS["hermes:j1"], "stop", {"job": "j1"}, "t1", quote="Use page")
    who_kind = [(e["who"], e["kind"], e["text"]) for e in tools_config._DIALOGUE]
    assert who_kind[0] == ("system", "approve", "pay 58 to Meituan?")
    assert who_kind[1] == ("you", "stop", "stopped")


def test_tool_dialogue_marks_what_was_not_sent_or_retracted(wired):
    wired["hub"].replies[("hermes", "health")] = {"ok": False, "reason": "unreachable", "detail": "Hermes: nothing answers"}
    wired["state"]["reply"] = json.dumps({
        "calls": [{"tool": "hermes__ask", "arguments": {"task": "Find hot pot"}, "quote": "find hot pot"}], "answers": [],
        "fabricated": {"agent": "hermes", "quote": "Hermes found Sichuan Hot Pot Garden"}})
    tools_clerk.run_clerk("t1", "find hot pot please", "Hermes found Sichuan Hot Pot Garden on 4th street.", "", "en")
    kinds = [(e["who"], e["kind"]) for e in tools_config._DIALOGUE]
    assert ("system", "not_sent") in kinds and ("system", "fabricated") in kinds


def test_a_correction_that_could_not_be_spoken_before_the_result_arrived_is_dropped(wired):
    history, discarded = _history_backed(wired)
    _job(task="Find tonight's low")
    wired["state"]["reply"] = json.dumps({"calls": [], "answers": [],
                                          "fabricated": {"agent": "hermes", "quote": "Hermes says tonight's low is 53"}})
    tools_clerk.run_clerk("t1", "what's tonight's low", "Hermes says tonight's low is 53.", "", "en")
    assert len(wired["relays"]) == 1 and len(tools_config._DELIVERIES) == 1   # the correction turn started, not yet spoken
    # the real result lands before the correction could be spoken; the user talked over the correction turn
    wired["hub"].replies[("hermes", "status")] = {"job": "j1", "state": "done", "step": "", "cursor": 5, "events": [],
                                                   "pending": None, "result": "53F tonight"}
    tools_jobs._poll_once()
    history.pop("tid-1", None)                                          # pruned unspoken
    tools_jobs._check_deliveries()
    notes = [r[1] for r in wired["relays"]]
    assert len(notes) == 2 and "finished the job you handed it" in notes[1]   # the result relay only
    assert all("is not true" not in item[0] for item in tools_config._RELAY_QUEUE)   # the stale correction was not queued again


