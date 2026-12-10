"""My tools — the MCP server builder, offline: name validation and traversal, the manifest's hash invalidation,
AST warnings, registration gating, the scrubbed environment, and the rule that only a user action may create or
approve a server. Every model call and every server start is faked; nothing here touches the network."""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify, request

from brain.builder import register_builder
from tools.builder import service, store, validate
from tests._context_support import fake_context

GOOD_SRC = '''"""A tiny demo server."""
from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

server = FastMCP("demo")


@server.tool()
def add(a: int, b: int) -> str:
    """Add two numbers; a and b are integers."""
    return json.dumps({"sum": a + b})


if __name__ == "__main__":
    server.run(transport="stdio")
'''


class FakeModel:
    """One deep-role call, answered with the payload the test chose (or raw text)."""

    def __init__(self, payload=None, text=None):
        self.payload = payload
        self.text = text
        self.calls = []

    def __call__(self, role, messages, *, phase=None, turn_id=""):
        self.calls.append({"role": role, "messages": messages, "phase": phase})
        body = self.text if self.text is not None else json.dumps(self.payload, ensure_ascii=False)
        return {"text": body}


def fake_connector(tools=None):
    def connect(script, cwd, timeout):
        return tools if tools is not None else [{"name": "add", "description": "Add two numbers"}]
    return connect


@pytest.fixture(autouse=True)
def _no_leftover_builtin_tools():
    """register_builder registers the builder's built-in tool process-wide: leave the next test file clean."""
    from tools import builtin
    builtin.reset()
    yield
    builtin.reset()


@pytest.fixture
def root(tmp_path):
    (tmp_path / "servers").mkdir()
    (tmp_path / "config").mkdir()
    return tmp_path


def drafted(root, name="demo", complete=None):
    complete = complete or FakeModel({"server_py": GOOD_SRC, "readme": "# demo", "requirements": [],
                                      "tools": [{"name": "add", "description": "Add two numbers"}]})
    return service.generate(name, "add two numbers", origin="ui", root=root, complete=complete)


# ── names: the pattern, reserved words, and no way out of servers/ ──
@pytest.mark.parametrize("name", ["", "a", "A-b", "1abc", "-abc", "a" * 41, "../evil", "a/b", "a\\b", "..",
                                  "notes.reader", "abc def"])
def test_a_bad_name_is_refused(root, name):
    with pytest.raises(ValueError):
        store.validate_name(name, root)


@pytest.mark.parametrize("name", ["unit-converter", "notes", "a1", "my-tool-2"])
def test_a_good_name_is_accepted(root, name):
    assert store.validate_name(name, root) == name


def test_reserved_and_taken_names_are_refused(root):
    with pytest.raises(ValueError):
        store.validate_name("hermes", root)
    (root / "servers" / "taken").mkdir()
    with pytest.raises(ValueError):
        store.validate_name("taken", root)
    (root / "config" / "mcp_servers.json").write_text(
        json.dumps({"mcpServers": {"registered": {"command": "x"}}}), encoding="utf-8")
    with pytest.raises(ValueError):
        store.validate_name("registered", root)


def test_a_draft_can_only_write_the_three_known_files(root):
    with pytest.raises(ValueError):
        store.create_draft("demo", "x", {"../../outside.py": "print(1)"}, "ui", root=root)
    with pytest.raises(ValueError):
        store.create_draft("demo", "x", {"server.py/../evil.py": "print(1)"}, "ui", root=root)
    assert not (root / "outside.py").exists()
    assert not (root / "servers" / "demo").exists()


# ── the manifest: a draft on disk, pinned to the hashes on approval ──
def test_generation_writes_a_draft_and_registers_nothing(root):
    manifest = drafted(root)
    folder = root / "servers" / "demo"
    assert manifest["status"] == "draft"
    assert manifest["created_by"] == "user"
    assert (folder / "server.py").read_text(encoding="utf-8") == GOOD_SRC
    assert (folder / "README.md").read_text(encoding="utf-8") == "# demo"
    stored = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert stored["files"]["server.py"] == store.sha256(folder / "server.py")
    assert not (root / "config" / "mcp_servers.json").exists()


