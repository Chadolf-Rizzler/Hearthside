"""Browser caching for local avatar assets; no model bytes are kept in server memory."""


import asyncio
import hashlib
import json
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit, quote

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse, Response

from voice import adapter as voice_adapter
from hearthside.config import logger
from hearthside.paths import AVATAR_MODELS_DIR, is_asset_metadata


def _identity(stat):
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino


@lru_cache(maxsize=2048)
def _digest(path, identity):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if _identity(path.stat()) != identity:
        raise OSError("Avatar asset changed while hashing")
    return digest.hexdigest()


def _asset_info(path):
    stat = path.stat()
    return stat, _digest(path, _identity(stat))


def versioned_reference(reference, parent, model_dir):
    """Stamp local references only, preserving existing query parameters and fragments."""
    if not isinstance(reference, str) or not reference:
        return reference
    parts = urlsplit(reference)
    if parts.scheme or parts.netloc or parts.path.startswith("/"):
        return reference
    try:
        target = (parent / unquote(parts.path)).resolve()
        if model_dir.resolve() not in target.parents:
            return reference
        _, version = _asset_info(target)
    except (OSError, ValueError):
        return reference
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "v"]
    query.append(("v", version))
    return urlunsplit(parts._replace(query=urlencode(query)))


def _not_modified(request, response):
    # If-None-Match takes precedence, including when it does NOT match.
    tags = request.headers.get("if-none-match")
    if tags is not None:
        return any(tag.strip() == "*" or tag.strip().removeprefix("W/") == response.headers["etag"]
                   for tag in tags.split(","))
    since = request.headers.get("if-modified-since")
    modified = response.headers.get("last-modified")
    if since and modified:
        try:
            return parsedate_to_datetime(since) >= parsedate_to_datetime(modified)
        except (TypeError, ValueError, OverflowError):
            pass
    return False


def _conditional(request, response):
    if _not_modified(request, response):
        return Response(status_code=304, headers={key: value for key, value in response.headers.items()
                                                 if key in ("etag", "last-modified", "cache-control")})
    return response


def model_response(document, request):
    # The generated document also changes when any referenced file changes.
    response = JSONResponse(document, headers={"Cache-Control": "private, no-cache"})
    response.headers["etag"] = '"' + hashlib.sha256(response.body).hexdigest() + '"'
    return _conditional(request, response)


async def asset_response(path: Path, request):
    stat, version = await run_in_threadpool(_asset_info, path)
    # Old/unversioned URLs must revalidate; never cache new bytes forever under an old version.
    policy = "private, max-age=31536000, immutable" if request.query_params.get("v") == version else "private, no-cache"
    response = FileResponse(path, stat_result=stat, headers={"Cache-Control": policy, "ETag": '"' + version + '"'})
    return _conditional(request, response)


# ── Her Live2D avatars: the registry, banks of expressions and motions, and the model files themselves.
router = APIRouter()

