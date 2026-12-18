import json
import os

import pytest

from hearthside.content import CATEGORIES, DEFAULTS_DIR, Content, load_dir


@pytest.fixture
def content(tmp_path):
    return Content(tmp_path / "content")


def errors_for(content, name):
    return [i for i in content.issues if i.file.endswith(name)]


def test_shipped_defaults_are_valid_and_complete():
    for c, (_, _, fallback) in CATEGORIES.items():
        items, issues = load_dir(DEFAULTS_DIR, c)
        assert issues == [], issues
        assert fallback in items


def test_first_launch_seeds_every_category(content):
    for c in CATEGORIES:
        assert (content.content_dir / c).is_dir()
    assert content.issues == []


def test_valid_file_is_loaded(content):
    (content.content_dir / "emotions" / "calm.json").write_text(json.dumps({"emotions": [{"id": "serene"}]}))
    content.reload()
    assert content.issues == []
    assert content.get("emotions", "calm").emotions[0].id == "serene"


def test_invalid_json_names_file_and_position_and_falls_back(content):
    path = content.content_dir / "emotions" / "default.json"
    path.write_text('{"emotions": [')
    content.reload()
    [issue] = errors_for(content, "emotions/default.json")
    assert issue.field.startswith("(line 1")
    assert content.get("emotions", "default").emotions[0].id == "neutral"  # built-in default


def test_schema_error_names_field(content):
    path = content.content_dir / "styles" / "default.json"
    path.write_text(json.dumps({"name": "x", "colours": {}}))
    content.reload()
    [issue] = errors_for(content, "styles/default.json")
    assert (issue.field, issue.level) == ("colours", "error")


def test_cross_reference_error(content):
    (content.content_dir / "emotions" / "mine.json").write_text(
        json.dumps({"emotions": [{"id": "joy"}], "registers": {"soft": ["calm"]}}))
    content.reload()
    [issue] = errors_for(content, "emotions/mine.json")
    assert "registers.soft.0: unknown emotion 'calm'" in issue.message
    assert content.get("emotions", "mine") is content.get("emotions", "default")


def test_error_message_does_not_echo_file_values(content):
    (content.content_dir / "voices" / "v.json").write_text(json.dumps({"name": "x", "reference": ["sk-secret-123"]}))
    content.reload()
    assert "sk-secret-123" not in repr(content.issue_list())


def test_missing_file_and_unknown_id_fall_back(content):
    os.remove(content.content_dir / "personalities" / "default.md")
    content.reload()
    assert content.issues == []
    assert content.get("personalities", "default").name == "Companion"
    assert content.get("personalities", "nobody").name == "Companion"
    assert content.get("languages", "xx").name == "English"


def test_markdown_personality(content):
    p = content.content_dir / "personalities"
    (p / "ember.md").write_text("---\nname: Ember\n---\nWarm and curious.\n")
    (p / "noname.md").write_text("Just text.")
    (p / "broken.md").write_text("---\nname Ember\n---\nText")
    content.reload()
    assert content.get("personalities", "ember").text == "Warm and curious."
    assert [i.field for i in errors_for(content, "noname.md")] == ["name"]
    assert [i.field for i in errors_for(content, "broken.md")] == ["(front matter, line 2)"]


def test_incomplete_language_is_reported_and_filled_from_english(content):
    (content.content_dir / "languages" / "de.json").write_text(json.dumps(
        {"name": "Deutsch", "ui": {"nav.home": "Start"}, "speech": {"instructions": "Sprich Deutsch."}}))
    content.reload()
    [issue] = errors_for(content, "languages/de.json")
    assert issue.level == "warning" and "settings.title" in issue.message
    de = content.get("languages", "de")
    assert de.ui["nav.home"] == "Start" and de.ui["settings.title"] == "Settings"


def test_hot_reload_detects_change_add_and_delete(content):
    assert content.check() is False
    path = content.content_dir / "styles" / "default.json"
    path.write_text(json.dumps({"name": "Changed style"}))
    assert content.check() is True
    assert content.get("styles", "default").name == "Changed style"
    assert content.check() is False
    new = content.content_dir / "styles" / "night.json"
    new.write_text(json.dumps({"name": "Night"}))
    assert content.check() is True and content.get("styles", "night").name == "Night"
    new.unlink()
    assert content.check() is True and content.get("styles", "night").name == "Changed style"


def test_deleted_category_folder_is_reseeded(tmp_path):
    Content(tmp_path / "c")
    for f in (tmp_path / "c" / "voices").iterdir():
        f.unlink()
    (tmp_path / "c" / "voices").rmdir()
    assert (Content(tmp_path / "c").content_dir / "voices" / "default.json").exists()
