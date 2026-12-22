#!/bin/sh
# Hearthside installer. Safe to run again. Options are passed on:
#   ./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push,embeddings,documents] [--yes]
#       [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
set -eu
cd "$(dirname "$0")/.."
. setup/say.sh
get_uv="curl -LsSf https://astral.sh/uv/install.sh | sh"
PATH="$HOME/.local/bin:$PATH"  # where uv's installer puts uv, maybe not on PATH yet
if ! command -v uv >/dev/null 2>&1; then
  problem uv_missing "$get_uv" ./setup/install.sh
  case " $* " in *" --check "*) exit 1;; esac
  printf "%s (https://astral.sh/uv/install.sh) [Y/n] " "$(say uv_ask)"
  read -r answer || answer=n  # no terminal to answer from
  case "$answer" in [nN]*) exit 1;; esac
  sh -c "$get_uv" || true  # checked just below
  command -v uv >/dev/null 2>&1 || { problem uv_missing "$get_uv" ./setup/install.sh; exit 1; }
fi
case " $* " in
  *" --check "*) ;;
  *)
    uv python find ">=3.12" >/dev/null 2>&1 || uv python install 3.12 ||
      { problem python_none "uv python install 3.12" ./setup/install.sh; exit 1; }
    # --inexact: never removes what an earlier, fuller install added.
    uv sync --inexact || { problem sync_failed "uv sync --inexact" ./setup/install.sh; exit 1; };;
esac
exec uv run --inexact python -m setup.install "$@"
