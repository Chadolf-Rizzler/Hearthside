"""The two documented Live2D layouts (files directly in data/model/, or one folder per model) resolve through the
same routes, nothing escapes the model folder, and the missing-model message says where the files go."""
import ast
import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from hearthside.paths import is_asset_metadata
from web.avatar import asset_response, model_response, versioned_reference
from tests._gateway_sources import SOURCE

ROOT = Path(__file__).resolve().parents[1]
WANTED = {"_AVATAR_STAGE_KEYS", "_avatar_stage_config", "_avatar_dir", "_avatar_model3", "_avatar_banks_doc",
          "avatar_models", "_avatar_document", "avatar_file", "_avatar_motion_entries", "avatar_motions"}


class _VoiceAdapter:
    V2_KEYS = ["casual_happy", "polite_neutral"]


def _namespace(models_dir: Path) -> dict:
    """The gateway's avatar code, lifted by AST so the speech/GPU stack is never imported."""
    source = SOURCE.read_text(encoding="utf-8")
    namespace = dict(Path=Path, json=json, asyncio=asyncio, Request=Request, HTTPException=HTTPException,
                     logger=logging.getLogger(__name__), AVATAR_MODELS_DIR=models_dir, quote=quote, Optional=Optional,
                     is_asset_metadata=is_asset_metadata,
                     voice_adapter=_VoiceAdapter, asset_response=asset_response, model_response=model_response,
                     versioned_reference=versioned_reference)
    for node in ast.parse(source).body:
        names = set()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        if names & WANTED:
            exec(ast.get_source_segment(source, node), namespace)
    assert WANTED <= set(namespace), WANTED - set(namespace)
    return namespace


def _app(models_dir: Path):
    ns = _namespace(models_dir)

    async def registry(request):
        return JSONResponse(await ns["avatar_models"]())

    async def file(request):
        return await ns["avatar_file"](**request.path_params, request=request)

    async def motions(request):
        return JSONResponse(await ns["avatar_motions"](**request.path_params))

    return Starlette(routes=[
        Route("/api/avatar/models", registry),
        Route("/avatar_models/{model_id}/{file_path:path}", file),
        Route("/api/avatar/models/{model_id}/motions", motions)])


