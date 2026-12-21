#!/bin/sh
# Hearthside installer. Safe to run again. Options are passed on:
#   ./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push] [--yes]
#       [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
set -eu
cd "$(dirname "$0")/.."
if ! command -v uv >/dev/null 2>&1; then
  case " $* " in *" --check "*) echo "-- uv is not installed (https://docs.astral.sh/uv/)"; exit 1;; esac
  echo "Hearthside needs uv (https://docs.astral.sh/uv/) to manage its Python environments."
  printf "Install it now with its official installer (https://astral.sh/uv/install.sh)? [Y/n] "
  read -r answer
  case "$answer" in [nN]*) echo "Install uv, then run ./setup/install.sh again."; exit 1;; esac
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi
# --inexact: never removes what an earlier, fuller install added.
case " $* " in *" --check "*) ;; *) uv sync --inexact;; esac
exec uv run --inexact python -m setup.install "$@"
