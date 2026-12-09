"""Validated model-role selections for the Hearthside service, read from ``config/settings.json``'s "llm" section
(any OpenAI-compatible server). The dropdowns' options are registered only once the whole configuration validates."""


from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from memory.extraction import parse_isolated_facts
from brain.llm import LLM, ROLES, ROLE_ORDER, provider_for, role_config
from brain.llm_client import LLMClient, SECTION, load_config, save_config, saved_key
from brain.llm_client import (
    KEY_REFUSED,
    _KEY_RE,
    call_timeouts,
    discover,
    merged_models,
    save_key,
)
from brain.llm import base_url
from brain.llm import LLMError
from memory.store import _write
from hearthside import config as data_paths
from hearthside.config import read_section


DEFAULT_NAMES = {"surface": "DEFAULT_SURFACE_MODEL", "deep": "DEFAULT_DEEP_MODEL",
                 "reflection": "DEFAULT_THINKING_MODEL"}
LIST_NAMES = {"surface": "SURFACE_MODEL_KEYS", "deep": "DEEP_MODEL_KEYS", "reflection": "THINKING_MODEL_KEYS"}


class ModelSelectionBusy(RuntimeError):
    """A model switch refused because work is in flight. reasons: what, in words, is in the way."""

    def __init__(self, reasons, message="Wait for active conversation/model work"):
        super().__init__(message)
        self.reasons = list(reasons)


