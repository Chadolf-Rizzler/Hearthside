"""Her documents on the brain: the page's routes, the per-turn retrieval and the reference block in her prompt.

The retrieval runs once per turn beside the memory retrieval, on the turn's own thread, and only when the cheap
relevance gate says the corpus might hold an answer. The rendered block is pasted into the dynamic half of the
prompt, after the conversation history, so the cached static prefix stays byte-identical.
"""


from __future__ import annotations

import base64
import contextlib
import threading
import time

from hearthside import config as app_config
from knowledge import config as kb_config
from knowledge import ocr as knowledge_ocr
from knowledge.extract import ParseError
from knowledge.service import KnowledgeService
from knowledge.retrieve import BLOCK_CLOSE, BLOCK_OPEN

_state = threading.local()
_EMBED_HEALTH = {"at": 0.0, "url": None, "value": None}
_EMBED_HEALTH_TTL_S = 15.0


def register_knowledge(ctx):
    """Attach the knowledge service to ctx and register /api/knowledge* (settings.json → knowledge)."""
    doc = kb_config.current(ctx.root)
    service = KnowledgeService(ctx.root, embed_fn=getattr(ctx, "embed", None))
    ctx.knowledge = service
    _install_prompt_block(ctx)
    _install_retrieval(ctx, service)
    _install_routes(ctx, service)
    if doc.get("enabled"):
        service.start()
    print(f"[knowledge] documents {'on' if doc.get('enabled') else 'off'} "
          f"({service.status()['documents']} indexed, folder {service.folder()})")
    return service


# ── the prompt: both prompt builders get the block when this turn retrieved one
def _insert(parts: dict, block: str) -> dict:
    """Paste the reference block after the dialogue history, before the per-turn tail; the static half is never touched."""
    if not block:
        return parts
    parts = dict(parts)
    section = "\n\n" + block + "\n\n"
    dynamic = parts.get("system_dynamic")
    anchor = parts.get("_history_text") or ""
    if dynamic is not None and anchor:
        index = dynamic.rfind(anchor)
        if index != -1:
            cut = index + len(anchor)
            parts["system_dynamic"] = dynamic[:cut] + section + dynamic[cut:]
            parts["system"] = parts.get("system_static", "") + parts["system_dynamic"]
            return parts
    parts["system"] = parts.get("system", "") + section
    if "system_dynamic" in parts:
        parts["system_dynamic"] = parts.get("system_dynamic", "") + section
    return parts


def _install_prompt_block(ctx):
    for name, role in (("build_messages", "deep"), ("build_surface_messages", "surface")):
        original = getattr(ctx, name, None)
        if not callable(original):
            continue

        def builder(*args, _original=original, _role=role, **kwargs):
            parts = _original(*args, **kwargs)
            blocks = getattr(_state, "blocks", None) or {}
            return _insert(parts, blocks.get(_role, ""))

        setattr(ctx, name, builder)


# ── one retrieval per turn, on the turn's thread, never able to break the turn
def _install_retrieval(ctx, service):
    original = getattr(ctx, "run_generation", None)
    if not callable(original):
        return

    def generation(sid, turn_id, text, model_key, deep_model_key, entry):
        previous = getattr(_state, "blocks", None)
        _state.blocks = None
        try:
            _state.blocks = _prepare(ctx, service, turn_id, text, entry)
        except Exception as error:              # a knowledge base must never cost him a turn
            print(f"[knowledge] retrieval skipped: {type(error).__name__}: {error}", flush=True)
            _state.blocks = None
        try:
            return original(sid, turn_id, text, model_key, deep_model_key, entry)
        finally:
            _state.blocks = previous

    ctx.run_generation = generation


def _query(ctx, turn_id, text, entry) -> str:
    """What this turn asks the documents, with the same wording his own words have (an open turn uses its cue)."""
    find = getattr(ctx, "find_turn", None)
    turn = None
    if callable(find) and getattr(ctx, "history_lock", None) is not None:
        try:
            with ctx.history_lock:
                turn = find(turn_id)
        except Exception:
            turn = None
    elif callable(find):
        try:
            turn = find(turn_id)
        except Exception:
            turn = None
    if isinstance(turn, dict):
        candidate = turn.get("f_user_text") or turn.get("open_cue") or text or ""
        if candidate:
            return str(candidate)
    return str(text or (entry or {}).get("inject_cue") or (entry or {}).get("open_cue") or "")


