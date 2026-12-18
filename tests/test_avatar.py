import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.avatar import resolve
from hearthside.content import Content, EmotionSet

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"


def live2d(expressions=("exp_happy", "F02"), motions=None, lipsync=True, drop=()) -> dict[str, bytes]:
    """A minimal Cubism 3 model folder: the files the engine checks, not a drawable model."""
    motions = {"Idle": ["idle_01"], "Tap": ["surprised_jump"]} if motions is None else motions
    refs = {
        "Moc": "m.moc3", "Textures": ["m.2048/texture_00.png"], "Physics": "m.physics3.json",
        "Expressions": [{"Name": n, "File": f"exp/{n}.exp3.json"} for n in expressions],
        "Motions": {g: [{"File": f"motions/{f}.motion3.json"} for f in files] for g, files in motions.items()},
    }
    model = {"Version": 3, "FileReferences": refs,
             "Groups": [{"Target": "Parameter", "Name": "LipSync", "Ids": ["ParamMouthOpenY"]}] if lipsync else []}
    files = {"m.model3.json": json.dumps(model).encode(), "m.moc3": b"MOC3", "m.2048/texture_00.png": b"png",
             "m.physics3.json": b"{}"}
    files |= {f"exp/{n}.exp3.json": b"{}" for n in expressions}
    files |= {f"motions/{f}.motion3.json": b"{}" for fs in motions.values() for f in fs}
    return {k: v for k, v in files.items() if k not in drop}


