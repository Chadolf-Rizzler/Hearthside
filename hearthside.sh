#!/bin/sh
# Starts Hearthside and the services it uses. Installs nothing: that is ./setup/install.sh.
#   ./hearthside.sh [check|stop|status]
set -eu
cd "$(dirname "$0")"
PATH="$HOME/.local/bin:$PATH"  # where uv's installer puts uv, maybe not on PATH yet
case "${1:-start}" in
  check|start|stop|status) ;;
  *) echo "usage: ./hearthside.sh [check|stop|status]" >&2; exit 2;;
esac
if ! command -v uv >/dev/null 2>&1 || [ ! -d .venv ]; then
  echo "Hearthside n'est pas installé : lancez d'abord ./setup/install.sh" >&2
  exit 1
fi
# --no-sync: a plain `uv run` would resync and drop the voice/push extras the installer added.
exec uv run --no-sync python -m setup.launch "${1:-start}"