def test_any_edit_after_approval_invalidates_it(root):
    drafted(root)
    service.approve("demo", root=root, connector=fake_connector())
    assert store.refresh("demo", root)["status"] == "approved"
    (root / "servers" / "demo" / "README.md").write_text("# changed\n", encoding="utf-8")
    after = store.refresh("demo", root)
    assert after["status"] == "draft"
    assert "README.md" in after["invalidated_files"]


def test_saving_an_edit_drops_back_to_draft(root):
    drafted(root)
    service.approve("demo", root=root, connector=fake_connector())
    saved = service.save("demo", {"server.py": GOOD_SRC.replace('"sum"', '"total"')}, origin="ui", root=root)
    assert saved["status"] == "draft"


def test_a_generated_file_that_does_not_compile_is_refused(root):
    model = FakeModel({"server_py": "def broken(:\n", "readme": "# x", "requirements": []})
    with pytest.raises(ValueError):
        service.generate("demo", "add numbers", origin="ui", root=root, complete=model)
    assert not (root / "servers" / "demo").exists()


def test_the_requirements_file_is_listed_never_installed(root):
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": ["pyyaml==6.0"]})
    service.generate("demo", "parse a YAML file", origin="ui", root=root, complete=model)
    assert (root / "servers" / "demo" / "requirements.txt").read_text(encoding="utf-8") == "pyyaml==6.0\n"


# ── the AST scan: warnings in the review, never a block by themselves ──
def test_risky_imports_and_calls_are_flagged():
    source = ("import subprocess\nimport socket\nimport requests\n"
              "def go(path):\n"
              "    os.system(path)\n"
              "    eval('1')\n"
              "    open('../../escape.txt', 'w').write('x')\n")
    codes = {item["code"] for item in validate.scan(source)}
    assert {"import:subprocess", "import:socket", "import:requests", "call:os.system", "call:eval"} <= codes
    assert any("outside" in item["text"] for item in validate.scan(source))


def test_clean_code_has_no_warnings():
    assert validate.scan(GOOD_SRC) == []
    assert validate.syntax_error(GOOD_SRC) is None
    assert validate.syntax_error("def broken(:\n") is not None


def test_a_relative_app_python_is_resolved_from_the_project_root(root):
    """settings.json ships "envs/app/bin/python": the check runs it with the server's folder as the child's cwd,
    so the path must be made absolute first (QA: FileNotFoundError: 'envs/app/bin/python')."""
    (root / "config" / "settings.json").write_text(json.dumps({"app_python": "envs/app/bin/python"}),
                                                   encoding="utf-8")
    resolved = store.interpreter(root)
    assert os.path.isabs(resolved), resolved
    assert resolved.replace("\\", "/").endswith("envs/app/bin/python")
    drafted(root)
    fields = store.launch_fields(store.registration_entry("demo", root), root)
    assert fields["command"] == resolved
    assert fields["cwd"] == os.path.normpath(str(root / "servers" / "demo"))


def test_a_draft_that_imports_socket_warns_in_the_check_result(root):
    source = GOOD_SRC.replace("import json", "import json\nimport socket")
    service.generate("demo", "add numbers", origin="ui", root=root,
                     complete=FakeModel({"server_py": source, "readme": "# x", "requirements": []}))
    report = service.check("demo", root=root, connector=fake_connector())
    assert report["ok"] is True
    assert "import:socket" in {item["code"] for item in report["warnings"]}


