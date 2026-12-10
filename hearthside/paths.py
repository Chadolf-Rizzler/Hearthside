"""Where everything lives: one root, with config/settings.json (0600) and the git-ignored data/ folder under it."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CONFIG_DIR = ROOT / "config"

DATA_DIR = ROOT / "data"
MEMORY_DIR = DATA_DIR / "memory"
HISTORY_DIR = DATA_DIR / "history"
LOGS_DIR = DATA_DIR / "logs"
MODELS_DIR = DATA_DIR / "model"        # her Live2D model: its own files, directly in it
AVATAR_MODELS_DIR = MODELS_DIR         # what the registry reads: this folder first, then any model folder inside
VOICES_DIR = DATA_DIR / "voice"        # her voice pack: character.json and references/, directly in it
SFX_DIR = DATA_DIR / "sfx"

def is_asset_metadata(path: Path) -> bool:
    """macOS metadata that sits next to a model copied from a Finder ZIP: ._ AppleDouble files and __MACOSX."""
    return path.name.startswith("._") or "__MACOSX" in path.parts


WEB_DIR = ROOT / "web" / "static"
PERSONA_DIR = ROOT / "brain" / "persona"
PERSONA_DEFAULT_DIR = ROOT / "brain" / "persona_default"
VENDOR_DIR = ROOT / "vendor"
ENVS_DIR = ROOT / "envs"
TTS_VENV_DIR = ENVS_DIR / "tts"