# Documents exist but were withheld from a remote model server: she must not behave as if the base were empty.
WITHHELD_NOTE = ("[Documents] I keep {count} document(s) for him here, but they are not shared with this remote "
                 "model server, so I cannot read them. I tell him honestly that I cannot see his documents in this "
                 "setup, and that he can allow excerpts in Settings → Her documents. I never guess what they say.")


def _withheld_note(service) -> str:
    """The visible hint for the withheld case, or "" when nothing is indexed."""
    try:
        count = int((service.status() or {}).get("documents") or 0)
    except Exception:
        count = 0
    return WITHHELD_NOTE.format(count=count) if count > 0 else ""


def _prepare(ctx, service, turn_id, text, entry):
    """{"deep": text, "surface": text} for this turn, or None (disabled, not relevant, or nothing to say)."""
    doc = kb_config.current(ctx.root)
    if not doc.get("enabled") or not service.enabled():
        return None
    query = _query(ctx, turn_id, text, entry)
    if not query.strip() or not service.gate(query):
        return None
    if kb_config.remote_llm(ctx.root) and not doc.get("send_to_remote_llm"):
        note = _withheld_note(service)
        return {"deep": note, "surface": note} if note else None
    vector = None
    embed = getattr(ctx, "embed", None)
    if callable(embed):
        try:
            vector = embed([query], "query")[0]
        except Exception as error:
            service.note_embed_error(error)   # lexical retrieval still answers, and the page says so
    result = service.search(query, vector=vector)
    if not result or not result["deep"]["text"]:
        return None
    _remember(ctx, turn_id, result)
    return {"deep": result["deep"]["text"], "surface": result["surface"]["text"] or result["deep"]["text"]}


def _remember(ctx, turn_id, result):
    """Keep this turn's retrieval on it, for the page's diagnostics; never fail the turn over it."""
    find, lock = getattr(ctx, "find_turn", None), getattr(ctx, "history_lock", None)
    if not callable(find):
        return
    try:
        with lock:
            turn = find(turn_id)
            if turn is None:
                return
            turn["f_knowledge"] = {
                "sources": [hit["path"] for hit in result["hits"]],
                "scores": [hit["score"] for hit in result["hits"]],
                "top_score": result["scores"]["top_score"],
                "semantic": result["scores"]["semantic"],
            }
    except Exception:
        pass


# ── the page's routes (same guard as every other write: the page's header and a JSON object)
def _action_request(request, action):
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def embedder_url(root=None) -> str:
    """The local bge-m3 service's base URL, read the way brain/runtime.py's embedder reads it."""
    if app_config.get("EMBEDDING_URL"):
        return app_config.get("EMBEDDING_URL").rstrip("/")
    try:
        app = app_config.read_section("app", root) or {}
        if app.get("embedding_url"):
            return str(app["embedding_url"]).rstrip("/")
        settings = app_config.load_settings(root)
        port = int((settings.get("embedder") or {}).get("port") or 8011)
    except (OSError, ValueError, TypeError):
        port = 8011
    return f"http://127.0.0.1:{port}"


def embedder_health(ctx, url=None):
    """{ok, model, device} or {ok: False, error}: one /health probe, cached for a few seconds, never fatal."""
    url = url or embedder_url(getattr(ctx, "root", None))
    http = getattr(ctx, "http", None)
    now = time.time()
    cached = _EMBED_HEALTH["value"]
    if cached is not None and _EMBED_HEALTH["url"] == url and now - _EMBED_HEALTH["at"] < _EMBED_HEALTH_TTL_S:
        return cached
    value = {"ok": None, "error": "the brain has no HTTP client to probe with"}
    response = None
    if http is not None:
        try:
            response = http.get(url + "/health", timeout=1.5)
            body = response.json() if hasattr(response, "json") else {}
            value = {"ok": bool(isinstance(body, dict) and body.get("ok") is True),
                     "model": (body or {}).get("model") if isinstance(body, dict) else None,
                     "device": (body or {}).get("device") if isinstance(body, dict) else None}
            if not value["ok"]:
                value["error"] = "the embedder answered but is not healthy"
        except Exception as error:
            value = {"ok": False, "error": f"the embedder is not answering ({type(error).__name__})"}
        finally:
            with contextlib.suppress(Exception):
                response.close()
    _EMBED_HEALTH.update(at=now, url=url, value=value)
    return value


