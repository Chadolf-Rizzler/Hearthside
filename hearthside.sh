#!/bin/sh
# Starts Hearthside and the services it uses. Installs nothing: that is ./setup/install.sh.
#   ./hearthside.sh [check|stop|status|diagnose|update [--check] [--yes]]
set -eu
cd "$(dirname "$0")"
PATH="$HOME/.local/bin:$PATH"  # where uv's installer puts uv, maybe not on PATH yet
[ $# -eq 0 ] && set -- start
case "$1" in
  check|start|stop|status|diagnose|update) ;;
  *) echo "usage: ./hearthside.sh [check|stop|status|diagnose|update [--check] [--yes]]" >&2; exit 2;;
esac
if ! command -v uv >/dev/null 2>&1 || [ ! -d .venv ]; then
  . setup/say.sh
  problem not_installed ./setup/install.sh ./hearthside.sh
  exit 1
fi
# --no-sync: a plain `uv run` would resync and drop the voice/push extras the installer added.
exec uv run --no-sync python -m setup.launch "$@"
