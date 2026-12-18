"""Stopping a program with everything it started, the same way on Linux, macOS and Windows (psutil):
Windows has no process groups, so the tree is found from parent links instead."""

import contextlib

import psutil


def tree(pid: int) -> list[psutil.Process]:
    """The process, then all it started. Read before stopping anything: an orphan is not found after."""
    try:
        parent = psutil.Process(pid)
        return [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return []


def stop(procs: list[psutil.Process], wait: float = 10.0) -> None:
    """Terminate (SIGTERM; TerminateProcess on Windows), then kill what is left after `wait` seconds."""
    for p in procs:
        with contextlib.suppress(psutil.Error):
            p.terminate()
    _, alive = psutil.wait_procs(procs, timeout=wait)
    for p in alive:
        with contextlib.suppress(psutil.Error):
            p.kill()
    psutil.wait_procs(alive, timeout=5)
