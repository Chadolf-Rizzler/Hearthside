"""Her ports: a bind tells a free port from one another program holds, the pre-flight names who holds it, and the
launcher refuses ports that are not distinct. Offline; only ports the tests open themselves are bound."""
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._launch import settings_path

from hearthside import config as state
from hearthside import console as probes
from hearthside import launcher
from hearthside import processes
from hearthside import preflight as hearthside_preflight

ROOT = Path(__file__).resolve().parents[1]



def example_config():
    return json.loads((ROOT / "config" / "settings.example.json").read_text("utf-8"))


def test_a_bind_tells_free_from_in_use():
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        assert probes.bind_state(port) == "in use"
    assert probes.bind_state(port) == ""


def test_a_bind_that_fails_for_another_reason_says_so(monkeypatch):
    class Refused:
        def __init__(self, *args, **kwargs):
            pass

        def bind(self, address):
            raise PermissionError(13, "An attempt was made to access a socket in a way forbidden by its access permissions")

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", Refused)
    assert probes.bind_state(53000).startswith("PermissionError:")


def test_a_port_row_tells_free_hers_taken_unreadable_and_other(monkeypatch):
    monkeypatch.setattr(probes, "bind_state", lambda port, host="127.0.0.1": "")
    assert hearthside_preflight.port_row("brain port", 5202, {}, {}, set(), set()) == ("ok", "brain port", "5202 free")
    assert hearthside_preflight.port_row("web/speech port", 53000, {53000: 7}, {7: "python3"}, set(), {7}) == \
        ("ok", "web/speech port", "53000 held by this Hearthside (running)")
    unreadable = hearthside_preflight.port_row("web/speech port", 53000, {53000: 7}, {7: "python3"}, {7}, set())
    assert unreadable[0] == "err" and "whose command line cannot be read" in unreadable[2]
    taken = hearthside_preflight.port_row("web/speech port", 53000, {53000: 8}, {8: "node"}, set(), set())
    assert taken == ("err", "web/speech port",
                     "53000 is in use by pid 8 (node), which is not one of her services — change settings.json or "
                     "stop it")
    # a service port (her voice, the embedder, Text her) is a warning: that program can be another one on purpose
    service = hearthside_preflight.port_row("tts port", 4230, {4230: 8}, {8: "node"}, set(), set(), core=False)
    assert service[0] == "warn" and "not one of her services" in service[2]
    monkeypatch.setattr(probes, "bind_state", lambda port, host="127.0.0.1": "PermissionError: forbidden")
    assert hearthside_preflight.port_row("web/speech port", 53000, {}, {}, set(), set()) == \
        ("warn", "web/speech port", "53000: PermissionError: forbidden")


@pytest.fixture()
def quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(processes, "listeners", lambda: {})
    monkeypatch.setattr(state, "TTS_ENGINE", tmp_path / "vendor" / "tts-engine")
    monkeypatch.setattr(state, "AVATAR_MODELS", tmp_path / "avatar" / "models")
    monkeypatch.setattr(state, "INSTANCE", tmp_path / "logs" / "instance.json")
    monkeypatch.setattr(probes, "bind_state", lambda port, host="127.0.0.1": "")
    return tmp_path


def rows(report):
    return {c["name"]: (c["level"], c["detail"]) for c in report.checks}


def test_the_preflight_binds_and_names_who_holds_a_port(quiet, monkeypatch):
    monkeypatch.setattr(processes, "listeners", lambda: {53000: 99})
    procs = [{"pid": 99, "name": "node", "cmd": "node server.js", "exe": "/usr/bin/node"}]
    got = rows(hearthside_preflight.preflight(example_config(), None, None, None, [], [], procs))
    assert got["web/speech port"] == ("err", "53000 is in use by pid 99 (node), which is not one of her services — "
                                              "change settings.json or stop it")
    assert got["brain port"] == ("ok", "5202 free")


