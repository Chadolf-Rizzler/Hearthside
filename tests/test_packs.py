import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.content import Content

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"


def client_for(root):
    content = Content(root / "content")
    return content, TestClient(create_app(content, PORT, root / "data"), base_url=SAME)


def make_zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def post(client, data: bytes, overwrite=False):
    return client.post(f"/api/packs/import{'?overwrite=1' if overwrite else ''}", content=data,
                       headers={"content-type": "application/zip"})


def test_export_then_import_into_another_install(tmp_path):
    content, client = client_for(tmp_path / "a")
    avatars = content.content_dir / "avatars"
    (avatars / "luna.json").write_text(json.dumps({"name": "Luna", "type": "live2d", "model": "luna.model3.json"}))
    (avatars / "luna").mkdir()
    (avatars / "luna" / "luna.model3.json").write_text(json.dumps({"FileReferences": {"Moc": "luna.moc3", "Textures": ["tex.png"]}}))
    (avatars / "luna" / "luna.moc3").write_bytes(b"MOC3")
    (avatars / "luna" / "tex.png").write_bytes(b"png")
    (avatars / "luna" / ".DS_Store").write_bytes(b"x")  # files import would refuse are left out
    (avatars / "luna" / "notes.lab").write_text("x")
    (content.content_dir / "personalities" / "kai.md").write_text("---\nname: Kai\n---\nCalm.")
    content.reload()
    r = client.get("/api/packs/export", params={"name": "luna pack", "item": ["avatars/luna", "personalities/kai"]})
    assert r.status_code == 200 and 'filename="luna_pack.zip"' in r.headers["content-disposition"]
    names = set(zipfile.ZipFile(io.BytesIO(r.content)).namelist())
    assert names == {"pack.json", "avatars/luna.json", "avatars/luna/luna.model3.json", "avatars/luna/luna.moc3", "avatars/luna/tex.png", "personalities/kai.md"}

    other, client2 = client_for(tmp_path / "b")
    result = post(client2, r.content).json()
    assert result["imported"] == ["avatars/luna.json", "personalities/kai.md"]
    assert other.get("avatars", "luna").name == "Luna" and not [i for i in other.issues if i.level == "error"]
    assert (other.content_dir / "avatars" / "luna" / "tex.png").read_bytes() == b"png"


def test_existing_files_are_only_replaced_on_request(tmp_path):
    content, client = client_for(tmp_path)
    target = content.content_dir / "personalities" / "default.md"
    original = target.read_text()
    pack = make_zip({"personalities/default.md": "---\nname: New\n---\nNew text."})
    r = post(client, pack)
    assert r.status_code == 409 and r.json()["conflicts"] == ["personalities/default.md"]
    assert target.read_text() == original
    assert post(client, pack, overwrite=True).json()["replaced"] == ["personalities/default.md"]
    assert content.get("personalities", "default").name == "New"


@pytest.mark.parametrize("name", [
    "../evil.json", "avatars/../../evil.json", "/etc/passwd", "avatars/.hidden.json", "scripts/x.json",
    "avatars/luna/run.sh", "avatars/x.md", "avatars\\..\\x.json",
])
def test_unsafe_or_unknown_entries_reject_the_whole_pack(tmp_path, name):
    content, client = client_for(tmp_path)
    before = sorted(p for p in tmp_path.rglob("*"))
    r = post(client, make_zip({"personalities/ok.md": "---\nname: Ok\n---\nFine.", name: "{}"}))
    assert r.status_code == 422 and r.json()["errors"][0]["file"] == name
    assert sorted(p for p in tmp_path.rglob("*")) == before  # nothing written


def test_invalid_item_rejects_the_pack_with_file_and_field(tmp_path):
    content, client = client_for(tmp_path)
    r = post(client, make_zip({"avatars/bad.json": json.dumps({"name": "B", "type": "gif"}), "personalities/ok.md": "---\nname: Ok\n---\nFine."}))
    assert r.status_code == 422
    assert [(e["file"], e["field"]) for e in r.json()["errors"]] == [("avatars/bad.json", "type")]
    assert not (content.content_dir / "personalities" / "ok.md").exists()


def test_not_a_zip(tmp_path):
    _, client = client_for(tmp_path)
    assert post(client, b"hello").status_code == 422


def test_oversized_entry_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("hearthside.packs.MAX_ENTRY", 10)
    _, client = client_for(tmp_path)
    r = post(client, make_zip({"personalities/big.md": "x" * 100}))
    assert r.status_code == 422 and r.json()["errors"][0]["message"] == "too large"


def test_cross_site_import_is_refused(tmp_path):
    _, client = client_for(tmp_path)
    r = client.post("/api/packs/import", content=make_zip({"personalities/x.md": "x"}), headers={"origin": "http://evil.example"})
    assert r.status_code == 403
