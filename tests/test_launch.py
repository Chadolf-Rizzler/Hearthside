import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthside import launch
from hearthside.launch import ConfigError, Launcher, Service, cmdline, load_config, order, preflight

FAKE = str(Path(__file__).parent / "fixtures" / "fake_service.py")
pytestmark = pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="needs /proc")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def svc(name, mode="serve", needs=(), tmp=None, **kw) -> Service:
    port = free_port()
    return Service(name=name, command=[sys.executable, FAKE, str(port), mode], needs=list(needs),
                   health=f"http://127.0.0.1:{port}/health" if mode == "serve" else "", start_timeout=10,
                   env={"NAME": name, "ORDER_FILE": str(tmp / "order")} if tmp else {}, **kw)


def test_order_follows_needs_and_refuses_cycles_and_unknown_names():
    a, b, c = (Service(name=n, command=["x"], needs=d) for n, d in (("a", ["b"]), ("b", ["c"]), ("c", [])))
    assert [s.name for s in order([a, b, c])] == ["c", "b", "a"]
    with pytest.raises(ValueError, match="circle"):
        order([Service(name="a", command=["x"], needs=["b"]), Service(name="b", command=["x"], needs=["a"])])
    with pytest.raises(ValueError, match="unknown"):
        order([Service(name="a", command=["x"], needs=["zz"])])


def test_config_errors_name_the_field(tmp_path):
    assert load_config(tmp_path).services == []
    (tmp_path / "launcher.json").write_text(json.dumps({"services": [{"name": "Bad Name", "command": []}]}))
    with pytest.raises(ConfigError, match="services.0.name"):
        load_config(tmp_path)
    assert (tmp_path / "launcher.json").exists()  # never moved aside: the person fixes it


def test_starts_in_order_restarts_and_stops_in_reverse(tmp_path):
    out = []
    db, app = svc("db", tmp=tmp_path), svc("app", needs=["db"], tmp=tmp_path)
    flaky = svc("flaky", mode="sleep", tmp=tmp_path)
    launcher = Launcher([app, flaky, db], tmp_path / "data", out.append, backoff=0.1, poll=0.05)
    try:
        assert launcher.start_all()
        assert (tmp_path / "order").read_text().split() == ["db", "app", "flaky"]
        pids = {n: r.proc.pid for n, r in launcher.running.items()}
        assert all(cmdline(p) for p in pids.values()) and (tmp_path / "data" / "run" / "db.pid").exists()
        os.kill(pids["flaky"], 9)  # dies: restarted
        launcher.running["flaky"].proc.wait()
        launcher.watch_once(time.monotonic(), False)
        assert launcher.running["flaky"].proc.pid != pids["flaky"] and any("flaky: exited" in m for m in out)
    finally:
        launcher.stop_all()
    assert [m for m in out if m.startswith("stopping")] == ["stopping flaky", "stopping app", "stopping db"]
    assert all(cmdline(r) is None for r in pids.values())
    assert list((tmp_path / "data" / "run").glob("*.pid")) == []


def test_gives_up_after_too_many_restarts(tmp_path):
    out = []
    dead = svc("dead", mode="exit", restart=True)
    launcher = Launcher([dead], tmp_path / "data", out.append, backoff=0)
    assert not launcher.start(dead)
    for _ in range(launch.MAX_RESTARTS + 2):
        launcher.watch_once(time.monotonic(), False)
        time.sleep(0.05)
    assert any("giving up" in m for m in out)
    assert len(launcher.running["dead"].restarts) == launch.MAX_RESTARTS


def test_a_failing_optional_service_does_not_stop_the_others(tmp_path):
    out = []
    launcher = Launcher([svc("extra", mode="exit", optional=True), svc("main")], tmp_path / "data", out.append)
    try:
        assert launcher.start_all() and list(launcher.running) == ["main"]
    finally:
        launcher.stop_all()
    bad = Launcher([svc("needed", mode="exit"), svc("main")], tmp_path / "data2", out.append)
    assert not bad.start_all() and bad.running == {}


def test_cleanup_stops_verified_leftovers_only_and_removes_half_writes(tmp_path):
    data, run = tmp_path / "data", tmp_path / "data" / "run"
    run.mkdir(parents=True)
    command = [sys.executable, FAKE, "0", "sleep"]
    leftover = subprocess.Popen(command, start_new_session=True)
    stranger = subprocess.Popen(command, start_new_session=True)
    try:
        while cmdline(leftover.pid) != command:
            time.sleep(0.01)
        (run / "tts.pid").write_text(json.dumps({"pid": leftover.pid, "command": command}))
        # A reused pid: the record's command is not what runs there now. Never signalled.
        (run / "llm.pid").write_text(json.dumps({"pid": stranger.pid, "command": ["llama-server"]}))
        (run / "junk.pid").write_text("not json")
        (data / ".settings.json.abc.tmp").write_text("half")
        (data / "tools" / "x").mkdir(parents=True)
        (data / "tools" / "x" / ".theirs.tmp").write_text("a tool's own file")
        Launcher([], data, lambda _: None).cleanup()
        leftover.wait(timeout=5)
        assert stranger.poll() is None
        assert list(run.glob("*.pid")) == [] and not (data / ".settings.json.abc.tmp").exists()
        assert (data / "tools" / "x" / ".theirs.tmp").exists()
    finally:
        for p in (leftover, stranger):
            p.kill()
            p.wait()


def test_refuses_to_start_twice(tmp_path):
    run = tmp_path / "data" / "run"
    run.mkdir(parents=True)
    command = [sys.executable, FAKE, "0", "sleep"]
    other = subprocess.Popen(command)
    try:
        while cmdline(other.pid) != command:  # until it has started the program
            time.sleep(0.01)
        (run / "launcher.pid").write_text(json.dumps({"pid": other.pid, "command": command}))
        with pytest.raises(RuntimeError, match="already running"):
            Launcher([], tmp_path / "data", lambda _: None).cleanup()
    finally:
        other.kill()
        other.wait()


def test_review_names_what_to_fix(tmp_path):
    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    port = busy.getsockname()[1]
    try:
        services = [Service(name="tts", command=["no-such-program-xyz"]),
                    Service(name="extra", command=["no-such-either"], optional=True)]
        checks = preflight(services, tmp_path / "data", tmp_path / "content", port)
    finally:
        busy.close()
    errors = {what: fix for level, what, fix in checks if level == "error"}
    assert "service tts: program not found: no-such-program-xyz" in errors
    assert f"port {port} is already in use" in errors
    assert ("warn", "service extra: program not found: no-such-either", "install it, or fix data/launcher.json") in checks
    assert any(level == "warn" and "no model server" in what for level, what, _ in checks)
    assert not launch.report(checks, lambda _: None)
