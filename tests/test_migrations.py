"""Where her memory lives: data/memory under the root (offline, temporary folders)."""

from hearthside import config as data_paths


def test_memory_sits_under_data_memory(tmp_path):
    root = data_paths.memory_root(tmp_path)
    assert root == tmp_path / "data" / "memory"
    assert root.is_dir()


def test_an_old_memory_folder_is_left_alone(tmp_path):
    profile = tmp_path / "memory_f" / "live"
    profile.mkdir(parents=True)
    (profile / "state.json").write_text("{}", encoding="utf-8")
    root = data_paths.memory_root(tmp_path)
    assert root == tmp_path / "data" / "memory"
    assert not (root / "live" / "state.json").exists()
    assert (profile / "state.json").is_file()