class RoleManager:
    def __init__(self, ctx, root, memory, meter):
        self.ctx, self.root, self.memory, self.meter = ctx, Path(root), memory, meter
        self.config = load_config(self.root)
        self.lock = threading.RLock()
        self.options = {}
        self._registrations = {}
        for role in ROLE_ORDER:
            self.options[role] = self._choices(role)
        self.selections = self._initial(self.config.get("selections") or {})
        self.ctx.available_models.update(self._registrations)
        self._apply(self.selections)

    # ------------------------------------------------------------- options
    def _choices(self, role):
        """The models served to one role: its own provider's list, or the section's default."""
        return {row["name"]: self._option(role, row) for row in provider_for(self.config, role)["models"]}

    def _option(self, role, row):
        name = row["name"]
        provider = provider_for(self.config, role)
        bits = []
        if row.get("parameter_size"):
            bits.append(str(row["parameter_size"]))
        if row.get("quantization"):
            bits.append(str(row["quantization"]))
        description = f"Runs on {provider['base_url']}." + (" " + " · ".join(bits) + "." if bits else "")
        item = {"key": name, "name": name, "description": description, "transport": LLM,
                "config": role_config(self.config, name, role, provider=provider)}
        if role != "memory_write":
            self._registrations[name] = {"name": name, "description": description, "provider": LLM,
                                          "model": name, "_role_config": item["config"]}
        return item

    def _known(self, selections):
        if not isinstance(selections, dict) or set(selections) != set(ROLES):
            raise ValueError("Select all four model roles")
        for role, name in selections.items():
            if not isinstance(name, str):
                raise ValueError("Select only the listed models for each role")
            if name == "" and not self.options[role]:
                continue        # a role whose provider lists nothing yet stays unset
            if name not in self.options[role]:
                raise ValueError("Select only the listed models for each role")

    def _initial(self, selections):
        """The saved selection, with a role it no longer lists replaced by the first listed model."""
        if isinstance(selections, dict):
            result = {role: selections.get(role) for role in ROLES}
        else:
            result = {}
        for role in ROLES:
            if result.get(role) not in self.options[role]:
                result[role] = next(iter(self.options[role])) if self.options[role] else ""
        return result

    def _apply(self, selections):
        for role, name in DEFAULT_NAMES.items():
            setattr(self.ctx, name.lower(), selections[role])
            setattr(self.ctx, LIST_NAMES[role].lower(), list(self.options[role]))
        self.selections = copy.deepcopy(selections)

    def get(self):
        with self.lock:
            options = {}
            for role, choices in self.options.items():
                options[role] = [{"key": row["key"], "name": row["name"], "description": row["description"],
                                  "transport": row["transport"], "model": row["config"]["model_id"],
                                  "provider": row["config"]["provider_tag"],
                                  "max_tokens": row["config"]["max_tokens"]}
                                 for row in choices.values()]
            return {"ok": True, "selections": copy.deepcopy(self.selections), "options": options,
                    "transport": LLM, "base_url": self.config["base_url"], "models": self.config["models"]}

    def _reload(self):
        """Re-read config/settings.json "llm" and rebuild every role's options from its provider."""
        self.config = load_config(self.root)
        for key in list(self._registrations):
            self._registrations.pop(key, None)
            self.ctx.available_models.pop(key, None)
        self.options = {role: self._choices(role) for role in ROLE_ORDER}
        self.ctx.available_models.update(self._registrations)

    def reload_models(self):
        """Re-read config/settings.json "llm" (after a detect) and swap the role options; a selected model that vanished
        falls back to the first model its provider lists."""
        with self.lock:
            self._reload()
            selections = self._initial(self.selections)
            if selections != self.selections:
                document = copy.deepcopy(self.config)
                document["selections"] = selections
                save_config(self.root, document)
                self.config = load_config(self.root)
            self._apply(selections)
            return self.get()

    def ensure_models(self, names, role=None):
        """A model name typed by hand — a server may list nothing at /models — joins the provider that serves `role`
        (or the section's default models when the role has no provider of its own)."""
        with self.lock:
            own = role is not None and isinstance(self.config.get("providers"), dict) \
                and isinstance(self.config["providers"].get(role), dict)
            provider = provider_for(self.config, role) if role is not None else None
            known = {row["name"] for row in (provider["models"] if provider else self.config["models"])}
            added = sorted({name.strip() for name in names
                            if isinstance(name, str) and name.strip() and name.strip() not in known})
            if not added:
                return
            document = copy.deepcopy(self.config)
            rows = sorted([*(provider["models"] if provider else document["models"]),
                           *({"name": name} for name in added)], key=lambda row: row["name"])
            if own:
                document["providers"][role]["models"] = rows
            else:
                document["models"] = rows if provider else sorted(
                    document["models"] + [{"name": name} for name in added], key=lambda row: row["name"])
            save_config(self.root, document)
            self._reload()

    def _requests_in_flight(self):
        rows = getattr(self.meter, "active_requests", None)
        return len(rows()) if callable(rows) else int(self.meter.summary()["active_requests"])

    def set(self, selections, force=False):
        """force (Unlock): switch even while work is in flight. A turn, reflection or memory write already running
        keeps the model it started with; only new calls take the new one."""
        self._known(selections)
        selections = copy.deepcopy(selections)
        if not force:
            # A request a crashed or restarted brain left 'started' is not work in flight: retire such rows first.
            retire = getattr(self.meter, "retire_dead", None)
            if callable(retire):
                with contextlib.suppress(Exception):
                    retire()
        else:
            # Unlock: a caller hung on a silent server must not refuse this switch forever.
            release = getattr(self.meter, "release_all", None)
            if callable(release):
                released = release()
                if released:
                    print(f"[llm] forced model switch: {len(released)} in-flight entry(ies) released "
                          f"(work already running keeps its model)")
        with self.lock, self.ctx.active_lock:
            if not force:
                reasons = [text for busy, text in (
                    (self.ctx.active, "she is answering"),
                    (self.ctx.thinking_inflight, "she is reflecting"),
                    (self._requests_in_flight(), "a model call is in flight")) if busy]
                if reasons:
                    raise ModelSelectionBusy(reasons, "Wait for active conversation/model work")
            with contextlib.ExitStack() as stack:
                for name, text in (("_worker_lock", "her memory writer is saving the last conversation"),
                                   ("_query_lock", "a memory search is running")):
                    if force:
                        break
                    lock = getattr(self.memory, name)
                    if not lock.acquire(blocking=False):
                        raise ModelSelectionBusy([text], "Wait for active memory work")
                    stack.callback(lock.release)
                with self.memory._lock:
                    if not force and (self.memory._active_retrievals or self.memory.status().get("pending")):
                        raise ModelSelectionBusy(["memory work is queued"], "Wait for queued memory work")
                    document = copy.deepcopy(self.config)
                    document["selections"] = selections
                    save_config(self.root, document)
                    self.config = load_config(self.root)
                    self._apply(selections)
        return self.get()

    def selected(self, role):
        with self.lock:
            name = self.selections.get(role)
            if not name:
                raise RuntimeError("No model is chosen: set one up in config/settings.json → llm")
            return self.options[role][name]



