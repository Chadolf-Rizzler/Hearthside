"""platform_compat.py (what differs between Windows and Linux) and the Linux half of hearthside/__main__.py:
venv paths, user folders, %VARIABLES%, /proc listing and listeners, process-group stops. Offline."""
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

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
    monkeypatch.setenv("XDG_CONFIG_HOME", "/tmp/hearthside-config")
    assert compat.config_home("hermes") == Path("/tmp/hearthside-config/hermes")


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


def test_a_windows_venv_layout_is_found_on_any_platform(tmp_path):
    """Scripts\\python.exe, without bin/python: the QA's "bin/python is the only layout" limit is gone."""
    scripts = tmp_path / "envs" / "app" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_bytes(b"")
    assert compat.venv_python(tmp_path / "envs" / "app") == scripts / "python.exe"
    assert compat.venv_python_for_platform(scripts / "python.exe").name == "python.exe"
    # and a config that names bin/python on a Windows layout maps to Scripts/python.exe
    assert compat.venv_python_for_platform(tmp_path / "envs" / "app" / "bin" / "python") == scripts / "python.exe"


def test_the_venv_layout_follows_the_platform(monkeypatch, tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "python.exe").write_bytes(b"")
    monkeypatch.setattr(compat, "os", SimpleNamespace(name="nt"))
    assert compat.venv_python(tmp_path) == scripts / "python.exe"


def test_processes_come_from_psutil_when_it_is_installed(monkeypatch):
    """macOS and Windows have no /proc: the psutil reader is the one that works there (faked here)."""
    class Boom(Exception):
        pass

    class Proc:
        def __init__(self, info=None, error=None):
            self._info, self._error = info, error

        @property
        def info(self):
            if self._error:
                raise self._error
            return self._info

    class FakePsutil:
        NoSuchProcess = Boom
        AccessDenied = Boom
        ZombieProcess = Boom
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def process_iter(attrs=None):
            return iter([Proc({"pid": 10, "ppid": 1, "name": "python", "exe": "/usr/bin/python3",
                               "cmdline": ["/usr/bin/python3", "-m", "brain"]}),
                         Proc(error=Boom())])

    monkeypatch.setattr(compat, "_psutil", FakePsutil)
    monkeypatch.setattr(compat, "_PROC_ERRORS", (Boom,))
    assert compat.list_processes() == [{"pid": 10, "ppid": 1, "name": "python", "exe": "/usr/bin/python3",
                                        "cmd": "/usr/bin/python3 -m brain"}]


def test_port_owners_come_from_psutil_and_ignore_non_listening_sockets(monkeypatch):
    from types import SimpleNamespace as NS

    class FakePsutil:
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def net_connections(kind="tcp"):
            return [NS(status="LISTEN", laddr=NS(port=53000), pid=42),
                    NS(status="ESTABLISHED", laddr=NS(port=53001), pid=43),   # not a listener
                    NS(status="LISTEN", laddr=NS(port=53002), pid=None)]      # not ours to name

    monkeypatch.setattr(compat, "_psutil", FakePsutil)
    assert compat.listeners() == {53000: 42}


def test_port_owners_fall_back_to_proc_when_psutil_is_refused(monkeypatch):
    class FakePsutil:
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def net_connections(kind="tcp"):
            raise PermissionError(1, "denied")

    monkeypatch.setattr(compat, "_psutil", FakePsutil)
    monkeypatch.setattr(compat, "_listeners_proc", lambda: {5202: 7})
    assert compat.listeners() == {5202: 7}


def test_windows_kill_tree_stops_children_then_the_process(monkeypatch):
    """No process group to signal on Windows: psutil terminates the tree and kills only what survives the grace."""
    class Victim:
        def __init__(self, survives=False):
            self.survives, self.terminated, self.killed = survives, False, False

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

    child, parent = Victim(), Victim(survives=True)
    parent.children = lambda recursive=True: [child]      # the handle psutil hands back is the process itself

    class FakePsutil:
        @staticmethod
        def Process(pid):
            return parent

        @staticmethod
        def wait_procs(procs, timeout=None):
            return procs, [parent]                        # the parent ignored SIGTERM

    monkeypatch.setattr(compat, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(compat, "_psutil", FakePsutil)
    compat.kill_tree(4321)
    assert child.terminated and parent.terminated      # children first, then the process
    assert parent.killed and not child.killed          # only the survivor is force-killed


def test_a_new_service_gets_a_process_group_on_every_platform(monkeypatch):
    assert compat.popen_kwargs() == {"start_new_session": True}
    monkeypatch.setattr(compat, "os", SimpleNamespace(name="nt"))
    assert "creationflags" in compat.popen_kwargs()


def test_the_windows_launchers_mirror_the_shell_one():
    ps1 = (ROOT / "hearthside.ps1").read_text(encoding="utf-8")
    bat = (ROOT / "hearthside.bat").read_text(encoding="utf-8")
    assert "-X utf8 -m hearthside @args" in ps1
    assert "$LASTEXITCODE" in ps1 and "exit $LASTEXITCODE" in ps1
    assert "Resolve-VenvPython" in ps1 and "app_python" in ps1
    assert "powershell" in bat and "hearthside.ps1" in bat and "%*" in bat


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
