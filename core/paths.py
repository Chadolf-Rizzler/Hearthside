"""Where Hearthside lives: fixed, so every entry point (the app, the launcher, the installer) agrees."""

from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PORT = 4228
DATA_DIR = PROJECT / "data"
CONTENT_DIR = PROJECT / "user-content"
