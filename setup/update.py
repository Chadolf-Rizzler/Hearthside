"""`./hearthside.sh update [--check] [--yes]`: brings this copy up to its git upstream.

Refuses while Hearthside runs (the launcher's pid file) or with local changes to tracked files. Fetches,
shows the commits to come and asks. Then saves data/ and user-content/ to backups/<date>/ (the 5 latest
are kept; not data/models, large and re-downloadable, nor data/run), `git pull --ff-only`, the installer's
environment step (uv sync) if pyproject.toml or uv.lock changed, the settings migration, and the installer
again for the components already installed (it only does what is missing). If a step fails: back to the
previous commit and to the backup. `--check` only says: exit 0 up to date, 2 an update is available, 1 error.

The steps after the pull run as new processes: they are the new version's code, not this one's.
"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

KEEP = 5
SKIP = ("models", "run", ".restore", ".restore-done")  # not saved, never removed by a restore; .restore: core/archive.py


class UpdateError(Exception):
    pass


def git(project: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=project, capture_output=True, text=True)
    except OSError as e:
        raise UpdateError(f"git: {e.strerror}") from None
    if r.returncode:
        raise UpdateError(f"git {args[0]}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def incoming(project: Path) -> list[str]:
    """Fetches; the upstream's commits this copy lacks, one line each."""
    try:
        git(project, "rev-parse", "--abbrev-ref", "@{u}")
    except UpdateError:
        raise UpdateError("this branch follows no remote branch: nothing to update from") from None
    git(project, "fetch", "--quiet")
    return git(project, "log", "--oneline", "HEAD..@{u}").splitlines()


