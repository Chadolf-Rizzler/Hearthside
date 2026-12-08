"""Where her memory lives: data/memory under the root (offline, temporary folders)."""

from hearthside import config as data_paths


def test_memory_sits_under_data_memory(tmp_path):
    root = data_paths.memory_root(tmp_path)
    assert root == tmp_path / "data" / "memory"
    assert root.is_dir()