def test_the_voice_server_this_folder_already_runs_is_hers_even_with_no_instance_file(quiet, monkeypatch):
    """The QA run's own defect: a voice server the launcher adopted as "already running" is in no instance file, and
    it runs on its own interpreter, so only its module name says the port is hers."""
    engine = quiet / "vendor" / "tts-engine"
    venv = engine.parents[1] / "envs" / "tts" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_bytes(b"")
    monkeypatch.setattr(state, "TTS_PYTHON", venv / "python")
    cfg = example_config()
    cfg["tts"]["port"] = 4230
    tts = hearthside_preflight.voice_service(cfg)
    procs = [{"pid": 404, "ppid": 1, "name": "python", "exe": "/usr/bin/python3.11",
              "cmd": f"{venv / 'python'} -m voice.voice_server --port 4230 --host 127.0.0.1"}]
    monkeypatch.setattr(processes, "listeners", lambda: {4230: 404})
    got = rows(hearthside_preflight.preflight(cfg, None, None, None, [tts], [], procs))
    assert got["tts port"] == ("ok", "4230 held by this Hearthside (running)")
    # another program's voice server on her port stays a warning naming it, never a silent OK
    foreign = [dict(procs[0], cmd="/usr/bin/python3.11 -m other_voice --port 4230")]
    assert hearthside_preflight.service_pids([tts], foreign) == set()
    assert rows(hearthside_preflight.preflight(cfg, None, None, None, [tts], [], foreign))["tts port"][0] == "warn"


def test_a_bind_error_is_a_warning_row(quiet, monkeypatch):
    monkeypatch.setattr(probes, "bind_state",
                        lambda port, host="127.0.0.1": "PermissionError: forbidden" if port == 53000 else "")
    got = rows(hearthside_preflight.preflight(example_config(), None, None, None, [], [], []))
    assert got["web/speech port"] == ("warn", "53000: PermissionError: forbidden")


def test_a_voice_server_that_is_not_installed_is_not_a_service(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "TTS_PYTHON", tmp_path / "envs" / "tts" / "bin" / "python")
    assert hearthside_preflight.voice_service(example_config()) is None


def test_the_launcher_refuses_ports_that_are_not_distinct_or_out_of_range(tmp_path):
    path = settings_path(tmp_path)
    cfg = example_config()
    cfg["chat_port"] = cfg["brain_port"]
    path.write_text(json.dumps(cfg), "utf-8")
    with pytest.raises(RuntimeError, match="distinct ports"):
        launcher.read_settings(SimpleNamespace(no_browser=True), path)
    cfg = example_config()
    cfg["chat_port"] = 99
    path.write_text(json.dumps(cfg), "utf-8")
    with pytest.raises(RuntimeError, match="distinct ports"):
        launcher.read_settings(SimpleNamespace(no_browser=True), path)


def test_the_shell_entry_point_runs_the_launcher_on_this_platform():
    script = (ROOT / "hearthside.sh").read_text("utf-8")
    assert 'exec "$python" -X utf8 -m hearthside "$@"' in script
    # a settings.json written on another machine maps both ways (bin/python <-> Scripts/python.exe)
    assert '"Scripts" in path.parts' in script and '"bin" in path.parts' in script


def test_a_failed_start_names_the_log(tmp_path):
    """hearthside.sh runs `python -X utf8 -m hearthside`; a failure says why and points at data/logs/launcher.log."""
    import os
    import shutil
    import subprocess
    import sys
    shutil.copytree(ROOT / "hearthside", tmp_path / "hearthside", ignore=shutil.ignore_patterns("__pycache__"))
    settings_path(tmp_path).write_text("{ not json", "utf-8")
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "hearthside"], cwd=tmp_path, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120,
                       env={**os.environ})
    assert p.returncode == 1
    lines = [ln for ln in p.stderr.splitlines() if ln.strip()]
    assert any("could not start" in ln for ln in lines)
    assert any(str(tmp_path / "data" / "logs" / "launcher.log") in ln for ln in lines)
    assert "Traceback" in (tmp_path / "data" / "logs" / "launcher.log").read_text("utf-8")