def backup(roots: dict[str, Path], backups: Path) -> Path:
    dest = backups / time.strftime("%Y-%m-%d_%H%M%S")
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)  # settings.json holds API keys
    try:
        dest.mkdir()
        for name, root in roots.items():
            if root.is_dir():
                shutil.copytree(root, dest / name, ignore=lambda d, names, root=root:
                                [n for n in names if n in SKIP and Path(d) == root])
    except OSError as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise UpdateError(f"cannot save the backup in {dest}: {e}") from None
    for old in sorted(p for p in backups.iterdir() if p.is_dir())[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def restore(saved: Path, roots: dict[str, Path]) -> None:
    for name, root in roots.items():
        if root.is_dir():
            for p in root.iterdir():
                if p.name in SKIP:
                    continue
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
        if (saved / name).is_dir():
            shutil.copytree(saved / name, root, dirs_exist_ok=True)


def install(project: Path, args: list[str]) -> None:
    # shortcut: on Windows uv sync cannot replace a package this process has loaded (pydantic_core, psutil);
    # the step then fails and rolls back. Upgrade: run the update from a process that imports none of them.
    if subprocess.run([sys.executable, "-m", "setup.install", "--yes", *args], cwd=project).returncode:
        raise UpdateError(f"the installer failed ({' '.join(args)}, see above)")


def reinstall_args(data_dir: Path) -> list[str]:
    """The installer's options for what is installed here, with the choices made then (never other ones)."""
    from setup.install import has_module
    settings = json.loads((data_dir / "settings.json").read_text(encoding="utf-8")) \
        if (data_dir / "settings.json").exists() else {}
    config = json.loads((data_dir / "launcher.json").read_text(encoding="utf-8")) \
        if (data_dir / "launcher.json").exists() else {}
    tts = next((s for s in config.get("services", []) if s.get("name") == "tts"), None)
    only, args = [], []
    if has_module("faster_whisper"):
        only.append("voice")
        model = Path(settings.get("stt_model", "")).name
        if model.startswith("faster-whisper-"):
            args += ["--whisper", model.removeprefix("faster-whisper-")]
    if tts and tts.get("cwd"):
        engine = settings.get("tts_engine", "fish-speech")
        only.append("tts")
        args += ["--tts-engine", engine, "--sovits-dir" if engine == "gpt-sovits" else "--fish-dir", tts["cwd"]]
    if has_module("pywebpush"):
        only.append("push")
    if has_module("fastembed"):
        only.append("embeddings")
    return ["--only", ",".join(only), *args] if only else []


def after_pull(project: Path, data_dir: Path, synced: bool, out: Callable[[str], None]) -> None:
    if synced:
        out("pyproject.toml or uv.lock changed: updating the environment")
        install(project, ["--only", "core"])
    # Before the installer: it reads the settings, and would set aside a file it cannot read.
    r = subprocess.run([sys.executable, "-c", "import sys; from core.settings import migrate; "
                        "print('settings migrated' if migrate(sys.argv[1]) else 'settings: nothing to migrate')",
                        str(data_dir / "settings.json")], cwd=project)
    if r.returncode:
        raise UpdateError("data/settings.json cannot be migrated to the new version (see above)")
    if args := reinstall_args(data_dir):
        out(f"completing the install: {' '.join(args)}")
        install(project, args)


def update(project: Path, data_dir: Path, content_dir: Path, check: bool = False, yes: bool = False,
           out: Callable[[str], None] = print, ask: Callable[[str], bool] | None = None,
           steps: Callable[[Path, Path, bool, Callable[[str], None]], None] = after_pull) -> int:
    from setup.launch import launcher_running
    # No terminal and no --yes: no.
    ask = ask or (lambda q: yes or sys.stdin.isatty() and input(f"{q} [Y/n] ").strip().lower() in ("", "y", "yes", "o", "oui"))
    try:
        if not check:
            if pid := launcher_running(data_dir):
                raise UpdateError(f"Hearthside is running (pid {pid}): stop it first (stop)")
            if dirty := git(project, "diff", "--name-only", "HEAD").splitlines():
                raise UpdateError("local changes to tracked files:\n" + "\n".join(f"  {d}" for d in dirty) +
                                  "\nkeep them with `git stash` (then `git stash pop` after the update), "
                                  "or drop them with `git checkout -- <file>`, then update again")
        commits = incoming(project)
    except UpdateError as e:
        out(f"FAIL {e}")
        return 1
    if not commits:
        out("Up to date.")
        return 0
    out(f"{len(commits)} new commit(s):")
    for c in commits:
        out(f"  {c}")
    if check:
        return 2
    if git(project, "rev-list", "--count", "@{u}..HEAD") != "0":
        out("FAIL this copy has commits its remote branch lacks: it cannot be updated by a fast-forward")
        return 1
    if not ask("Update now?"):
        out("Nothing changed.")
        return 1
    roots = {"data": data_dir, "user-content": content_dir}
    old = git(project, "rev-parse", "HEAD")
    try:
        saved = backup(roots, project / "backups")
    except UpdateError as e:
        out(f"FAIL {e}. Nothing changed.")
        return 1
    out(f"saved data/ and user-content/ in {saved}")
    synced = False
    try:
        git(project, "pull", "--ff-only", "--quiet")
        synced = bool(git(project, "diff", "--name-only", old, "HEAD", "--", "pyproject.toml", "uv.lock"))
        steps(project, data_dir, synced, out)
    except (UpdateError, OSError) as e:
        out(f"FAIL {e}")
        done = []
        try:
            if git(project, "rev-parse", "HEAD") != old:
                git(project, "reset", "--hard", "--quiet", old)  # the tree was clean: nothing of the person's is lost
                done.append(f"back to the previous version ({old[:7]})")
            if synced:
                install(project, ["--only", "core"])
                done.append("its environment again")
            restore(saved, roots)
            done.append(f"data/ and user-content/ restored from {saved}")
        except (UpdateError, OSError) as e2:
            out(f"FAIL the rollback stopped too: {e2}")
            out(f"done: {'; '.join(done) or 'nothing'}. To finish by hand: git reset --hard {old[:7]}, "
                f"then copy {saved}'s folders back over data/ and user-content/")
            return 1
        out(f"Update failed, nothing kept: {'; '.join(done)}.")
        return 1
    out(f"Updated to {git(project, 'rev-parse', '--short', 'HEAD')}.")
    return 0