class _RoleWiring:
    """The model server's calls: metered, archived as receipts, streamed per role."""

    def __init__(self, ctx, memory, meter, scope, local):
        self.ctx, self.memory, self.meter = ctx, memory, meter
        self.scope, self.local = scope, local
        self.manager = None
        self.receipts_dir = None

    def install(self):
        ctx, root = self.ctx, self.ctx.root
        self.manager = RoleManager(ctx, root, self.memory, self.meter)
        self.receipts_dir = data_paths.memory_root(root) / "llm_receipts"
        ctx.pick_stream = self.pick
        self.memory.extract_fn = self.extract
        self.memory.embed_fn = self.embed
        ctx.role_complete = self.role_complete
        ctx.role_manager = self.manager
        return self.manager

    def before(self, request):
        metadata = request["metadata"]
        config = request["config"]
        return self.meter.begin(config.get("transport") or LLM, config["model_id"],
                                metadata.get("phase", config["role"]), turn_id=metadata.get("turn_id", ""))

    def after(self, handle, receipt):
        # Record the call first. An archive disk error must not erase it.
        self.meter.finish(handle, usage=receipt["raw_usage"] or None, status=receipt["status"],
                          actual_model=receipt.get("actual_model"), error=receipt.get("error_type"))
        _write(self.receipts_dir / (handle + ".json"), receipt)
        observer = self.ctx.after_call
        if observer:
            observer(handle, receipt)

    def event_sink(self, event):
        observer = self.ctx.event
        if observer:
            observer(event)

    def client(self, config=None):
        config = config or self.manager.config
        # a single role's config carries no timeouts of its own: the section's guards every call
        timeouts = call_timeouts(config if "timeouts" in config else self.manager.config)
        return LLMClient(self.ctx.http, self.before, self.after, base_url=config["base_url"],
                         api_key=config.get("api_key") or "", event_sink=self.event_sink,
                         timeout=(timeouts["connect_s"], timeouts["first_byte_s"]),
                         total_timeout=timeouts["total_s"])

    def metadata(self, phase, parts=None):
        return {"phase": phase, "turn_id": (parts or {}).get("_f_turn_id", getattr(self.local, "turn_id", ""))}

    def speech_probe(self, phase):
        """True when the streamed text already holds spoken lines (the surface waits for its label)."""
        ctx = self.ctx

        def probe(raw):
            if phase == "surface":
                # Every non-empty reply line is spoken, including a think-mode filler. Wait for the reply
                # label so a half-streamed field line is not taken for speech.
                if not re.search(r"(?m)^reply[:：][ \t]*\S", raw):
                    return False
                parsed = ctx.parse_surface_response(raw) if ctx.parse_surface_response is not None else []
            elif phase == "deep":
                parsed = ctx.parse_response(raw)
            else:
                return False
            return bool(parsed and parsed[0].get("speech", "").strip())
        return probe

    def pick(self, parts, config, api_key=None):
        manager = self.manager
        phase = parts.get("_f_phase") or "surface"
        name = manager.selections.get(phase) or manager.selections.get("surface")
        if not name:
            raise RuntimeError("No model is chosen: set one up in config/settings.json → llm")
        chosen = role_config(manager.config, name, phase)
        return self.client(chosen).stream(chosen, self.ctx.openai_messages(parts, no_think=False),
                                          metadata=self.metadata(phase, parts),
                                          cancel=getattr(self.local, "cancel", None),
                                          speech_probe=self.speech_probe(phase))

    def extract(self, events, chunk_id):
        rows = [{"source_id": e["id"], "date": e["time"], "source_kind": e.get("source_kind", "mixed"),
                 "speakers": {"user": e.get("user", ""), "assistant": e.get("assistant", "")}} for e in events]
        chunk = {"id": "chunk-" + chunk_id, "events": rows}
        messages = [{"role": "system", "content": __import__("memory.extraction", fromlist=["writer_prompt"]).writer_prompt()},
                    {"role": "user", "content": json.dumps(rows, ensure_ascii=False, separators=(",", ":"))}]
        choice = self.manager.selected("memory_write")
        with self.scope("memory_write", getattr(self.local, "turn_id", "")):
            result = self.client(choice["config"]).complete(choice["config"], messages, metadata=self.metadata("memory_write"))
        facts, rejected = parse_isolated_facts(result["text"], chunk)
        if rejected:
            path = self.memory.folder / "quarantine" / (hashlib.sha256(chunk_id.encode()).hexdigest() + ".json")
            _write(path, {"chunk_id": chunk_id, "source_ids": [e["id"] for e in events], "rejected": rejected})
        times = {e["id"]: e["time"] for e in events}
        for fact in facts:
            fact["conversation_date"] = fact["date"]
            fact["date"] = max(times[i] for i in fact["source_ids"])
        return {"facts": facts, "rejected": [{k: r.get(k) for k in ("index", "id", "reason")} for r in rejected]}

    def embed(self, texts, task_type):
        """The local bge-m3 embedder (memory/embed_server.py), metered at zero by runtime's EMBED."""
        return self.ctx.embed(list(texts), task_type)

    def role_complete(self, role, messages, *, phase=None, turn_id=""):
        """Metered non-streaming completion on the selected model of `role` (tools uses this for the tool
        phase; `phase` defaults to the role name)."""
        choice = self.manager.selected(role)
        config = choice["config"]
        with self.scope(phase or role, turn_id or getattr(self.local, "turn_id", "")):
            return self.client(config).complete(config, messages, metadata=self.metadata(phase or role))