def _status(ctx, service):
    doc = kb_config.current(ctx.root)
    return {"ok": True, "config": doc, "enabled": bool(doc.get("enabled")),
            "remote_llm": kb_config.remote_llm(ctx.root),
            "excerpts_allowed": bool(doc.get("send_to_remote_llm")) or not kb_config.remote_llm(ctx.root),
            "status": service.status(), "documents": service.documents(),
            "ocr": {"available": knowledge_ocr.available(), "missing": knowledge_ocr.missing()},
            "embedder": embedder_health(ctx)}


def _install_routes(ctx, service):
    app, request, jsonify = ctx.app, ctx.request, ctx.jsonify

    @app.route("/api/knowledge", methods=["GET"])
    def knowledge_status():
        return jsonify(_status(ctx, service))

    @app.route("/api/knowledge/config", methods=["POST"])
    def knowledge_config():
        try:
            value = _action_request(request, "knowledge-config")
            doc = value.get("config")
            if not isinstance(doc, dict):
                raise ValueError("Send {config: {...}} with the knowledge document.")
            # the page never learns the whole document: start from what is saved, so a save keeps collections
            saved = kb_config.save({**kb_config.current(ctx.root), **doc}, ctx.root)
            if saved.get("enabled"):
                service.start()
                service.request_sync()
            return jsonify(_status(ctx, service))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    @app.route("/api/knowledge/reindex", methods=["POST"])
    def knowledge_reindex():
        try:
            _action_request(request, "knowledge-reindex")
            service.start()
            service.request_sync()
            return jsonify({**_status(ctx, service), "queued": True})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    @app.route("/api/knowledge/collection", methods=["POST"])
    def knowledge_collection():
        try:
            value = _action_request(request, "knowledge-collection")
            name = str(value.get("name") or "").strip()
            if not name:
                raise ValueError('Send {name: "recipes", enabled: true} for the collection to switch.')
            doc = kb_config.current(ctx.root)
            collections = dict(doc.get("collections") or {})
            collections[name] = {"enabled": bool(value.get("enabled"))}
            kb_config.save({**doc, "collections": collections}, ctx.root)
            return jsonify(_status(ctx, service))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    @app.route("/api/knowledge/delete", methods=["POST"])
    def knowledge_delete():
        try:
            value = _action_request(request, "knowledge-delete")
            document = value.get("document")
            if not isinstance(document, str) or not document.strip():
                raise ValueError("Send {document: \"<id>\"} with the document to delete.")
            if not service.delete(document.strip()):
                raise ValueError("Unknown document.")
            return jsonify(_status(ctx, service))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400

    @app.route("/api/knowledge/upload", methods=["POST"])
    def knowledge_upload():
        try:
            value = _action_request(request, "knowledge-upload")
            name = value.get("name")
            content = value.get("content")
            if not isinstance(name, str) or not isinstance(content, str) or not content.strip():
                raise ValueError("Send {name: \"notes.md\", content: \"<base64>\"}.")
            try:
                data = base64.b64decode(content, validate=True)
            except (ValueError, TypeError):
                raise ValueError("content must be base64-encoded file bytes.") from None
            collection = value.get("collection")
            if collection is not None and not isinstance(collection, str):
                raise ValueError("collection must be a collection name.")
            path = service.add_upload(name, data, collection)
            service.request_sync()
            return jsonify({**_status(ctx, service), "path": path})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except (ValueError, ParseError) as error:
            return jsonify({"ok": False, "error": str(error)}), 400
        except OSError as error:
            return jsonify({"ok": False, "error": f"could not save the file: {type(error).__name__}"}), 400

    print(f"[knowledge] routes installed (block {BLOCK_OPEN}…{BLOCK_CLOSE})")
