"""platform_compat.py (what differs between Windows and Linux) and the Linux half of hearthside/__main__.py:
venv paths, user folders, %VARIABLES%, /proc listing and listeners, process-group stops. Offline."""
import os
import socket
import subprocess
import sys
from pathlib import Path

from hearthside import processes  # the modules hearthside/__main__.py is made of
from hearthside import config as launcher_state
from hearthside import console as hearthside_console
from hearthside import platform_compat as compat

ROOT = Path(__file__).resolve().parents[1]



PROC_NET_TCP = """
  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 424242 1 0000000000000000 100 0 0 10 0
   1: 0100007F:1388 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 515151 1 0000000000000000 100 0 0 10 0
   2: 0100007F:1F90 0100007F:C001 01 00000000:00000000 00:00000000 00000000  1000        0 0 3 0000000000000000 20 4 30 10 -1
"""


def test_a_virtual_environment_interpreter_is_bin_python():
    python = compat.venv_python("envs/app")
    assert python == Path("envs/app/bin/python")
    assert python.parent.name == "bin"


def test_the_user_folders_follow_the_platform(monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "/tmp/oa-data")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/tmp/oa-config")
    assert compat.data_home("Hearthside") == Path("/tmp/oa-data/Hearthside")
    assert compat.config_home("hermes") == Path("/tmp/oa-config/hermes")


def test_a_backslash_path_is_read_on_linux(tmp_path):
    assert compat.local_path(r"vendor\tts-engine\main.py") == "vendor/tts-engine/main.py"
    assert hearthside_console.resolve(r"vendor\tts-engine") == ROOT / "vendor" / "tts-engine"
    assert hearthside_console.resolve(str(tmp_path / "x")) == tmp_path / "x"


def test_listen_sockets_are_read_from_proc_net_tcp():
    assert compat.parse_proc_net_tcp(PROC_NET_TCP) == [(8080, 424242), (5000, 515151)]
    assert compat.parse_proc_net_tcp("") == [] and compat.parse_proc_net_tcp("  sl local_address") == []


def test_this_socket_is_found_with_the_process_that_holds_it():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        assert compat.listeners().get(port) == os.getpid()


def test_processes_are_read_from_proc():
    procs = {p["pid"]: p for p in compat.list_processes()}
    mine = procs[os.getpid()]
    assert mine["name"].startswith("python")
    assert mine["ppid"] == os.getppid()
    assert "pytest" in mine["cmd"]                               # the command line pytest was started with


def test_a_process_tree_is_stopped_with_its_children():
    code = ("import subprocess, sys, time; child = subprocess.Popen([sys.executable, '-c', 'import time; "
            "time.sleep(60)']); print(child.pid, flush=True); time.sleep(60)")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True)
    try:
        child_pid = int(parent.stdout.readline())
        compat.kill_tree(parent.pid)
        assert parent.wait(timeout=10) is not None
        assert compat.wait_gone(child_pid, 10), "the child outlived its parent"
    finally:
        if parent.poll() is None:
            parent.kill()


def test_launch_finds_its_own_pids_by_interpreter():
    procs = [{"pid": 111, "ppid": 1, "name": "python3", "exe": sys.executable,
              "cmd": f"{sys.executable} -m brain.server"},
             {"pid": 222, "ppid": 1, "name": "python3", "exe": "/other/envs/app/bin/python",
              "cmd": "/other/envs/app/bin/python -m brain.server"}]   # another checkout
    assert processes.own_pids(procs) == {111}


def test_stop_without_an_instance_names_what_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher_state, "INSTANCE", tmp_path / "instance.json")
    monkeypatch.setattr(launcher_state, "LOGS", tmp_path)
    monkeypatch.setattr(processes, "list_processes", lambda: [])
    said = []
    assert processes.stop_running(out=said.append) == 3
    assert "not running" in said[0]
