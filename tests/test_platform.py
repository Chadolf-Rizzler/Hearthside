"""What differs between Linux, macOS and Windows: processes, MCP programs, text encodings."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from pydantic import TypeAdapter

import atomic
from actions.tools import Connection, ToolError
from settings import ToolServer
from setup.launch import Launcher, Service, load_config, ours, status, stop

FIXTURES = Path(__file__).parent / "fixtures"


def gone(pid: int, wait: float = 10.0) -> bool:
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.1)
    return False


def test_launcher_finds_and_stops_a_service_with_its_child(tmp_path):
    data = tmp_path / "données avec espace"  # pid files with a space and an accent in their path
    child_file = data / "child.pid"
    data.mkdir()
    service = Service(name="fake", command=[sys.executable, str(FIXTURES / "fake_service.py"), str(child_file)],
                      restart=False)
    launcher = Launcher([service], data, out=lambda _: None)
    assert launcher.start_all()
    pid = launcher.running["fake"].proc.pid
    end = time.monotonic() + 20
    while not child_file.is_file() and time.monotonic() < end:
        time.sleep(0.1)
    child = int(child_file.read_text(encoding="utf-8"))
    lines = []
    status(data, lines.append)
    assert f"fake: running (pid {pid})" in lines
    # Another launcher's view, as `stop` runs it: found only through the pid file and its command line.
    assert stop(data, lambda _: None)
    assert gone(pid) and gone(child)
    assert not (data / "run" / "fake.pid").exists()


def run_tool(server: ToolServer, home: Path):
    async def go():
        conn = Connection(server, home)
        try:
            names = [t["name"] for t in await conn.start()]
        finally:
            await conn.close()
        return names
    return asyncio.run(go())


def test_isolated_tool_starts_by_bare_name_and_stops_with_its_child(tmp_path, monkeypatch):
    monkeypatch.setenv("HEARTHSIDE_TEST_SENTINEL", "secret")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if os.name == "nt":  # like npx: a .cmd that exec cannot run without its full path
        (bin_dir / "fakemcp.cmd").write_text(f'@"{sys.executable}" "{FIXTURES / "fake_mcp.py"}" %*\r\n', encoding="utf-8")
    else:
        script = bin_dir / "fakemcp"
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FIXTURES / "fake_mcp.py"}" "$@"\n', encoding="utf-8")
        script.chmod(0o755)
    server = ToolServer(id="fake", name="Fake", command=["fakemcp"],
                        env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    names = run_tool(server, tmp_path / "home")
    assert "sentinel_hidden" in names  # isolated: none of the person's variables
    child = int(next(n for n in names if n.startswith("child_")).removeprefix("child_"))
    assert gone(child)


def test_tool_not_found_is_a_clear_error(tmp_path):
    server = ToolServer(id="fake", name="Fake", command=["no-such-program-hearthside"])
    with pytest.raises(ToolError) as e:
        run_tool(server, tmp_path)
    assert e.value.code == "tool_start" and "not found" in e.value.detail


def test_accented_json_round_trip(tmp_path):
    path = tmp_path / "réglages" / "fr.json"
    value = {"bonjour": "Ça va, l'été ? — « oui »", "path": r"C:\Users\Élise Martin\Documents"}
    atomic.atomic_write(path, json.dumps(value, ensure_ascii=False))
    assert atomic.load_json(path, TypeAdapter(dict), None) == value
    assert json.loads(path.read_text(encoding="utf-8")) == value
    fr = Path(__file__).parents[1] / "defaults" / "languages" / "fr.json"
    assert "é" in json.dumps(json.loads(fr.read_text(encoding="utf-8")), ensure_ascii=False)


def test_launcher_json_keeps_windows_paths(tmp_path):
    from setup.install import Installer
    # Written by hand in UTF-8, as an editor would: read back as cp1252 it would come out garbled.
    mine = {"name": "llm", "command": [r"C:\Users\Élise\llama-server.exe"], "cwd": r"D:\modèles"}
    (tmp_path / "launcher.json").write_text(json.dumps({"services": [mine]}, ensure_ascii=False), encoding="utf-8")
    installer = Installer(tmp_path, tmp_path, tmp_path, [], False, False, True, out=lambda _: None)
    command = [r"C:\Users\Élise Martin\AppData\Local\Hearthside\fish-speech\.venv\Scripts\python.exe", "x.py"]
    installer.service({"name": "tts", "command": command, "cwd": r"D:\fish speech"})
    first, tts = load_config(tmp_path).services
    assert first.command == mine["command"] and first.cwd == mine["cwd"]
    assert tts.command == command and tts.cwd == r"D:\fish speech"


def test_stop_cleans_up_after_a_launcher_that_died_without_stopping_its_services(tmp_path):
    """Windows: terminate() is TerminateProcess, the launcher never runs stop_all()."""
    data = tmp_path / "data dir"
    data.mkdir()
    child_file = data / "child.pid"
    service = Service(name="fake", command=[sys.executable, str(FIXTURES / "fake_service.py"), str(child_file)],
                      restart=False)
    launcher = Launcher([service], data, out=lambda _: None)
    assert launcher.start_all()
    pid = launcher.running["fake"].proc.pid
    dummy_cmd = [sys.executable, "-c", "import time; time.sleep(600)"]
    dummy = subprocess.Popen(dummy_cmd)  # stands for the launcher: dies on terminate(), stops nothing
    end = time.monotonic() + 20
    while not (ours(dummy.pid, dummy_cmd) and child_file.is_file()) and time.monotonic() < end:
        time.sleep(0.1)
    child = int(child_file.read_text(encoding="utf-8"))
    atomic.atomic_write(data / "run" / "launcher.pid", json.dumps({"pid": dummy.pid, "command": dummy_cmd}))
    try:
        assert stop(data, lambda _: None)
        dummy.wait(10)
        assert gone(pid) and gone(child)
    finally:
        dummy.kill()


def test_atomic_write_retries_a_held_file(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic, "RETRIES", 3)
    real, calls = os.replace, []

    def held(src, dst):
        calls.append(src)
        if len(calls) < 3:
            assert Path(src).is_file()  # the temporary file is never lost between attempts
            raise PermissionError("held by another program")
        real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", held)
    atomic.atomic_write(tmp_path / "a.json", "{}")
    assert len(calls) == 3 and (tmp_path / "a.json").read_text(encoding="utf-8") == "{}"
    calls.clear()
    monkeypatch.setattr(atomic, "RETRIES", 1)
    with pytest.raises(PermissionError):
        atomic.atomic_write(tmp_path / "a.json", "[]")
    assert (tmp_path / "a.json").read_text(encoding="utf-8") == "{}"
