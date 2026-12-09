#!/usr/bin/env bash
# Hearthside's one entry point. Commands: start (default), stop, check — her page opens at http://localhost:53000
set -u

cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

# the interpreter the setup made: config/settings.json "app_python" (a settings.json written on Windows names
# Scripts/python.exe, read here as bin/python), else envs/app/bin/python
python="${HEARTHSIDE_PYTHON:-$(python3 -c '
import json, pathlib
root, name = pathlib.Path.cwd(), "envs/app/bin/python"
try:
    cfg = json.loads((root / "config" / "settings.json").read_text(encoding="utf-8-sig"))
    named = str(cfg.get("app_python") or "") if isinstance(cfg, dict) else ""
except (OSError, ValueError):
    named = ""
if named:
    path = pathlib.Path(named.replace("\\", "/"))
    path = path if path.is_absolute() else root / path
    if not path.is_file() and path.name == "python.exe" and "Scripts" in path.parts:
        path = path.parent.parent / "bin" / "python"
    elif not path.is_file() and path.name == "python" and "bin" in path.parts:
        path = path.parent.parent / "Scripts" / "python.exe"
    name = str(path)
print(name)')}"

if [ ! -f "$python" ]; then
    echo "Hearthside is not set up yet ($python not found): run  python -m scripts.install  first" >&2
    exit 1
fi

exec "$python" -X utf8 -m hearthside "$@"
