"""hearthside/__main__.py's one command line: start is the default, and stop and check are subcommands.
Offline: nothing is started, nothing is stopped."""
import time
from pathlib import Path

import pytest

from tests._launch import launch

from hearthside import processes
from hearthside import config as state  # the modules hearthside/__main__.py is made of

ROOT = Path(__file__).resolve().parents[1]


def test_start_is_the_default_command():
    assert launch.parse_args([]).command == "start"
    args = launch.parse_args(["--no-browser"])
    assert (args.command, args.no_browser) == ("start", True)
    assert launch.parse_args(["start", "--no-browser"]).no_browser is True


def test_every_subcommand_is_its_own_command():
    for command in ("start", "stop", "check"):
        assert launch.parse_args([command]).command == command


def test_an_unknown_subcommand_is_refused():
    with pytest.raises(SystemExit):
        launch.parse_args(["restart"])


def test_stop_with_nothing_running_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "INSTANCE", tmp_path / "instance.json")
    monkeypatch.setattr(state, "LOGS", tmp_path)
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(processes, "list_processes", lambda: [])
    said = []
    assert processes.stop_running(out=said.append) == 3
    assert "not running" in said[0]


def test_stop_names_each_process_it_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(processes, "grace_cleanup", lambda procs: {111: "brain", 222: "tts"})
    monkeypatch.setattr(processes, "list_processes", lambda: [])
    monkeypatch.setattr(time, "sleep", lambda seconds: None)      # the 2 s wait for the ports
    said = []
    assert processes.stop_running(out=said.append) == 0
    assert said[:3] == ["Stopped PID 111: brain", "Stopped PID 222: tts",
                        "Hearthside: stopped 2 process(es) started from this folder."]