def _write_model(folder: Path, stem: str = "Monika") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stem}.model3.json").write_text(json.dumps({"FileReferences": {
        "Moc": f"{stem}.moc3", "Textures": ["textures/texture_00.png"],
        "Physics": f"{stem}.physics3.json",
        "Motions": {"Idle": [{"File": "motions/idle.motion3.json"}]}}}), encoding="utf-8")
    (folder / f"{stem}.moc3").write_bytes(b"moc3")
    (folder / f"{stem}.physics3.json").write_text("{}", encoding="utf-8")
    (folder / "textures").mkdir(exist_ok=True)
    (folder / "textures" / "texture_00.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (folder / "motions").mkdir(exist_ok=True)
    (folder / "motions" / "idle.motion3.json").write_text("{}", encoding="utf-8")


def _assert_assets_served(client, model: dict) -> None:
    """The model3.json advertises versioned textures, motions and physics; they all answer with their type."""
    manifest = client.get(model["model3_url"])
    assert manifest.status_code == 200, model["model3_url"]
    assert manifest.headers["cache-control"] == "private, no-cache"
    refs = manifest.json()["FileReferences"]
    for key, media in (("Textures", "image/png"), ("Physics", "application/json"),
                       ("Motions", "application/json")):
        reference = refs[key][0] if key == "Textures" else refs[key]
        if key == "Motions":
            reference = refs["Motions"]["Idle"][0]["File"]
        assert "?v=" in reference, (key, reference)
        response = client.get(model["assets_prefix"] + reference)
        assert response.status_code == 200, (key, reference)
        assert response.headers["content-type"].split(";")[0] == media
        assert response.headers["cache-control"] == "private, max-age=31536000, immutable"


def test_a_model_whose_files_sit_directly_in_data_model_resolves(tmp_path):
    """The documented layout: data/model/Monika.model3.json (no extra folder). The registry used to advertise
    /avatar_models/model/Monika.model3.json, which the file route looked up in data/model/model/ and 404ed."""
    models = tmp_path / "model"
    _write_model(models)
    client = TestClient(_app(models))
    listed = client.get("/api/avatar/models").json()["models"]
    assert [m["id"] for m in listed] == ["model"]
    assert listed[0]["model3_url"] == "/avatar_models/model/Monika.model3.json"
    _assert_assets_served(client, listed[0])


def test_a_model_in_a_subfolder_resolves(tmp_path):
    """The other layout: data/model/Monika/Monika.model3.json."""
    models = tmp_path / "model"
    _write_model(models / "Monika")
    client = TestClient(_app(models))
    listed = client.get("/api/avatar/models").json()["models"]
    assert [m["id"] for m in listed] == ["Monika"]
    assert listed[0]["model3_url"] == "/avatar_models/Monika/Monika.model3.json"
    _assert_assets_served(client, listed[0])


def test_no_path_escapes_the_model_folder(tmp_path):
    models = tmp_path / "model"
    _write_model(models)
    (tmp_path / "private.txt").write_text("private", encoding="utf-8")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        os.symlink(tmp_path / "private.txt", models / "leak.txt")
        os.symlink(tmp_path / "outside", models / "leak")
        links = True
    except (OSError, NotImplementedError):
        links = False
    client = TestClient(_app(models))
    assert client.get("/avatar_models/model/%2e%2e/private.txt").status_code == 403
    assert client.get("/avatar_models/model/%2Fetc%2Fpasswd").status_code == 403
    assert client.get("/avatar_models/%2e%2e/private.txt").status_code == 400
    # an absolute model id can only be written with a leading slash, which the route never matches
    assert client.get("/avatar_models/%2Fetc/private.txt").status_code in (400, 404)
    if links:
        assert client.get("/avatar_models/model/leak.txt").status_code == 403
        assert client.get("/avatar_models/model/leak/secret.txt").status_code == 403


def test_macos_zip_metadata_is_not_taken_for_the_model(tmp_path):
    """A model copied from a Finder ZIP carries ._ AppleDouble files and a __MACOSX folder. They must be ignored:
    the old discovery sorted ._Monika.model3.json first and served its bytes as the model."""
    models = tmp_path / "model"
    _write_model(models)
    (models / "._Monika.model3.json").write_bytes(b"\x00\x05\x16\x07not json")
    (models / "__MACOSX" / "Monika").mkdir(parents=True)
    (models / "__MACOSX" / "Monika" / "._Monika.model3.json").write_bytes(b"not json")
    (models / "__MACOSX" / "Monika" / "casual_happy.0.motion3.json").write_text("{}", encoding="utf-8")
    client = TestClient(_app(models))
    listed = client.get("/api/avatar/models").json()["models"]
    assert [m["id"] for m in listed] == ["model"]                 # __MACOSX is not a model she can wear
    manifest = client.get(listed[0]["model3_url"])
    assert manifest.status_code == 200
    assert "FileReferences" in manifest.json()                     # ._Monika.model3.json is not served as the model
    motions = client.get(listed[0]["motions_url"]).json()
    assert motions and all("__MACOSX" not in m["path"] and "/._" not in m["path"] for m in motions), motions


def test_macos_metadata_is_not_injected_as_a_motion_or_expression(tmp_path):
    models = tmp_path / "model"
    models.mkdir()
    (models / "Monika.model3.json").write_text('{"FileReferences": {}}', encoding="utf-8")
    (models / "idle.motion3.json").write_text("{}", encoding="utf-8")
    (models / "smile.exp3.json").write_text("{}", encoding="utf-8")
    (models / "__MACOSX").mkdir()
    (models / "__MACOSX" / "._idle.motion3.json").write_text("{}", encoding="utf-8")
    (models / "__MACOSX" / "._smile.exp3.json").write_text("{}", encoding="utf-8")
    client = TestClient(_app(models))
    listed = client.get("/api/avatar/models").json()["models"]
    refs = client.get(listed[0]["model3_url"]).json()["FileReferences"]
    files = [m["File"] for m in refs["Motions"]["Idle"]] + [e["File"] for e in refs.get("Expressions", [])]
    assert files and all("__MACOSX" not in f for f in files), files


def test_the_check_does_not_report_macos_metadata_as_the_model(tmp_path, monkeypatch):
    from hearthside import config as state
    from hearthside import service

    models = tmp_path / "model"
    _write_model(models)
    (models / "._AAA.model3.json").write_text("not json", encoding="utf-8")   # sorts before Monika
    (models / "__MACOSX").mkdir()
    (models / "__MACOSX" / "._Other.model3.json").write_text("not json", encoding="utf-8")
    (models / "__MACOSX" / "junk.motion3.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(state, "AVATAR_MODELS", models)
    level, detail = service.live2d_models()
    assert level == "ok"
    assert "Monika.model3.json" in detail and "1 motions" in detail, detail


def test_the_missing_model_message_says_where_the_files_go(tmp_path, monkeypatch):
    """`./hearthside.sh check` and the page name the folder and the expected file, in every language."""
    from hearthside import config as state
    from hearthside import service

    monkeypatch.setattr(state, "AVATAR_MODELS", tmp_path / "model")
    level, detail = service.live2d_models()
    assert level == "err"
    assert "data/model/" in detail and ".model3.json" in detail, detail

    keys = ("use.stage.no_model_1", "use.stage.no_model_2", "use.stage.no_model_3", "use.stage.no_model_4",
            "use.avatar.reload")
    for language in ("en", "fr", "ja", "ko"):
        table = json.loads((ROOT / "web" / "static" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        text = " ".join(table[key] for key in keys)
        assert "data/model/" in text, language
        assert ".model3.json" in text, language
