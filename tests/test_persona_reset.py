"""Settings → Her persona: the shipped files replace the personal copy (brain/persona_default/ → brain/persona/).
Offline."""
from pathlib import Path
from types import SimpleNamespace

import pytest

import brain.persona as persona

ROOT = Path(__file__).resolve().parents[1]


class _Request:
    """The brain's own request: the gateway forwards server-to-server, without an Origin header."""

    def __init__(self, headers=None):
        # the gateway adds the action header; a browser page carries an Origin and cannot call the brain itself
        self.headers = {"X-Hearthside-Action": "persona-reset", **(headers or {})}
        self.is_json = True

    @staticmethod
    def get_json(silent=False):
        return {}


def _ctx(root, request=None):
    return SimpleNamespace(app=None, request=request or _Request(), jsonify=lambda payload: payload,
                           root=root, template_reloaders={}, run_template_check=None, template_check={})


def _write_shipped(root):
    shipped = root / "brain" / "persona_default"
    (shipped / "shared").mkdir(parents=True)
    for name in ("deep.txt", "surface.txt", "thinking.txt"):
        (shipped / name).write_text(f"default {name}", encoding="utf-8")
    (shipped / "shared" / "emotion_vocab.txt").write_text("polite: neutral", encoding="utf-8")
    return shipped


def test_the_shipped_files_replace_the_personal_copy(tmp_path, monkeypatch):
    shipped = _write_shipped(tmp_path)
    personal = tmp_path / "brain" / "persona"
    (personal / "shared").mkdir(parents=True)
    (personal / "deep.txt").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(persona, "BRAIN_DIR", personal)
    monkeypatch.setattr(persona, "SHIPPED_DIR", shipped)
    reloaded, checked = [], []
    ctx = _ctx(tmp_path)
    ctx.template_reloaders = {name: (lambda n=name: reloaded.append(n)) for name in persona.TARGETS}
    ctx.run_template_check = lambda: checked.append(True)

    answer = persona._Persona(ctx).persona_reset()

    assert answer["ok"] is True
    assert (personal / "deep.txt").read_text(encoding="utf-8") == "default deep.txt"
    assert (personal / "shared" / "emotion_vocab.txt").read_text(encoding="utf-8") == "polite: neutral"
    assert sorted(answer["files"]) == ["deep.txt", "shared/emotion_vocab.txt", "surface.txt", "thinking.txt"]
    assert sorted(reloaded) == ["deep", "surface", "thinking"] and checked == [True]


def test_a_missing_default_is_refused_and_nothing_is_written(tmp_path, monkeypatch):
    personal = tmp_path / "brain" / "persona"
    personal.mkdir(parents=True)
    (personal / "deep.txt").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(persona, "BRAIN_DIR", personal)
    monkeypatch.setattr(persona, "SHIPPED_DIR", tmp_path / "brain" / "persona_default")

    with pytest.raises(ValueError):
        persona._Persona(_ctx(tmp_path)).persona_reset()

    assert (personal / "deep.txt").read_text(encoding="utf-8") == "mine"


def test_another_page_cannot_reset_it(tmp_path, monkeypatch):
    monkeypatch.setattr(persona, "BRAIN_DIR", tmp_path / "brain" / "persona")
    monkeypatch.setattr(persona, "SHIPPED_DIR", _write_shipped(tmp_path))

    with pytest.raises(PermissionError):
        persona._Persona(_ctx(tmp_path, _Request({"Origin": "http://elsewhere"}))).persona_reset()