def register_roles(ctx, memory, meter, scope, local):
    """Called at the end of runtime.register, after its native meter wrappers."""
    return _RoleWiring(ctx, memory, meter, scope, local).install()


# ── The brain's model-server routes: the address, the models, and which one serves each role.
def register_llm(ctx):
    """Install the three model-server routes on the brain app."""
    app, request, jsonify = ctx.app, ctx.request, ctx.jsonify
    _install_status(app, jsonify, ctx)
    _install_detect(app, request, jsonify, ctx)
    _install_use(app, request, jsonify, ctx)
    print("[llm] OpenAI-compatible model endpoints installed")


def _action_request(request, action):
    """The one guard every write route uses: the header the Hearthside page sends, and a JSON object."""
    if request.headers.get("Origin") or request.headers.get("X-Hearthside-Action") != action:
        raise PermissionError("Use the Hearthside page for this action.")
    value = request.get_json(silent=True) if request.is_json else None
    if not isinstance(value, dict):
        raise ValueError("A JSON object is required.")
    return value


def _in_use(manager):
    """Role -> the model serving it right now (empty when no role manager is installed)."""
    if manager is None:
        return {}
    with manager.lock:
        return {role: manager.options[role][name]["config"]["model_id"]
                for role in ROLES for name in [manager.selections.get(role)] if name in manager.options[role]}


def _status(ctx, probe=True):
    """The address, the models listed, is it up (probed unless asked not to), is a key saved: never the key."""
    manager = ctx.role_manager
    config = manager.config if manager is not None else load_config(ctx.root)
    selections = manager.selections if manager is not None else (config.get("selections") or {})
    roles = {}
    for role in ROLE_ORDER:
        provider = provider_for(config, role)
        roles[role] = {"base_url": provider["base_url"], "key_saved": bool(provider["api_key"]),
                       "model": selections.get(role) or "",
                       "models": [row["name"] for row in provider["models"]]}
    out = {"ok": True, "base_url": config["base_url"], "models": config["models"],
           "detected_at": config.get("detected_at"), "key_saved": bool(saved_key()),
           "reachable": None, "error": None, "in_use": _in_use(manager), "roles": roles}
    if probe:
        try:
            discover(ctx.http, config["base_url"], saved_key(), timeout=(2, 4))
            out["reachable"] = True
        except LLMError as error:
            out["reachable"], out["error"] = False, str(error)[:160]
        except Exception:
            out["reachable"], out["error"] = False, None     # nothing answers there
    return out


def _ensure_roles(ctx):
    """The first detect writes config/settings.json → llm: install the role wiring the start skipped, so the model
    the person then picks serves her without a restart. A brain started with a section already has it."""
    if ctx.role_manager is not None:
        return
    wiring = getattr(ctx, 'roles_wiring', None)
    if wiring is None:              # nothing to build the calls with here: the model waits for a restart
        return
    ctx.roles_wiring = None
    register_roles(ctx, wiring.memory, wiring.meter, wiring.scope, wiring.local)


