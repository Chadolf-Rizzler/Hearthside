"""hearthside/__main__.py pre-flight on a fresh checkout: it must never crash, and it must name what is missing and how to get it,
her voice and her Live2D model above all. Offline: nothing is started and no port of a running stack is touched."""
import contextlib
from tests._launch import settings_path
import http.server
import json
import shutil
import socket
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

from hearthside import console as probes
from hearthside import processes
from hearthside import config
from hearthside import preflight as hearthside_preflight
from hearthside import service as hearthside_service

ROOT = Path(__file__).resolve().parents[1]



def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def example_cfg(tmp_path):
    cfg = json.loads((ROOT / "config" / "settings.example.json").read_text("utf-8"))
    cfg["app_python"] = str(tmp_path / "envs" / "missing" / "python.exe")
    return cfg


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """hearthside/__main__.py looking at an empty checkout: no environments, no voice, no models."""
    monkeypatch.setattr(config, "TTS_ENGINE", tmp_path / "vendor" / "tts-engine")
    monkeypatch.setattr(config, "TTS_PYTHON", tmp_path / "envs" / "tts" / "bin" / "python")
    monkeypatch.setattr(config, "TTS_FISH", tmp_path / "vendor" / "tts-engine" / "fish-speech")
    monkeypatch.setattr(config, "TTS_FISH_MODULE",
                        tmp_path / "vendor" / "tts-engine" / "fish-speech" / "tools" / "inference_engine" / "__init__.py")
    monkeypatch.setattr(config, "AVATAR_MODELS", tmp_path / "avatar" / "models")
    monkeypatch.setattr(config, "TTS_VOICES", tmp_path / "data" / "voices")
    monkeypatch.setattr(config, "INSTANCE", tmp_path / "logs" / "instance.json")
    monkeypatch.setattr(processes, "listeners", lambda: {})
    monkeypatch.setattr(probes, "bind_state", lambda port, host="127.0.0.1": "")   # never this machine's own ports
    monkeypatch.delenv("HERMES_HOME", raising=False)                    # never this machine's own Hermes home
    monkeypatch.delenv("API_SERVER_KEY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    return tmp_path


@contextlib.contextmanager
def serve(port, routes):
    """A stand-in on 127.0.0.1:port answering GET <path> with routes[path] (a dict as JSON, a str as text)."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = routes.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            data = (json.dumps(body) if isinstance(body, dict) else body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def checks(report):
    return {c["name"]: (c["level"], c["detail"]) for c in report.checks}


def services_for(cfg):
    """settings.json and the start plan: no "services" block, her voice server comes from config.TTS_PYTHON."""
    return cfg, hearthside_preflight.start_plan(cfg, None)


def test_nothing_installed_is_named_with_its_fix_and_never_crashes(fresh):
    cfg, (services, agents) = services_for(example_cfg(fresh))
    emb = cfg["embedder"]
    report = hearthside_preflight.preflight(cfg, emb, None, None, services, agents, [], deep=True)
    got = checks(report)
    assert got["app python"][0] == "err" and config.SETUP in got["app python"][1]
    assert got["TTS (voice)"] == ("err", f"her voice server is not installed — run {config.SETUP}")
    assert got["her voice"][0] == "err" and "no voice pack in" in got["her voice"][1]
    assert got["Live2D model"][0] == "err" and "scripts.install" in got["Live2D model"][1]
    assert "embedder check" not in got                     # its python row already says it


def install_voice(engine, clips=2, missing_clip=False):
    voice = config.TTS_VOICES / "MekaHime_Amika"
    (voice / "references").mkdir(parents=True)
    (voice / "character.json").write_text(json.dumps({"character_id": "MekaHime_Amika"}), "utf-8")
    table = {f"tag{i}": {"audio": f"clip{i}.wav", "text": f"line {i}"} for i in range(clips)}
    (voice / "references" / "emotions.json").write_text(json.dumps(table), "utf-8")
    for i in range(clips - (1 if missing_clip else 0)):
        (voice / "references" / f"clip{i}.wav").write_bytes(b"RIFF")
    venv = engine.parents[1] / "envs" / "tts" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_bytes(b"")
    config.TTS_FISH_MODULE.parent.mkdir(parents=True, exist_ok=True)
    config.TTS_FISH_MODULE.write_bytes(b"x")
    for name in config.TTS_WEIGHTS:
        weight = engine / "fish-speech" / "checkpoints" / "fish-speech-1.5" / name
        weight.parent.mkdir(parents=True, exist_ok=True)
        weight.write_bytes(b"x")


def install_model(models, name="Amika", role=None):
    folder = models / name
    folder.mkdir(parents=True)
    (folder / f"{name}V4.model3.json").write_text("{}", "utf-8")
    (folder / "idle1.motion3.json").write_text("{}", "utf-8")
    if role:
        (folder / "banks.json").write_text(json.dumps({"config": {"role": role}}), "utf-8")


def test_installed_voice_and_model_are_green(fresh):
    engine = fresh / "vendor" / "tts-engine"
    install_voice(engine)
    install_model(fresh / "avatar" / "models")
    cfg, (services, agents) = services_for(example_cfg(fresh))
    got = checks(hearthside_preflight.preflight(cfg, None, None, None, services, agents, []))
    assert got["TTS (voice)"][0] == "warn" and "will be started" in got["TTS (voice)"][1]
    assert got["her voice"] == ("ok", "MekaHime_Amika · 2/2 emotion clips")
    assert got["Live2D model"] == ("ok", "Amika (AmikaV4.model3.json, 1 motions)")


def test_an_incomplete_voice_server_and_an_agent_only_stage(fresh):
    engine = fresh / "vendor" / "tts-engine"
    install_voice(engine, missing_clip=True)
    (engine / "fish-speech" / "checkpoints" / "fish-speech-1.5" / "model.pth").unlink()
    install_model(fresh / "avatar" / "models", "Host", role="agent")         # her helpers' stand-in is not her body
    cfg, (services, agents) = services_for(example_cfg(fresh))
    got = checks(hearthside_preflight.preflight(cfg, None, None, None, services, agents, []))
    assert got["TTS (voice)"][0] == "err" and "its weights missing" in got["TTS (voice)"][1]
    assert got["her voice"][0] == "warn" and "1/2 emotion clips" in got["her voice"][1]
    assert got["Live2D model"][0] == "err"



def test_check_on_a_fresh_copy_prints_one_line_per_check_and_a_result(tmp_path):
    """The real command, on a copy of the checkout with settings.json and nothing installed."""
    for rel in ("memory/embed_server.py",):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    shutil.copytree(ROOT / "hearthside", tmp_path / "hearthside", ignore=shutil.ignore_patterns("__pycache__"))
    cfg = example_cfg(tmp_path)
    for key, holder in (("brain_port", cfg), ("chat_port", cfg)):
        holder[key] = free_port()
    cfg["embedder"]["port"] = free_port()
    (settings_path(tmp_path)).write_text(json.dumps(cfg), "utf-8")
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "hearthside", "check"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    out = p.stdout
    assert p.returncode == 1, out + p.stderr
    assert "could not start" not in out + p.stderr
    assert "  !! app python" in out and "  !! her voice" in out and "  !! Live2D model" in out
    assert "  -- Model server" in out
    assert out.rstrip().endswith("result: fix the !! lines above (-- lines are informational)")
    assert (tmp_path / "data" / "logs" / "preflight.json").is_file()


def test_a_voice_server_without_her_voice_on_her_port_is_a_problem(fresh):
    port = free_port()
    cfg = example_cfg(fresh)
    cfg["tts"]["port"] = port
    cfg["tts"]["character"] = "MekaHime_Amika"      # the voice it answers with; the check compares it
    cfg, (services, agents) = services_for(cfg)

    def run():
        return checks(hearthside_preflight.preflight(cfg, None, None, None, services, agents, []))

    sakura = {"/ping": "ok", "/api/characters": {"characters": {"MekaHime_Sakura": {}}, "current": "MekaHime_Sakura"}}
    with serve(port, sakura):                                         # another voice server answers on her port
        level, detail = run()["TTS (voice)"]
    assert level == "err" and f"port {port} answers but has no voice MekaHime_Amika" in detail
    assert "another voice server" in detail and "tts.port" in detail
    with serve(port, {"/ping": "ok"}):                                # not a voice server Hearthside can use at all
        assert run()["TTS (voice)"][0] == "err"
    with serve(port, {"/ping": "ok", "/api/characters": {"characters": {"MekaHime_Amika": {}}}}):
        assert run()["TTS (voice)"] == ("ok", f"http://127.0.0.1:{port} answers · voice MekaHime_Amika")


def test_ports_held_by_this_hearthside_are_fine_and_others_are_named(fresh, monkeypatch):
    cfg = example_cfg(fresh)
    cfg["tts"]["port"] = 5215
    monkeypatch.setattr(processes, "listeners", lambda: {cfg["brain_port"]: 101, cfg["chat_port"]: 202, 5215: 303})
    procs = [{"pid": 101, "ppid": 1, "name": "python.exe", "exe": sys.executable,
              "cmd": f"{sys.executable} -u -m brain.server"},              # this folder's brain
             {"pid": 202, "ppid": 1, "name": "python.exe", "exe": "D:\\Other\\envs\\app\\python.exe",
              "cmd": "D:\\Other\\envs\\app\\python.exe -u -m web.__main__"},                 # another checkout
             {"pid": 303, "ppid": 1, "name": "python.exe", "exe": "", "cmd": ""}]         # an administrator window
    got = checks(hearthside_preflight.preflight(cfg, None, None, None, [], [], procs))
    assert got["brain port"] == ("ok", f"{cfg['brain_port']} held by this Hearthside (running)")
    assert got["web/speech port"][0] == "err" and "in use by pid 202" in got["web/speech port"][1]
    assert got["tts port"][0] == "err" and "pid 303" in got["tts port"][1]


def test_her_clock_without_a_time_zone_database_is_a_problem(fresh, monkeypatch):
    monkeypatch.setattr(config, "ROOT", fresh)
    (fresh / "config").mkdir()
    config.write_section("app", {"timezone": "America/Los_Angeles"}, fresh)

    def no_database(key):                        # a python.org Python on Windows without the tzdata package
        raise KeyError(f"No time zone found with key {key}")

    level, detail = hearthside_service.her_clock(no_database)
    assert level == "err" and "tzdata" in detail and "brain cannot start" in detail
    tokyo = []

    def only_tokyo(key):                         # the database is there; the name is not a zone
        if key != "Asia/Tokyo":
            raise KeyError(f"No time zone found with key {key}")
        tokyo.append(key)
        return datetime.now().astimezone().tzinfo

    config.write_section("app", {"timezone": "Mars/Base"}, fresh)
    level, detail = hearthside_service.her_clock(only_tokyo)
    assert level == "warn" and "'Mars/Base'" in detail and "falls back to Asia/Tokyo" in detail and tokyo


# her helpers: the agents' start commands, Hermes's key, the paper doll

def tools_with(name, entry, enabled=True):
    return {"enabled": enabled, "mcpServers": {name: {"command": "python", "cwd": "../servers/hearthside-agents",
                                                       "enabled": True, "kind": "agent", **entry}}}


def test_agent_start_commands_keep_quoted_paths_expand_variables_and_resolve_from_this_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("OA_TEST_APPDATA", str(tmp_path / "App Data"))
    port = free_port()
    spaced = hearthside_preflight.agent_services(tools_with("hermes", {"autostart": f'"{tmp_path / "My Apps" / "hermes.exe"}" gateway',
                                                         "env": {"HERMES_URL": f"http://127.0.0.1:{port}"}}))[0]
    assert spaced.cmd == [str(tmp_path / "My Apps" / "hermes.exe"), "gateway"]            # one path, spaces and all
    assert spaced.health == f"http://127.0.0.1:{port}/health" and spaced.log.name == "agent-hermes.log"
    var = hearthside_preflight.agent_services(tools_with("hermes", {"autostart": {
        "command": "%OA_TEST_APPDATA%/hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "%OA_TEST_APPDATA%/hermes"}}))[0]
    assert var.cmd[0] == str(tmp_path / "App Data") + "/hermes/bin/hermes.exe"
    assert var.cwd == str(tmp_path / "App Data") + "/hermes"
    rel = hearthside_preflight.agent_services(tools_with("muse", {
        "args": ["-m", "hearthside_agents", "hermes"], "env": {"HERMES_URL": f"http://127.0.0.1:{port}"},
        "autostart": {"command": "Hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "Hermes/home"}}))[0]
    assert rel.cmd == [str(config.ROOT / "Hermes/bin/hermes.exe"), "gateway"]
    assert rel.cwd == str(config.ROOT / "Hermes/home")
    assert rel.health == f"http://127.0.0.1:{port}/health"                # named "muse", but it runs the hermes bridge
    bare = hearthside_preflight.agent_services(tools_with("hermes", {"autostart": "hermes gateway"}))[0]
    assert bare.cmd == ["hermes", "gateway"]                              # a bare name is left to the PATH


def hermes_home_with(path, key):
    path.mkdir(parents=True, exist_ok=True)
    (path / ".env").write_text("# Hermes\nAPI_SERVER_ENABLED=true\n" + (f"API_SERVER_KEY={key}\n" if key is not None else ""),
                               "utf-8")
    return path


def test_hermes_key_is_checked_in_the_hermes_home_and_never_shown(fresh, monkeypatch):
    home = fresh / "hermes"
    good = "0123456789abcdef0123456789abcdef"
    port = free_port()

    def got(key, ours, autostart=None):
        hermes_home_with(home, key)
        entry = {"env": {"HERMES_URL": f"http://127.0.0.1:{port}", "HERMES_API_KEY": ours},
                 "autostart": autostart or {"command": str(home / "bin" / "hermes.exe"), "args": ["gateway"], "cwd": str(home)}}
        tools = tools_with("hermes", entry)
        cfg, (services, agents) = services_for(example_cfg(fresh))
        agents = hearthside_preflight.agent_services(tools)
        report = checks(hearthside_preflight.preflight(cfg, None, tools, None, services, agents, []))
        assert good not in json.dumps(report)                            # the key itself never appears
        return report

    rows = got(good, good)
    assert rows["hermes key"][0] == "ok" and str(home) in rows["hermes key"][1]
    assert rows["agent hermes"][0] == "err" and "start command does not exist" in rows["agent hermes"][1]
    assert got(good, "0123456789abcdef-something-else")["hermes key"][0] == "warn"
    assert "differs" in got(good, "0123456789abcdef-something-else")["hermes key"][1]
    assert "not set yet" in got(good, "PASTE-THE-API_SERVER_KEY-FROM-HERMES-.env")["hermes key"][1]
    assert "not set yet" in got(good, "<the API_SERVER_KEY from Hermes's .env>")["hermes key"][1]   # a doc's placeholder
    short = got("tooshort", "tooshort")["hermes key"]
    assert short[0] == "warn" and "shorter than 16 characters" in short[1]
    assert got(None, good)["hermes key"][0] == "warn"                   # no key: Hermes never opens its API server
    assert got("your_api_key_here_please_x_here", good)["hermes key"][0] == "warn"
    # a string autostart (no cwd): found by the folder above bin\hermes.exe
    assert got(good, good, autostart=f'"{home / "bin" / "hermes.exe"}" gateway')["hermes key"][0] == "ok"
    monkeypatch.setenv("API_SERVER_KEY", good)                          # set for the whole session, not in its .env
    assert got(None, good)["hermes key"][0] == "ok"


def test_hermes_key_check_finds_the_default_home_without_an_autostart(fresh, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Local"))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    hermes_home_with(fresh / "Local" / "hermes", "0123456789abcdef0123456789abcdef")
    tools = tools_with("hermes", {"env": {"HERMES_URL": f"http://127.0.0.1:{free_port()}",
                                          "HERMES_API_KEY": "fedcba9876543210fedcba9876543210"}})
    assert hearthside_preflight.hermes_checks(tools["mcpServers"]["hermes"], None)[0][:2] == ("warn", "hermes key")
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Elsewhere"))         # no Hermes home anywhere: nothing to compare
    assert hearthside_preflight.hermes_checks(tools["mcpServers"]["hermes"], None) == []


def test_the_paper_doll_row(fresh):
    cfg = example_cfg(fresh)
    models = fresh / "avatar" / "models"
    install_model(models)                                                # her own model
    hermes = tools_with("hermes", {"env": {"HERMES_URL": f"http://127.0.0.1:{free_port()}"}})
    assert hearthside_preflight.paper_doll(cfg, None) == (None, None)                  # no agent, no doll: nothing to say
    level, detail = hearthside_preflight.paper_doll(cfg, hermes)
    assert level == "warn" and '"role": "agent"' in detail and "scripts.install" in detail
    assert hearthside_preflight.paper_doll(cfg, {**hermes, "enabled": False}) == (None, None)    # the tool layer is off
    install_model(models, "Host", role="agent")
    assert hearthside_preflight.paper_doll(cfg, hermes) == ("ok", "Host · 1 motions — stands in for her helpers on the Use page")
    assert hearthside_preflight.paper_doll(cfg, None)[1].endswith("shown beside her while a task agent is switched on (settings.json → tools)")
    services, agents = hearthside_preflight.start_plan(cfg, hermes)
    got = checks(hearthside_preflight.preflight(cfg, None, hermes, None, services, agents, []))
    assert got["paper doll"][0] == "ok" and got["Live2D model"][1].startswith("Amika (")      # the doll is not her body


def test_the_shipped_mcp_servers_example_starts_the_helper_from_its_documented_home(fresh, monkeypatch):
    """The "hermes" entry of config/mcp_servers.example.json, switched on: Hermes from its default home
    (%LOCALAPPDATA%/hermes, no path to edit), through `python -m tools`; the key placeholder is named as not set yet."""
    entry = json.loads((ROOT / "config" / "mcp_servers.example.json").read_text("utf-8"))["mcpServers"]["hermes"]
    assert entry["enabled"] is False and entry["kind"] == "agent"
    assert entry["args"] == ["-m", "tools", "hermes"] and entry["cwd"] == "."
    assert (ROOT / entry["cwd"] / "tools" / "hermes.py").is_file()
    tools = {"enabled": True, "mcpServers": {"hermes": {**entry, "enabled": True}}}
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Local"))
    agents = {a.name: a for a in hearthside_preflight.agent_services(tools)}
    assert agents["hermes"].cmd == [str(fresh / "Local") + "/hermes/bin/hermes.exe", "gateway"]
    assert agents["hermes"].cwd == str(fresh / "Local") + "/hermes"
    assert agents["hermes"].health == "http://127.0.0.1:8642/health"
    hermes_home_with(fresh / "Local" / "hermes", "0123456789abcdef0123456789abcdef")
    rows = hearthside_preflight.hermes_checks(entry, agents["hermes"])
    assert rows[0][0] == "warn" and "not set yet" in rows[0][2]
    assert hearthside_preflight.agents_switched_on(tools) and not hearthside_preflight.agents_switched_on({**tools, "enabled": False})
