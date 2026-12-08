"""The launcher's modules as one namespace (what hearthside/__main__.py used to be): `launch.<name>` finds the name in whichever
module defines it, and setting one (monkeypatch) sets it there."""
import importlib

_MODULES = ("hearthside.__main__", "hearthside.launcher", "hearthside.preflight", "hearthside.service",
            "hearthside.processes", "hearthside.console", "hearthside.config")


class _Launch:
    def _owner(self, name):
        for module in _MODULES:
            loaded = importlib.import_module(module)
            if name in vars(loaded):
                return loaded
        raise AttributeError(name)

    def __getattr__(self, name):
        return getattr(self._owner(name), name)

    def __setattr__(self, name, value):
        setattr(self._owner(name), name, value)


launch = _Launch()


def settings_path(root):
    """<root>/config/settings.json, with its folder made."""
    from pathlib import Path
    path = Path(root) / "config" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class Namespace:
    """Several modules as one namespace: `ns.<name>` finds the name in whichever defines it; setting one sets it there."""

    def __init__(self, *modules):
        object.__setattr__(self, "_modules", modules)

    def _owner(self, name):
        for module in self._modules:
            loaded = importlib.import_module(module)
            if name in vars(loaded):
                return loaded
        raise AttributeError(name)

    def __getattr__(self, name):
        return getattr(self._owner(name), name)

    def __setattr__(self, name, value):
        setattr(self._owner(name), name, value)


voice_install = Namespace("scripts.install_voice")