def _detect(ctx, value):
    """Probe an address, keep it (and a new key) either way, refresh the role options; returns the status.
    With `role`, only that role's provider (its own address, key and models) is written."""
    root = ctx.root
    role = value.get("role")
    if role is not None and role not in ROLES:
        raise ValueError("Unknown model role.")
    base = base_url(value.get("base_url"))
    new_key = str(value.get("api_key") or "").strip()
    if new_key and not _KEY_RE.fullmatch(new_key):
        raise ValueError(KEY_REFUSED)       # before it is sent anywhere or saved
    key = new_key or saved_key(root)
    # A server whose /models is missing or behind an auth wall is still usable by hand: the address and key
    # are saved either way, and the page lets a model name be typed.
    reachable, detail, models = True, None, []
    try:
        models = discover(ctx.http, base, key)
    except LLMError as error:
        reachable, detail = False, str(error)[:160]
    except Exception:
        reachable, detail = False, "nothing answers there"
    current = read_section(SECTION, root) or {}
    if new_key:
        save_key(root, new_key)
    if role is None:
        document = {**current, "base_url": base,
                    "models": merged_models(load_config(root)["models"], models),
                    "selections": current.get("selections") or {},
                    "detected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    else:
        # One provider per role: its own models and key, the section's default untouched.
        providers = current.get("providers") if isinstance(current.get("providers"), dict) else {}
        existing = providers.get(role) if isinstance(providers.get(role), dict) else {}
        entry = {"base_url": base,
                 "models": merged_models([m for m in (existing.get("models") or []) if isinstance(m, dict)], models),
                 "detected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        provider_key = new_key or str(existing.get("api_key") or "")
        if provider_key:
            entry["api_key"] = provider_key
        providers[role] = entry
        document = {**current, "providers": providers}
    save_config(root, document)
    _ensure_roles(ctx)              # the section exists from here on: the roles can be installed now
    manager = ctx.role_manager
    if manager is not None:
        manager.reload_models()
    out = _status(ctx, probe=False)
    out["reachable"], out["error"] = reachable, detail
    return out


def _use(ctx, value, forced=False):
    """Validate a selection (one model for all four roles, or one per role, leaving the other roles as they are),
    then set it."""
    manager = ctx.role_manager
    model = value.get("model")
    roles = value.get("roles") if isinstance(value.get("roles"), dict) else {}
    # force: after Unlock (model_controls): work in flight keeps its model, new calls take this one. The page sends
    # it as X-Hearthside-Force: 1 (forced), a client may also put "force": true in the body.
    force = value.get("force", False)
    if not isinstance(force, bool):
        raise ValueError("force must be true or false.")
    force = force or bool(forced)
    if roles:
        unknown = sorted(set(roles) - ROLES)
        if unknown:
            raise ValueError("Unknown model role: " + ", ".join(unknown) + ".")
        targets = dict(roles)
    else:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Pick a listed model (one for all four roles, or one per role).")
        targets = {role: model for role in ROLES}
    for role, name in targets.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Pick a listed model for every role you change.")
        # a name typed by hand (a server that lists nothing at /models) joins that role's provider first
        manager.ensure_models([name], role)
    selections = dict(manager.selections)
    for role, name in targets.items():
        name = name.strip()
        if name not in manager.options[role]:
            raise ValueError(f"{name} is not a listed model for the {role} role — detect models first.")
        selections[role] = name
    return manager.set(selections, force=True) if force else manager.set(selections)


def _install_status(app, jsonify, ctx):
    @app.route("/api/llm", methods=["GET"])
    def llm_get():
        return jsonify(_status(ctx))


def _install_detect(app, request, jsonify, ctx):
    @app.route("/api/llm/detect", methods=["POST"])
    def llm_detect():
        try:
            return jsonify(_detect(ctx, _action_request(request, "llm-detect")))
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400


def _install_use(app, request, jsonify, ctx):
    @app.route("/api/llm/use", methods=["POST"])
    def llm_use():
        manager = ctx.role_manager
        if manager is None:
            return jsonify({"ok": False, "error": "Model server settings are not installed yet."}), 503
        try:
            result = _use(ctx, _action_request(request, "llm-use"),
                          forced=request.headers.get("X-Hearthside-Force") == "1")
            return jsonify({"ok": True, "selections": result["selections"], "transport": result["transport"],
                            "in_use": _in_use(manager)})
        except PermissionError as error:
            return jsonify({"ok": False, "error": str(error)}), 403
        except ValueError as error:
            return jsonify({"ok": False, "error": str(error)}), 400
        except RuntimeError as error:
            reasons = list(getattr(error, "reasons", None) or [])
            message = ("Model selection is busy: " + "; ".join(reasons) + ". Wait a moment, or press Unlock (she stops "
                       "what she is doing).") if reasons else "Model selection is busy. Wait for all speech and memory work to finish."
            return jsonify({"ok": False, "error": message, "code": "model_busy", "busy": reasons}), 409