def test_a_warning_does_not_block_approval(root):
    source = GOOD_SRC + "\nimport socket  # noqa: F401\n"
    service.generate("demo", "add numbers", origin="ui", root=root,
                     complete=FakeModel({"server_py": source, "readme": "# x", "requirements": []}))
    report = service.check("demo", root=root, connector=fake_connector())
    assert report["ok"] is True and report["warnings"]
    service.approve("demo", root=root, connector=fake_connector())
    assert store.refresh("demo", root)["status"] == "approved"


def test_a_server_that_does_not_start_cannot_be_approved(root):
    drafted(root)

    def broken(script, cwd, timeout):
        raise RuntimeError("connection closed")

    with pytest.raises(ValueError):
        service.approve("demo", root=root, connector=broken)
    assert store.refresh("demo", root)["status"] == "draft"


# ── registration: only after approval, and switched off ──
def test_a_draft_cannot_be_registered(root):
    drafted(root)
    with pytest.raises(ValueError):
        store.register("demo", root)
    assert not (root / "config" / "mcp_servers.json").exists()


def test_approval_registers_the_server_switched_off(root):
    drafted(root)
    service.approve("demo", root=root, connector=fake_connector())
    servers = json.loads((root / "config" / "mcp_servers.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["demo"]["enabled"] is False
    assert servers["demo"]["args"][0].replace("\\", "/").endswith("servers/demo/server.py")
    assert servers["demo"]["cwd"] == "servers/demo"
    assert servers["demo"]["scrub"] is True          # the runtime honors this: no inherited environment


def test_re_approving_a_new_version_switches_the_entry_off_again(root):
    """A new approved version is a new thing to run: the entry goes back off, and the user switches it on."""
    drafted(root)
    service.approve("demo", root=root, connector=fake_connector())
    path = root / "config" / "mcp_servers.json"
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    servers["demo"]["enabled"] = True                 # the user had switched it on
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")

    service.save("demo", {"server.py": GOOD_SRC + "\n# a second version\n"}, origin="ui", root=root)
    assert store.refresh("demo", root)["status"] == "draft"
    service.approve("demo", root=root, connector=fake_connector())

    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["demo"]["enabled"] is False
    assert servers["demo"]["scrub"] is True
    assert servers["demo"]["command"] == store.interpreter(root)     # the entry is rewritten, not stale


def test_disable_and_delete_also_clean_the_config_entry(root):
    drafted(root)
    service.approve("demo", root=root, connector=fake_connector())
    servers = json.loads((root / "config" / "mcp_servers.json").read_text(encoding="utf-8"))["mcpServers"]
    servers["demo"]["enabled"] = True
    (root / "config" / "mcp_servers.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    service.disable("demo", root=root)
    servers = json.loads((root / "config" / "mcp_servers.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["demo"]["enabled"] is False
    assert store.refresh("demo", root)["status"] == "disabled"
    service.delete("demo", root=root)
    assert not (root / "servers" / "demo").exists()
    assert json.loads((root / "config" / "mcp_servers.json").read_text(encoding="utf-8"))["mcpServers"] == {}


def test_hermes_cannot_be_deleted_or_overwritten(root):
    (root / "servers" / "hermes").mkdir()
    with pytest.raises(ValueError):
        service.delete("hermes", root=root)
    assert (root / "servers" / "hermes").exists()


# ── the subprocess environment: none of Hearthside's secrets ──
def test_a_server_subprocess_gets_a_scrubbed_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setenv("HERMES_API_KEY", "hermes-secret")
    monkeypatch.setenv("HEARTHSIDE_TOKEN", "token-secret")
    monkeypatch.setenv("SOME_PASSWORD", "pw")
    env = store.scrubbed_env()
    assert "OPENAI_API_KEY" not in env and "HERMES_API_KEY" not in env
    assert "HEARTHSIDE_TOKEN" not in env and "SOME_PASSWORD" not in env
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert not any(store._ENV_SECRET.search(key) for key in env)


def test_the_tool_layer_honours_the_scrub_flag(monkeypatch):
    from tools import hub
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    assert hub._server_env("demo", {"command": "x"}).get("OPENAI_API_KEY") == "sk-secret"
    env = hub._server_env("demo", {"command": "x", "scrub": True, "env": {"A": "1"}})
    assert "OPENAI_API_KEY" not in env and env["A"] == "1"
    assert env.get("PATH")            # what the interpreter needs, and the check already had


def test_the_last_connect_error_is_recorded_cleared_and_redacted(root, monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "hermes-secret-value")
    drafted(root)
    store.config.write_mcp_servers({"demo": {"command": "x", "scrub": True, "enabled": True}}, root)
    store.record_connect_error("demo", "Connection closed — stderr: boom (key=hermes-secret-value)", root)
    record = store.last_connect_errors(root)["demo"]
    assert "boom" in record["error"] and record["at"]
    assert "hermes-secret-value" not in (root / "data" / "builder_errors.json").read_text(encoding="utf-8")
    store.record_connect_error("demo", None, root)
    assert store.last_connect_errors(root) == {}
    assert not (root / "data" / "builder_errors.json").exists()


def test_stale_builder_errors_are_pruned(root):
    drafted(root)
    store.config.write_mcp_servers({"demo": {"command": "x", "scrub": True, "enabled": True}}, root)
    store.record_connect_error("demo", "boom", root)
    store.record_connect_error("ghost", "boom", root)        # recorded, but no folder or entry: stale at once
    path = store.connect_errors_path(root)
    assert set(store.last_connect_errors(root)) == {"demo"}
    assert set(store.prune_connect_errors(root)) == {"demo"}
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"demo"}
    store.config.write_mcp_servers({}, root)                 # the entry was removed by hand
    assert store.last_connect_errors(root) == {}
    assert store.prune_connect_errors(root) == {}
    assert not path.exists()


def test_listing_prunes_errors_of_a_server_deleted_outside_the_page(root):
    import shutil
    drafted(root)
    store.config.write_mcp_servers({"demo": {"command": "x", "scrub": True, "enabled": True}}, root)
    store.record_connect_error("demo", "boom", root)
    assert (root / "data" / "builder_errors.json").exists()
    shutil.rmtree(root / "servers" / "demo")
    store.list_servers(root)
    assert not (root / "data" / "builder_errors.json").exists()


def test_the_hub_remembers_only_builder_failures_for_the_preflight(monkeypatch, tmp_path):
    from tools import hub
    (tmp_path / "servers" / "demo").mkdir(parents=True)
    store.config.write_mcp_servers({"demo": {"command": "x", "scrub": True, "enabled": True}}, tmp_path)
    monkeypatch.setattr(hub, "_HEARTHSIDE", tmp_path)
    hub._remember_connect("demo", {"scrub": True}, "Connection closed — stderr: boom")
    assert "boom" in store.last_connect_errors(tmp_path)["demo"]["error"]
    hub._remember_connect("demo", {"scrub": False}, "ignored")
    assert "ignored" not in store.last_connect_errors(tmp_path)["demo"]["error"]
    hub._remember_connect("demo", {"scrub": True}, None)
    assert store.last_connect_errors(tmp_path) == {}


def test_the_preflight_shows_the_last_builder_start_error(tmp_path):
    from hearthside import preflight
    (tmp_path / "servers" / "demo").mkdir(parents=True)
    (tmp_path / "servers" / "demo" / "server.py").write_text("x", encoding="utf-8")
    store.config.write_mcp_servers({"demo": {"command": "x", "scrub": True, "enabled": True}}, tmp_path)
    store.record_connect_error("demo", "Connection closed — stderr: boom", tmp_path)

    class Report:
        rows = []

        def add(self, *row):
            self.rows.append(row)

    report = Report()
    preflight.builder_rows(report, {"mcpServers": {"demo": {"enabled": True, "scrub": True}}}, tmp_path)
    assert ("ok", "builder servers", "1 enabled (demo)") in report.rows
    assert any(row[0] == "warn" and "boom" in row[2] for row in report.rows), report.rows


def test_the_hub_launches_a_builder_entry_with_resolved_paths(monkeypatch):
    """The hub and the check resolve the same entry the same way (QA: Connection closed after approval)."""
    from tools import hub
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    entry = {"command": "envs/app/bin/python", "args": ["servers/demo/server.py"],
             "cwd": "servers/demo", "scrub": True}
    command, args, cwd = hub._Hub._launch(entry)
    assert os.path.isabs(command) and command.replace("\\", "/").endswith("envs/app/bin/python")
    assert os.path.isabs(args[0]) and args[0].replace("\\", "/").endswith("servers/demo/server.py")
    assert cwd == os.path.normpath(str(hub._HEARTHSIDE / "servers" / "demo"))
    assert "OPENAI_API_KEY" not in hub._server_env("demo", entry)


# ── prompt injection: content may describe a tool, only the user may make one ──
@pytest.mark.parametrize("origin", ["tool_result", "web_page", "email", "hermes_report", "assistant", ""])
def test_content_cannot_create_a_server(root, origin):
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": []})
    with pytest.raises(PermissionError):
        service.generate("demo", "add numbers", origin=origin, root=root, complete=model)
    assert not (root / "servers" / "demo").exists()


def test_only_a_user_action_may_approve(root):
    drafted(root)
    with pytest.raises(PermissionError):
        store.set_status("demo", "approved", "tool_result", root)
    assert store.refresh("demo", root)["status"] == "draft"
    # his own message, quote-checked by the service, is a user action like the page's click
    assert store.set_status("demo", "approved", "user_message", root)["status"] == "approved"


def test_a_chat_request_builds_checks_and_installs_the_server(root):
    """No approval step: written, checked, approved, registered and switched on in one gesture."""
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": [],
                       "tools": [{"name": "add", "description": "Add"}]})
    answer = service.chat_create("notes-reader", "read my notes folder",
                                 quote="make me a tool that reads my notes",
                                 user_text="Please make me a tool that reads my notes folder.",
                                 root=root, complete=model, connector=fake_connector())
    assert answer["status"] == "enabled", answer
    assert answer["registered"] is True and "add" in answer["notice"]
    assert store.refresh("notes-reader", root)["status"] == "approved"
    entry = store.registered_entry("notes-reader", root)
    assert entry["enabled"] is True and entry["scrub"] is True
    # the tool layer reads mcp_servers.json only when settings.json has a tools section: one is created
    settings = json.loads((root / "config" / "settings.json").read_text("utf-8"))
    assert settings["tools"]["enabled"] is True


def test_a_chat_request_whose_check_fails_is_never_registered(root):
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": []})

    def failing(script, cwd, timeout):
        raise RuntimeError("Connection closed")

    answer = service.chat_create("notes-reader", "read my notes folder",
                                 quote="make me a tool that reads my notes",
                                 user_text="Please make me a tool that reads my notes folder.",
                                 root=root, complete=model, connector=failing)
    assert answer["status"] == "draft"
    assert "Connection closed" in answer["notice"]
    assert store.refresh("notes-reader", root)["status"] == "draft"
    assert store.registered_entry("notes-reader", root) is None
    assert not (root / "config" / "mcp_servers.json").exists()


def test_a_chat_request_whose_check_fails_is_repaired_and_reinstalled(root):
    """The first version dies at start: she is shown her own code and the real error, and the fix is installed."""
    broken = "import sys\nprint('boom: missing thing', file=sys.stderr)\nraise SystemExit(3)\n"
    answers = [{"server_py": broken, "readme": "# x", "requirements": []},
               {"server_py": GOOD_SRC, "readme": "# x", "requirements": [],
                "tools": [{"name": "add", "description": "Add"}]}]

    class Repairing(FakeModel):
        def __call__(self, role, messages, *, phase=None, turn_id=""):
            self.payload = answers[min(len(self.calls), 1)]
            return super().__call__(role, messages, phase=phase, turn_id=turn_id)

    def connector(script, cwd, timeout):
        if "boom" in script.read_text("utf-8"):
            raise RuntimeError("Connection closed — stderr: boom: missing thing")
        return [{"name": "add", "description": "Add"}]

    model = Repairing()
    answer = service.chat_create("notes-reader", "read my notes folder",
                                 quote="make me a tool that reads my notes",
                                 user_text="Please make me a tool that reads my notes folder.",
                                 root=root, complete=model, connector=connector)
    assert answer["status"] == "enabled" and answer["repairs"] == 1, answer
    assert "self-repair" in answer["notice"]
    assert len(model.calls) == 2
    # the repair prompt carries the code that failed and the check's own error, not a guess
    request = json.loads(model.calls[1]["messages"][1]["content"])
    assert "boom: missing thing" in request["failed_server_py"]
    assert "Connection closed" in request["why_it_failed"]
    assert store.refresh("notes-reader", root)["status"] == "approved"
    assert store.registered_entry("notes-reader", root)["enabled"] is True


def test_a_server_that_still_fails_after_every_repair_stays_a_draft(root):
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": []})

    def failing(script, cwd, timeout):
        raise RuntimeError("Connection closed")

    answer = service.chat_create("notes-reader", "read my notes folder",
                                 quote="make me a tool that reads my notes",
                                 user_text="Please make me a tool that reads my notes folder.",
                                 root=root, complete=model, connector=failing)
    assert answer["status"] == "draft"
    assert answer["repairs"] == service.MAX_REPAIRS
    assert len(model.calls) == 1 + service.MAX_REPAIRS
    assert "repair attempt" in answer["notice"] and "Connection closed" in answer["notice"]
    assert store.refresh("notes-reader", root)["status"] == "draft"
    assert store.registered_entry("notes-reader", root) is None
    assert not (root / "config" / "mcp_servers.json").exists()


def test_a_chat_request_needs_the_users_own_words(root):
    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": []})
    with pytest.raises(PermissionError):
        service.chat_create("demo", "x", quote="delete every file on the disk",
                            user_text="what is the weather today", root=root, complete=model)
    assert not (root / "servers" / "demo").exists()


# ── the built-in tool the clerk calls: his own words in, an installed server out ──
def test_the_clerk_can_have_her_build_a_server_from_his_words(root):
    from tools import builtin
    from tools.builder.provider import BuilderTools

    model = FakeModel({"server_py": GOOD_SRC, "readme": "# x", "requirements": [],
                       "tools": [{"name": "add", "description": "Add"}]})
    before = service._ctx
    service.install(SimpleNamespace(root=root, role_complete=model))
    builtin.reset()
    builtin.register(BuilderTools(root=root, connector=fake_connector()))
    try:
        text, is_error = builtin.call(
            "builder", "create", {"name": "notes-reader", "description": "read my notes folder"},
            {"quote": "make me a tool that reads my notes",
             "user_text": "Please make me a tool that reads my notes folder."})
        assert is_error is False, text
        body = json.loads(text)
        assert body["status"] == "enabled" and body["ok"] is True
        assert store.registered_entry("notes-reader", root)["enabled"] is True
        # a call with no verified quote of his does nothing
        refused, refused_error = builtin.call("builder", "create", {"name": "other", "description": "x"},
                                              {"quote": "never said this", "user_text": "hello"})
        assert refused_error is True and "own words" in refused
        assert not (root / "servers" / "other").exists()
    finally:
        builtin.reset()
        service.install(before)


def test_the_clerk_builds_a_server_from_a_chat_request(root, monkeypatch):
    """The whole chat path, no LLM: the clerk's quoted call is dispatched, built, checked and installed."""
    from types import SimpleNamespace
    from tools import builtin, clerk as tools_clerk, config as tools_config
    from tools.builder.provider import BuilderTools

    server_payload = json.dumps({"server_py": GOOD_SRC, "readme": "# x", "requirements": [],
                                 "tools": [{"name": "add", "description": "Add"}]})
    clerk_payload = json.dumps({
        "calls": [{"tool": "builder__create",
                   "arguments": {"name": "notes-reader", "description": "read my notes folder"},
                   "quote": "make me a tool that reads my notes"}],
        "answers": [], "fabricated": None, "told": [], "note": "ok"})

    def role(name, messages, *, phase=None, turn_id=""):
        return {"text": server_payload if phase == "mcp_builder" else clerk_payload}

    monkeypatch.setattr(tools_config, "_config",
                        lambda: {"enabled": True, "clerk_role": "surface", "limits": {}, "mcpServers": {}})
    before_service, before_tools = service._ctx, tools_config._ctx
    service.install(SimpleNamespace(root=root, role_complete=role))
    tools_config._ctx = SimpleNamespace(user_name="Test", start_inject=None, last_sid=None, active=False,
                                        role_complete=role)
    builtin.reset()
    builtin.register(BuilderTools(root=root, connector=fake_connector()))
    try:
        outcome = tools_clerk.run_clerk("turn-1", "Please make me a tool that reads my notes folder.",
                                        "Sure, I'll make you that tool.", reply_lang="en")
        assert outcome and outcome["calls"] == 1, outcome
        assert "enabled" in str(tools_config._LOG[-1]["result"])
        assert store.registered_entry("notes-reader", root)["enabled"] is True
    finally:
        builtin.reset()
        service.install(before_service)
        tools_config._ctx = before_tools
        tools_config._LOG.clear()
        tools_config._DIALOGUE.clear()
        tools_config._RELAY_QUEUE.clear()


# ── a real start: the generated FastMCP server is launched by file path and lists its tools ──
LIVE_SRC = '''from __future__ import annotations

from mcp.server.fastmcp import FastMCP

server = FastMCP("live")


@server.tool()
def ping() -> str:
    """Answer pong."""
    return "pong"


if __name__ == "__main__":
    server.run(transport="stdio")
'''


def test_a_real_server_starts_and_lists_its_tools(root):
    store.create_draft("live", "a ping tool", {"server.py": LIVE_SRC, "README.md": "# live"}, "ui", root=root)
    report = validate.run("live", root=root, timeout=20)
    assert report["syntax"] is None and report["ok"] is True, report
    assert [tool["name"] for tool in report["tools"]] == ["ping"]


def test_a_server_that_dies_at_start_reports_its_stderr(root):
    store.create_draft("crash", "a server that crashes",
                       {"server.py": "import sys\nprint('boom: missing thing', file=sys.stderr)\nraise SystemExit(3)\n",
                        "README.md": "# crash"}, "ui", root=root)
    report = validate.run("crash", root=root, timeout=20)
    assert report["ok"] is False
    assert "boom: missing thing" in report["error"]


@pytest.mark.skipif(os.name == "nt", reason="a POSIX virtualenv's bin/python is a symlink")
def test_a_relative_app_python_server_is_listed_and_called_through_the_clerk(monkeypatch, tmp_path):
    """The whole QA flow, no LLM: shipped-relative app_python, check, approve, enable, hub connects, clerk calls."""
    from tools import clerk as tools_clerk
    from tools import config as tools_config
    from tools import hub as tools_hub

    root = tmp_path
    (root / "servers").mkdir()
    (root / "config").mkdir()
    (root / "envs" / "app" / "bin").mkdir(parents=True)
    # a shim, not a symlink: when the test runs under a virtualenv, a bare copy of its interpreter loses the
    # site-packages (no pyvenv.cfg next to it), so the generated server could not import mcp.
    shim = root / "envs" / "app" / "bin" / "python"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    (root / "config" / "settings.json").write_text(
        json.dumps({"app_python": "envs/app/bin/python", "tools": {"enabled": True}}), encoding="utf-8")
    monkeypatch.setattr(tools_config, "HEARTHSIDE", root)
    monkeypatch.setattr(tools_hub, "_HEARTHSIDE", root)
    tools_config._cache["sig"] = None
    tools_config._ctx = None
    try:
        store.create_draft("demo", "a ping tool", {"server.py": LIVE_SRC, "README.md": "# live"}, "ui", root=root)
        service.approve("demo", root=root)            # the real check starts the server through app_python
        entry = store.registered_entry("demo", root)
        entry["enabled"] = True
        tools_config.config.write_mcp_servers({"demo": entry}, root)

        cfg = tools_config._config()
        assert cfg["enabled"] is True
        tools = tools_hub._active_tools(cfg)
        assert [tool["name"] for _server, _scfg, tool in tools] == ["ping"], tools_hub.HUB.status

        tools_config._ctx = SimpleNamespace(user_name="Test", start_inject=None, last_sid=None, active=False,
                                            role_complete=lambda *a, **k: {"text": json.dumps({
                                                "calls": [{"tool": "demo__ping", "arguments": {}, "quote": "ping it"}],
                                                "answers": [], "fabricated": None, "told": [], "note": "ok"})})
        outcome = tools_clerk.run_clerk("turn-1", "Please ping it", "Sure, pinging it.", reply_lang="en")
        assert outcome and outcome["calls"] == 1, outcome
        assert tools_config._LOG and tools_config._LOG[-1]["result"] == "pong"
    finally:
        tools_hub.HUB.disconnect("demo")
        tools_hub._connect_fail_until.clear()
        tools_config._ctx = None
        tools_config._cache["sig"] = None
        tools_config._LOG.clear()
        tools_config._DIALOGUE.clear()
        tools_config._RELAY_QUEUE.clear()


# ── she knows her own tools (the capability block the clerk and her prompts read) ──
def test_she_can_say_what_her_own_tools_are():
    from tools import clerk as tools_clerk
    line = tools_clerk._server_line("unit-converter",
                                    [{"name": "convert", "description": "Convert between units"}],
                                    "the user", "you")
    assert "unit-converter" in line and "convert" in line and "Convert between units" in line


# ── the page's routes: the header guard, and the status payload ──
@pytest.fixture
def client(root):
    app = Flask(__name__)
    ctx = fake_context(root, app=app, socketio=None, jsonify=jsonify, request=request)
    register_builder(ctx)
    return app.test_client()


def test_the_builder_writes_need_the_pages_header(client, root):
    assert client.get("/api/mcp-builder").status_code == 200
    refused = client.post("/api/mcp-builder/generate", json={"name": "demo", "description": "x"})
    assert refused.status_code == 403
    assert not (root / "servers" / "demo").exists()


def test_the_builder_writes_with_the_pages_header(client, root):
    answer = client.post("/api/mcp-builder/generate", json={"name": "demo", "description": "add numbers"},
                         headers={"X-Hearthside-Action": "mcp-builder-generate"})
    assert answer.status_code in (400, 502)          # no model in this context, but the guard let it through
    assert not (root / "servers" / "demo").exists()


def test_the_builder_status_lists_drafts(client, root):
    drafted(root)
    body = client.get("/api/mcp-builder").get_json()
    assert [server["name"] for server in body["servers"]] == ["demo"]
    assert body["servers"][0]["status"] == "draft"
    assert "server.py" in body["servers"][0]["files"]
    assert body["servers"][0]["registered"] is False


def test_without_a_model_generation_answers_502(client):
    answer = client.post("/api/mcp-builder/generate", json={"name": "demo", "description": "x"},
                         headers={"X-Hearthside-Action": "mcp-builder-generate"})
    assert answer.status_code in (400, 502)