def _avatar_dir(model_id: str) -> Path:
    base = AVATAR_MODELS_DIR.resolve()
    try:
        path = (base / model_id).resolve()
    except (OSError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid model id.") from None
    if base != path and base not in path.parents:
        raise HTTPException(status_code=400, detail="Invalid model id.")
    if not path.is_dir() or (path == base and not any(path.glob("*.model3.json"))):
        # the documented layout: the model's own files sit directly in data/model/, so the registry names that
        # folder itself ("model") while no data/model/model/ exists
        if model_id == base.name and any(base.glob("*.model3.json")):
            return base
        raise HTTPException(status_code=404, detail="Unknown avatar model.")
    return path


def _avatar_model3(model_dir: Path) -> Optional[Path]:
    hits = sorted(p for p in model_dir.glob("*.model3.json") if not is_asset_metadata(p)) or \
        sorted(p for p in model_dir.rglob("*.model3.json") if not is_asset_metadata(p))
    return hits[0] if hits else None


# Placement hints in banks.json config (fractions of the stage): scale = height, nx/ny = position,
# head_y = where the head sits above the model centre (speech bubbles + glances aim there).
_AVATAR_STAGE_KEYS = ("scale", "nx", "ny", "head_y")


# config keys a save may change; everything else in banks.json config survives a save untouched
_AVATAR_EDITABLE_KEYS = ("display_name", "mouth_open_param", "mouth_form_param", "scale")


def _avatar_stage_config(cfg: dict) -> dict:
    out = {}
    for key in _AVATAR_STAGE_KEYS:
        v = cfg.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and -2 <= v <= 3:
            out[key] = float(v)
    busy = cfg.get("busy_expression")
    if isinstance(busy, str) and busy.strip():
        out["busy_expression"] = busy.strip()
    return out


def _avatar_banks_doc(model_dir: Path) -> dict:
    doc = {"config": {}, "banks": {}}
    f = model_dir / "banks.json"
    if f.is_file():
        try:
            raw = json.loads(f.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                doc["config"] = raw.get("config") if isinstance(raw.get("config"), dict) else {}
                doc["banks"] = raw.get("banks") if isinstance(raw.get("banks"), dict) else {}
        except Exception:
            logger.warning(f"[avatar] unreadable banks.json in {model_dir.name}; using convention defaults")
    stems = sorted(p.name[:-len(".motion3.json")] for p in model_dir.rglob("*.motion3.json")
                   if not is_asset_metadata(p))
    banks = doc["banks"]
    for key in voice_adapter.V2_KEYS:
        entry = banks.get(key)
        if not isinstance(entry, dict):
            moves = [s for s in stems if s == key or s.startswith(key + ".")]
            banks[key] = {"emotes": [], "movements": [{"name": s, "likelihood": 100} for s in moves]}
    if not isinstance(banks.get("__idle__"), dict):
        idles = [s for s in stems if s.lower().startswith("idle")]
        if idles:
            banks["__idle__"] = {"movements": [{"name": s, "likelihood": 100} for s in idles]}
    return doc


@router.get("/api/avatar/models")
async def avatar_models():
    models = []
    # the folder itself when it is the model (a .model3.json at its top), then every model folder inside it
    folders = []
    if AVATAR_MODELS_DIR.is_dir():
        folders = ([AVATAR_MODELS_DIR]
                   if any(p for p in AVATAR_MODELS_DIR.glob("*.model3.json") if not is_asset_metadata(p))
                   else []) + \
                  [d for d in sorted(AVATAR_MODELS_DIR.iterdir()) if d.is_dir() and not is_asset_metadata(d)]
    for d in folders:
        m3 = _avatar_model3(d)
        if not m3:
            continue
        rel = m3.relative_to(d).as_posix()
        doc = _avatar_banks_doc(d)
        cfg = doc["config"]
        if str(cfg.get("role") or "") == "agent":
            continue                      # an old agent stand-in folder: not a model she can wear
        models.append({
            "id": d.name,
            "name": cfg.get("display_name") or d.name,
            "model3_url": f"/avatar_models/{d.name}/{rel}",
            "motions_url": f"/api/avatar/models/{d.name}/motions",
            "banks_url": f"/api/avatar/models/{d.name}/banks",
            "assets_prefix": f"/avatar_models/{d.name}/",
            "mouth_open_param": cfg.get("mouth_open_param", "ParamMouthOpenY"),
            "mouth_form_param": cfg.get("mouth_form_param", "ParamMouthForm"),
            "stage": _avatar_stage_config(cfg),
        })
    return {"ok": True, "models": models, "emotions": list(voice_adapter.V2_KEYS)}


def _avatar_motion_entries(d: Path, model_id: str):
    out = []
    for p in sorted(p for p in d.rglob("*.motion3.json") if not is_asset_metadata(p)):
        rel = p.relative_to(d).as_posix()
        out.append({"type": "motion", "name": p.name[:-len(".motion3.json")],
                    "file": p.name, "path": f"/avatar_models/{quote(model_id, safe='')}/" + versioned_reference(quote(rel), d, d)})
    for p in sorted(p for p in d.rglob("*.exp3.json") if not is_asset_metadata(p)):
        rel = p.relative_to(d).as_posix()
        out.append({"type": "expression", "name": p.name[:-len(".exp3.json")],
                    "file": p.name, "path": f"/avatar_models/{quote(model_id, safe='')}/" + versioned_reference(quote(rel), d, d)})
    return out


@router.get("/api/avatar/models/{model_id}/motions")
async def avatar_motions(model_id: str):
    return await asyncio.to_thread(_avatar_motion_entries, _avatar_dir(model_id), model_id)


@router.get("/api/avatar/models/{model_id}/banks")
async def avatar_banks_get(model_id: str):
    return _avatar_banks_doc(_avatar_dir(model_id))




def _avatar_document(target: Path, d: Path):
    # pixi-live2d-display ignores the sibling *.motion3.json when model3.json declares no Motions: inject the groups.
    try:
        doc = json.loads(target.read_text(encoding="utf-8-sig"))
        refs = doc.setdefault("FileReferences", {})

        if not refs.get("Motions"):
            motions = [{"File": p.relative_to(target.parent).as_posix(),
                        "FadeInTime": 0.5, "FadeOutTime": 0.5}
                       for p in sorted(p for p in target.parent.rglob("*.motion3.json")
                                       if not is_asset_metadata(p))]
            if motions:
                refs["Motions"] = {"Idle": motions}
        if not refs.get("Expressions"):
            exps = [{"Name": p.name, "File": p.relative_to(target.parent).as_posix()}
                    for p in sorted(p for p in target.parent.rglob("*.exp3.json")
                                    if not is_asset_metadata(p))]
            if exps:
                refs["Expressions"] = exps

        def _ver(rel):
            return versioned_reference(rel, target.parent, d)

        if isinstance(refs.get("Textures"), list):
            refs["Textures"] = [_ver(t) for t in refs["Textures"]]
        for key in ("Moc", "Physics", "DisplayInfo", "Pose", "UserData"):
            if refs.get(key):
                refs[key] = _ver(refs[key])
        for motions in refs.get("Motions", {}).values():
            for motion in motions:
                for key in ("File", "Sound"):
                    if motion.get(key):
                        motion[key] = _ver(motion[key])
        for expression in refs.get("Expressions", []):
            expression["File"] = _ver(expression.get("File"))
        return doc
    except Exception:
        logger.warning(f"[avatar] model3.json injection failed for {d.name}; serving raw file")
        return None


@router.get("/avatar_models/{model_id}/{file_path:path}")
@router.head("/avatar_models/{model_id}/{file_path:path}")
async def avatar_file(model_id: str, file_path: str, request: Request):
    d = _avatar_dir(model_id)
    try:
        target = (d / file_path).resolve()
    except (OSError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid path.") from None
    if d.resolve() not in target.parents:
        raise HTTPException(status_code=403, detail="Path outside the model folder.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.", headers={"Cache-Control": "no-store"})
    if target.name.endswith(".model3.json"):
        doc = await asyncio.to_thread(_avatar_document, target, d)
        if doc is not None:
            return model_response(doc, request)
    return await asset_response(target, request)