def zipped(files: dict[str, bytes], folder: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(folder + name, data)
    return buf.getvalue()


@pytest.fixture
def content(tmp_path):
    return Content(tmp_path / "content")


@pytest.fixture
def client(content, tmp_path):
    return TestClient(create_app(content, PORT, tmp_path / "data"), base_url=SAME)


def emotions(content) -> EmotionSet:
    return content.get("emotions")


# --- mapping ------------------------------------------------------------------

def test_mapping_matches_names_then_completes_from_the_register(content):
    m = resolve(["exp_happy", "F02", "Angry"], {}, emotions(content))
    assert m["joy"] == {"name": "exp_happy", "from": "auto"}  # the content hint "happy"
    assert m["annoyance"] == {"name": "Angry", "from": "auto"}
    # pride has nothing of its own: the first emotion of its register ("bright") that has one
    assert m["pride"] == {"name": "exp_happy", "from": "register:joy"}
    assert m["worry"] == {"name": "Angry", "from": "register:annoyance"}  # register "low"
    assert m["neutral"]["from"] == "none"  # "calm" has nothing at all


def test_manual_correction_wins_and_an_empty_one_means_none(content):
    m = resolve(["exp_happy", "F02"], {"joy": "F02", "pride": "", "tired": "gone"}, emotions(content))
    assert m["joy"] == {"name": "F02", "from": "manual"}
    assert m["pride"] == {"name": None, "from": "manual"}
    assert m["tired"]["from"] != "manual"  # a name the model lacks is ignored


def test_motions_match_on_the_file_name(content):
    m = resolve(["Idle:0", "Tap:0"], {}, emotions(content), {"Idle:0": "idle_01", "Tap:0": "surprised_jump"})
    assert m["surprise"] == {"name": "Tap:0", "from": "auto"}


# --- import -------------------------------------------------------------------

def test_complete_model_imports_and_is_served(client, content):
    r = client.post("/api/avatars/import", params={"name": "Mira.zip"}, content=zipped(live2d(), "Mira/"))
    assert r.status_code == 200 and r.json()["id"] == "mira"
    info = client.get("/api/avatars/mira").json()
    assert info["name"] == "Mira" and info["model"].startswith("/api/avatars/mira/files/m.model3.json")
    assert info["expressions"] == ["exp_happy", "F02"] and info["idle"] == "Idle" and info["lipsync"]
    assert info["mapping"]["expressions"]["joy"]["name"] == "exp_happy"
    assert client.get("/api/avatars/mira/files/m.2048/texture_00.png").content == b"png"
    assert client.get("/api/avatars/mira/files/..%2F..%2F..%2Fdata%2Fsettings.json").status_code == 404


def test_incomplete_model_imports_with_warnings_and_completion(client, content):
    files = live2d(expressions=(), motions={"Tap": ["wave"]}, lipsync=False, drop=("m.physics3.json",))
    r = client.post("/api/avatars/import", params={"name": "bare.zip"}, content=zipped(files))
    assert r.status_code == 200
    fields = {i["field"]: i["level"] for i in r.json()["issues"]}
    assert fields == {"model.FileReferences.Physics": "warning", "model.FileReferences.Expressions": "warning",
                      "model.FileReferences.Motions": "warning", "model.Groups": "warning"}
    info = client.get("/api/avatars/bare").json()
    assert info["expressions"] == [] and info["idle"] is None
    assert info["faces"]["joy"]["smile"] == 1  # no expression: the scene draws the face from content/emotions
    assert content.get("avatars", "bare").name == "bare"


@pytest.mark.parametrize("upload, problem", [
    (b"not a zip", "not a zip file"),
    (zipped({"readme.txt": b"hi"}), "no .model3.json"),
    (zipped({"model.json": b"{}", "m.moc": b"x"}), "Cubism 2"),
    (zipped({"../evil.model3.json": b"{}"}), "unsafe path"),
    (zipped(live2d(drop=("m.moc3",))), ".moc3 file is missing"),
    (zipped(live2d(drop=("m.2048/texture_00.png",))), "texture file missing"),
    (zipped({**live2d(), "m.model3.json": b"{broken"}), "not a readable JSON"),
])
def test_invalid_model_is_refused_and_nothing_is_written(client, content, upload, problem):
    r = client.post("/api/avatars/import", params={"name": "bad.zip"}, content=upload)
    assert r.status_code == 422
    assert any(problem in e["message"] for e in r.json()["errors"]), r.json()
    assert sorted(p.name for p in (content.content_dir / "avatars").iterdir()) == ["default.json"]
    assert client.get("/health").status_code == 200


def test_invalid_model_on_disk_falls_back_and_names_the_field(client, content):
    client.post("/api/avatars/import", params={"name": "mira.zip"}, content=zipped(live2d()))
    client.put("/api/settings", json={"avatar": "mira"})
    (content.content_dir / "avatars" / "mira" / "m.moc3").unlink()
    content.reload()
    [issue] = [i for i in content.issues if i.level == "error"]
    assert issue.file.endswith("avatars/mira.json") and issue.field == "model.FileReferences.Moc"
    active = client.get("/api/avatar").json()
    assert active["id"] == "default" and active["model"] == ""


def test_replace_needs_consent_and_delete_removes_everything(client, content):
    client.post("/api/avatars/import", params={"name": "mira.zip"}, content=zipped(live2d()))
    again = zipped(live2d(expressions=("smile",)))
    assert client.post("/api/avatars/import", params={"name": "mira.zip"}, content=again).status_code == 409
    assert client.post("/api/avatars/import", params={"name": "mira.zip", "overwrite": 1}, content=again).status_code == 200
    assert client.get("/api/avatars/mira").json()["expressions"] == ["smile"]
    assert not (content.content_dir / "avatars" / "mira" / "exp" / "exp_happy.exp3.json").exists()  # old model gone
    assert client.delete("/api/avatars/mira").json() == {"removed": True}
    assert not (content.content_dir / "avatars" / "mira").exists()
    assert client.delete("/api/avatars/.hidden").json() == {"removed": False}


def test_manual_mapping_is_saved_in_the_avatar_file(client, content):
    client.post("/api/avatars/import", params={"name": "mira.zip"}, content=zipped(live2d()))
    r = client.put("/api/avatars/mira/mapping", json={"expressions": {"joy": "F02"}, "motions": {"joy": "Tap:0"}})
    assert r.json()["mapping"]["expressions"]["joy"] == {"name": "F02", "from": "manual"}
    saved = json.loads((content.content_dir / "avatars" / "mira.json").read_text())
    assert saved["expressions"] == {"joy": "F02"} and saved["model"] == "m.model3.json"
    assert client.put("/api/avatars/mira/mapping", json={"expressions": {"Bad Id": "F02"}}).status_code == 422
    assert client.put("/api/avatars/default/mapping", json={}).status_code == 200  # the seeded file is the user's
    assert client.put("/api/avatars/nope/mapping", json={}).status_code == 404


# --- hot switch ---------------------------------------------------------------

def test_switching_avatar_while_running_tells_the_page(client, content):
    for name in ("a.zip", "b.zip"):
        client.post("/api/avatars/import", params={"name": name}, content=zipped(live2d()))
    queue = client.app.state.chat.reminders.subscribe()
    client.put("/api/settings", json={"avatar": "a"})
    assert client.get("/api/avatar").json()["id"] == "a"
    client.put("/api/settings", json={"avatar": "b"})
    assert client.get("/api/avatar").json()["id"] == "b"
    assert queue.get_nowait() == {"type": "avatar"}
    client.delete("/api/avatars/b")  # the active one: the scene falls back, nothing breaks
    assert client.get("/api/avatar").json()["id"] == "default"
    assert set(client.get("/api/settings").json()["avatars"]) == {"default", "a"}


def test_live2d_core_is_supplied_by_the_user(client):
    client.post("/api/avatars/import", params={"name": "a.zip"}, content=zipped(live2d()))
    client.put("/api/settings", json={"avatar": "a"})
    assert client.get("/api/avatar").json()["runtime"] is False
    assert client.get("/api/live2d/core").status_code == 404
    assert client.put("/api/live2d/core", content=b"alert(1)").status_code == 422
    assert client.put("/api/live2d/core", content=b"var Live2DCubismCore;").status_code == 200
    assert client.get("/api/avatar").json()["runtime"] is True
    assert client.get("/api/live2d/core").content == b"var Live2DCubismCore;"


def test_scene_background_is_saved_in_the_active_style(client, content):
    r = client.put("/api/style/background", params={"name": "sky.webp"}, content=b"RIFF....WEBP")
    assert r.status_code == 200 and r.json()["background_image"]
    assert (content.content_dir / "styles" / "default" / "background.webp").read_bytes() == b"RIFF....WEBP"
    assert client.get(r.json()["background_image"]).content == b"RIFF....WEBP"
    assert client.put("/api/style/background", params={"name": "x.svg"}, content=b"<svg/>").status_code == 422
    assert client.delete("/api/style/background").json()["background_image"] == ""
