"""One HEARTHSIDE_ prefix: no other name is read (offline)."""
from hearthside import config as env


def test_new_name_is_read(monkeypatch):
    monkeypatch.setenv("HEARTHSIDE_TTS_URL", "http://new")
    assert env.get("TTS_URL", "fallback") == "http://new"


def test_only_the_hearthside_prefix_is_read(monkeypatch):
    monkeypatch.delenv("HEARTHSIDE_TTS_URL", raising=False)
    monkeypatch.delenv("HEARTHSIDE_PORT", raising=False)
    monkeypatch.delenv("HEARTHSIDE_YUMEHA_PORT", raising=False)
    monkeypatch.setenv("OTHERAPP_TTS_URL", "http://old")
    monkeypatch.setenv("HEARTHSIDE_YUMEHA_PORT", "53000")
    monkeypatch.setenv("YUMEHA_PORT", "53000")
    assert env.get("TTS_URL", "fallback") == "fallback"
    assert env.get("PORT", "0") == "0"


def test_missing_name_gets_the_default(monkeypatch):
    monkeypatch.delenv("HEARTHSIDE_TTS_URL", raising=False)
    monkeypatch.delenv("OTHERAPP_TTS_URL", raising=False)
    assert env.get("TTS_URL", "fallback") == "fallback"
